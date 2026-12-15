"""Read-only questions a student asks of Canvas."""

import json
import os
import re
from collections.abc import Callable, Iterator
from datetime import date, datetime, time, timedelta
from pathlib import Path

import httpx2

from canvas_mcp import _feed, _mirror
from canvas_mcp._prose import excerpt, prose
from canvas_mcp._session import VIEWER, Session, canvas_host
from canvas_mcp._timestamps import local_time
from canvas_mcp.errors import CanvasError, StaleSession
from canvas_mcp.records import (
    Annotation,
    Annotations,
    Announcement,
    Assignment,
    AssignmentRow,
    CalendarEvent,
    Comment,
    Course,
    Discussion,
    DueItem,
    Entry,
    MirroredFile,
    MirrorReport,
    Module,
    ModuleItem,
    Prose,
    RawPage,
    RubricRow,
    SkippedFile,
)

REFUSED_QUERY_KEYS = {"as_user_id", "access_token"}
BODY_LIMIT = 20_000
POST_LIMIT = 2_000
NOTE_LIMIT = 100


class Canvas:
    """One student's read-only view of Canvas.

    Constructing it reads nothing. The credential is resolved on the first
    operation.

    Parameters
    ----------
    session
        The connection to use. Defaults to one built from the environment.
    mirror_root
        Directory that course files are mirrored into. Defaults to `~/Canvas`.

    Examples
    --------
    >>> [course.id for course in canvas.courses()]
    [101, 102, 103, 104]
    """

    def __init__(self, session: Session | None = None, mirror_root: Path | None = None):
        self._session = session or Session()
        self._mirror_root = mirror_root or Path.home() / "Canvas"

    def courses(self) -> list[Course]:
        """List the student's active courses with the current grade in each.

        Two courses can share a name and a code. Tell them apart by `id`.

        Returns
        -------
        list of Course

        Examples
        --------
        >>> [(course.id, course.code) for course in canvas.courses()][1:3]
        [(102, 'BIO 850'), (103, 'BIO 850')]
        """
        found = {}
        for course in self._session.pages(
            "/api/v1/courses",
            {"enrollment_state": "active", "include[]": ["term", "total_scores"]},
        ):
            enrollment = (course.get("enrollments") or [{}])[0]
            found[course["id"]] = Course(
                id=course["id"],
                code=course.get("course_code", ""),
                name=course.get("name", ""),
                term=(course.get("term") or {}).get("name"),
                score=enrollment.get("computed_current_score"),
                grade=enrollment.get("computed_current_grade"),
            )
        return list(found.values())

    def due(
        self, since: date | None = None, until: date | None = None
    ) -> list[DueItem]:
        """List what is due across every course, with what is still owed.

        Covers assignments, quizzes, discussions, calendar events and planner
        notes, sorted by date. An item is still owed when `submitted` is
        False. Pass an earlier `since` to find overdue work, flagged `missing`.

        Parameters
        ----------
        since
            First local day to include. Defaults to today.
        until
            Last local day to include. Defaults to 14 days after `since`.

        Returns
        -------
        list of DueItem

        Examples
        --------
        >>> from datetime import date
        >>> items = canvas.due(since=date(2026, 11, 1), until=date(2026, 12, 31))
        >>> [(item.title, item.missing) for item in items if item.submitted is False]
        [('Problem set', True), ('Essay draft', False)]
        """
        since = since or date.today()
        until = until or since + timedelta(days=14)
        window = {
            "start_date": datetime.combine(since, time.min).astimezone().isoformat(),
            "end_date": datetime.combine(until, time.max).astimezone().isoformat(),
        }
        found = {}
        for item in self._session.pages("/api/v1/planner/items", window):
            due = local_time(item.get("plannable_date"))
            if due is None or not since <= due.date() <= until:
                continue
            plannable = item.get("plannable") or {}
            flags = item.get("submissions") or {}
            found[item["plannable_type"], item["plannable_id"]] = DueItem(
                course_id=item.get("course_id"),
                course=item.get("context_name"),
                kind=item["plannable_type"],
                id=item["plannable_id"],
                title=plannable.get("title") or plannable.get("name") or "",
                due=due,
                points=plannable.get("points_possible"),
                submitted=flags.get("submitted"),
                graded=flags.get("graded"),
                missing=flags.get("missing"),
                late=flags.get("late"),
                url=self._absolute(item.get("html_url")),
            )
        return sorted(found.values(), key=lambda item: item.due)

    def calendar(
        self, since: date | None = None, until: date | None = None
    ) -> list[CalendarEvent]:
        """List calendar entries from the student's Canvas calendar feed.

        The feed needs no browser session, so this works when `due` reports a
        stale session. It cannot say what is submitted. Prefer `due` for
        deadlines. Needs `CANVAS_ICS_URL` in the environment.

        Parameters
        ----------
        since
            First local day to include. Defaults to today.
        until
            Last local day to include. Defaults to 14 days after `since`.

        Returns
        -------
        list of CalendarEvent

        Examples
        --------
        >>> from datetime import date
        >>> events = canvas.calendar(since=date(2026, 12, 1), until=date(2026, 12, 31))
        >>> [(event.title, event.course) for event in events]
        [('Reading day', None), ('Essay draft', 'BIO 500'), ('Lab, part 2', None)]
        """
        url = os.environ.get("CANVAS_ICS_URL")
        if not url:
            raise CanvasError(
                "CANVAS_ICS_URL is not set. Copy it from Canvas under "
                "Calendar, Calendar Feed."
            )
        since = since or date.today()
        until = until or since + timedelta(days=14)
        found = []
        for event in _feed.events(self._session.text(url, "calendar feed")):
            start = event["DTSTART"]
            if not since <= _day(start) <= until:
                continue
            title, course = re.fullmatch(
                r"(.*?)(?: \[([^\]]*)\])?", event.get("SUMMARY", ""), re.DOTALL
            ).groups()
            found.append(
                CalendarEvent(
                    start=start,
                    end=event.get("DTEND"),
                    title=title,
                    course=course,
                    location=event.get("LOCATION") or None,
                    url=event.get("URL"),
                )
            )
        return sorted(found, key=lambda event: (_day(event.start), str(event.start)))

    def modules(self, course: int) -> list[Module]:
        """List a course's modules and the items inside each, in order.

        This is the course outline: files, pages, assignments and links.

        Parameters
        ----------
        course
            Course id from `courses`.

        Returns
        -------
        list of Module

        Examples
        --------
        >>> [item.kind for item in canvas.modules(101)[1].items]
        ['Page', 'Assignment', 'File']
        """
        base = f"/api/v1/courses/{course}/modules"
        modules = []
        for module in self._session.pages(base, {"include[]": "items"}):
            items = module.get("items")
            if items is None:
                items = self._session.pages(f"{base}/{module['id']}/items")
            modules.append(
                Module(
                    id=module["id"],
                    position=module.get("position", 0),
                    name=module.get("name", ""),
                    state=module.get("state"),
                    items=[
                        ModuleItem(
                            kind=item["type"],
                            title=item.get("title", ""),
                            content_id=item.get("content_id"),
                            page=item.get("page_url"),
                            indent=item.get("indent", 0),
                            url=item.get("external_url") or item.get("html_url"),
                            requirement=(item.get("completion_requirement") or {}).get(
                                "type"
                            ),
                            completed=(item.get("completion_requirement") or {}).get(
                                "completed"
                            ),
                        )
                        for item in items
                    ],
                )
            )
        return modules

    def mirror(self, course: int) -> MirrorReport:
        """Download every file in a course's modules to the local disk.

        The local tree follows the module structure. Files that are already
        current are skipped, so calling again is cheap and resumes a run that
        was cut short. Nothing local is ever deleted. A file the module
        requires the student to view is left for them to open in Canvas.

        Parameters
        ----------
        course
            Course id from `courses`.

        Returns
        -------
        MirrorReport

        Examples
        --------
        >>> report = canvas.mirror(101)
        >>> len(report.downloaded), report.unchanged, len(report.skipped)
        (2, 0, 1)
        """
        root = self._course_directory(course)
        downloaded, edited_locally, skipped, unchanged = [], [], [], 0
        for module in self.modules(course):
            directory = root / f"{module.position:02d}-{_mirror.safe_name(module.name)}"
            files = []
            for item in module.items:
                if item.kind != "File":
                    continue
                if item.requirement == "must_view" and not item.completed:
                    reason = "open it in Canvas first: the module requires viewing it"
                    skipped.append(SkippedFile(item.title, reason))
                    continue
                try:
                    file = self._unlocked_file(course, item.content_id)
                except StaleSession:
                    raise
                except CanvasError as error:
                    skipped.append(SkippedFile(item.title, str(error)))
                    continue
                files.append(file)
            names = _mirror.distinct_names(files)
            for file in files:
                target = directory / names[file["id"]]
                try:
                    state = _mirror.store(self._session, file, target, root)
                except StaleSession:
                    raise
                except CanvasError as error:
                    skipped.append(SkippedFile(file["display_name"], str(error)))
                    continue
                relative = str(target.relative_to(root))
                if state == "downloaded":
                    downloaded.append(relative)
                elif state == "edited locally":
                    edited_locally.append(relative)
                else:
                    unchanged += 1
        return MirrorReport(str(root), downloaded, unchanged, edited_locally, skipped)

    def file(self, course: int, file: int) -> MirroredFile:
        """Download one course file to the local disk and return where it is.

        Use this for a file linked from an assignment, page or announcement.
        The id is the number after `/files/` in such a link.

        Parameters
        ----------
        course
            Course id from `courses`.
        file
            File id.

        Returns
        -------
        MirroredFile

        Examples
        --------
        >>> canvas.file(course=101, file=501).size
        13
        """
        found = self._unlocked_file(course, file)
        root = self._course_directory(course)
        target = root / "linked" / _mirror.safe_name(found["display_name"])
        state = _mirror.store(self._session, found, target, root)
        return MirroredFile(
            str(target), found["size"], local_time(found["updated_at"]), state
        )

    def assignments(self, course: int) -> list[AssignmentRow]:
        """List a course's assignments with the student's score on each.

        This is the gradebook view of one course. A row whose `comments` is
        above zero has feedback to read with `assignment`. A course with no
        assignments returns an empty list.

        Parameters
        ----------
        course
            Course id from `courses`.

        Returns
        -------
        list of AssignmentRow

        Examples
        --------
        >>> [(row.name, row.score) for row in canvas.assignments(101)]
        [('Problem set', None), ('Essay draft', 17.5)]
        >>> [row.comments for row in canvas.assignments(101)]
        [0, 1]
        >>> canvas.assignments(104)
        []
        """
        rows = self._session.pages(
            f"/api/v1/courses/{course}/assignments",
            {"include[]": ["submission", "submission_comments"], "order_by": "due_at"},
        )
        return [_assignment_row(row, row.get("submission") or {}) for row in rows]

    def assignment(self, course: int, assignment: int, offset: int = 0) -> Assignment:
        """Read one assignment: instructions, rubric, score and feedback.

        `feedback` holds the comments beside the submission. Notes made on
        the submitted file itself are in `annotations`.

        Parameters
        ----------
        course
            Course id from `courses`.
        assignment
            Assignment id from `assignments`, `due` or `modules`.
        offset
            Characters of the description to skip, to read on after a result
            whose `remaining` was not zero.

        Returns
        -------
        Assignment

        Examples
        --------
        >>> essay = canvas.assignment(course=101, assignment=7)
        >>> essay.description
        'Submit a two page draft. Use the template (https://canvas.test/courses/101/files/503).'
        >>> [comment.text for comment in essay.feedback]
        ['Strong start.', 'Thank you.']
        """  # noqa: E501
        base = f"/api/v1/courses/{course}/assignments/{assignment}"
        found = self._session.read(base)
        submission = self._session.read(
            f"{base}/submissions/self",
            {"include[]": ["submission_comments", "rubric_assessment"]},
        )
        assessed = submission.get("rubric_assessment") or {}
        description, remaining = excerpt(
            prose(found.get("description")), offset, BODY_LIMIT
        )
        return Assignment(
            summary=_assignment_row(found, submission),
            submission_types=found.get("submission_types") or [],
            url=found.get("html_url"),
            description=description,
            remaining=remaining,
            rubric=[
                RubricRow(
                    criterion=row.get("description", ""),
                    points=row.get("points"),
                    awarded=assessed.get(row["id"], {}).get("points"),
                    comment=assessed.get(row["id"], {}).get("comments") or None,
                )
                for row in found.get("rubric") or []
            ],
            feedback=[
                Comment(
                    author=comment.get("author_name"),
                    posted=local_time(comment.get("created_at")),
                    text=comment.get("comment", ""),
                )
                for comment in submission.get("submission_comments") or []
            ],
        )

    def annotations(self, course: int, assignment: int, offset: int = 0) -> Annotations:
        """Read the notes a grader left on the student's submitted files.

        These are the comments made in the Canvas document viewer, on
        highlights, pins and typed text. Comments beside the submission are
        in `assignment`. Canvas hides annotations until the grade is posted.
        Canvas records this as the student viewing the feedback, and marks
        the annotations read.

        Parameters
        ----------
        course
            Course id from `courses`.
        assignment
            Assignment id from `assignments`, `due` or `modules`.
        offset
            Notes to skip, to read on after a result whose `omitted` was not
            zero.

        Returns
        -------
        Annotations
            `notes` run by file, then page, with each reply after the note it
            answers. `omitted` counts the notes left out. `wordless` counts
            marks with no text, such as a bare highlight. `annotated_pdfs`
            shows those.

        Examples
        --------
        >>> found = canvas.annotations(course=101, assignment=7)
        >>> [(note.page, note.kind, note.text) for note in found.notes][:2]
        [(1, 'highlight', 'Tighten this claim.'), (1, 'highlight', 'Will do.')]
        >>> found.omitted, found.wordless
        (0, 1)
        """
        notes, wordless = [], 0
        for file, viewer in self._viewers(course, assignment):
            body = self._session.text(
                f"{VIEWER}/2018-04-06/sessions/{viewer}/annotations", "annotations"
            )
            found, bare = _notes(file["display_name"], body)
            notes += found
            wordless += bare
        shown, room = [], BODY_LIMIT // 2
        for note in notes[offset : offset + NOTE_LIMIT]:
            room -= len(note.text)
            if room < 0:
                break
            shown.append(note)
        return Annotations(shown, max(len(notes) - offset - len(shown), 0), wordless)

    def annotated_pdfs(self, course: int, assignment: int) -> list[MirroredFile]:
        """Save the student's submitted files as PDFs with the grader's marks on them.

        Canvas draws the marks and their notes on each file its document
        viewer can show. The PDFs land in the course's directory under
        `annotated/`. A later call replaces them. Canvas records this as the
        student viewing the feedback, and marks the annotations read.

        Parameters
        ----------
        course
            Course id from `courses`.
        assignment
            Assignment id from `assignments`, `due` or `modules`.

        Returns
        -------
        list of MirroredFile
            One per file. `state` is always `downloaded`, and `updated` is the
            time of the call.

        Examples
        --------
        >>> [saved] = canvas.annotated_pdfs(course=101, assignment=7)
        >>> saved.path.endswith("Canvas/101-BIO 500/annotated/7-essay.pdf"), saved.size
        (True, 25)
        """
        root = self._course_directory(course)
        opened = list(self._viewers(course, assignment))
        names = _mirror.distinct_names([file for file, _ in opened])
        saved = []
        for file, viewer in opened:
            name = _mirror.safe_name(f"{assignment}-{names[file['id']]}")
            if not name.lower().endswith(".pdf"):
                name += ".pdf"
            target = root / "annotated" / name
            size = _mirror.store_rendered(
                self._session, self._session.render(viewer), target, root
            )
            saved.append(
                MirroredFile(
                    str(target), size, datetime.now().astimezone(), "downloaded"
                )
            )
        return saved

    def announcements(self, since: date | None = None) -> list[Announcement]:
        """List recent announcements across every course, newest first.

        Parameters
        ----------
        since
            First local day to include. Defaults to 14 days ago.

        Returns
        -------
        list of Announcement
            Long announcements are cut. `remaining` says how many characters
            are left, and `discussion` returns the full text.

        Examples
        --------
        >>> from datetime import date
        >>> [news.title for news in canvas.announcements(since=date(2026, 11, 1))]
        ['Room change', 'Welcome']
        """
        since = since or date.today() - timedelta(days=14)
        rows = self._session.pages(
            "/api/v1/announcements",
            {
                "context_codes[]": [f"course_{course.id}" for course in self.courses()],
                "start_date": datetime.combine(since, time.min)
                .astimezone()
                .isoformat(),
                "end_date": datetime.now().astimezone().isoformat(),
            },
        )
        rows = list(rows)
        found = []
        for row in rows:
            text, remaining = excerpt(prose(row.get("message")), 0, _share(len(rows)))
            found.append(
                Announcement(
                    course_id=int(row["context_code"].removeprefix("course_")),
                    id=row["id"],
                    title=row.get("title", ""),
                    posted=local_time(row.get("posted_at")),
                    author=row.get("user_name"),
                    text=text,
                    remaining=remaining,
                )
            )
        return found

    def syllabus(self, course: int, offset: int = 0) -> Prose:
        """Read a course's syllabus as plain text.

        Parameters
        ----------
        course
            Course id from `courses`.
        offset
            Characters to skip, to read on after a result whose `remaining`
            was not zero.

        Returns
        -------
        Prose
            `text` is empty when the course has no syllabus in Canvas. Look
            in `modules` for a syllabus file in that case.

        Examples
        --------
        >>> canvas.syllabus(101).text.splitlines()
        ['Schedule', '', 'Date | Topic', 'Dec 3 | Exam review']
        """
        found = self._session.read(
            f"/api/v1/courses/{course}", {"include[]": "syllabus_body"}
        )
        text, remaining = excerpt(prose(found.get("syllabus_body")), offset, BODY_LIMIT)
        return Prose(found.get("name", ""), None, text, remaining)

    def page(self, course: int, page: str, offset: int = 0) -> Prose:
        """Read one course page as plain text.

        Canvas records this as the student viewing the page.

        Parameters
        ----------
        course
            Course id from `courses`.
        page
            Page slug, the `page` field of a module item of kind `Page`.
        offset
            Characters to skip, to read on after a result whose `remaining`
            was not zero.

        Returns
        -------
        Prose

        Examples
        --------
        >>> canvas.page(course=101, page="reading-guide").text
        'Read chapters 1 to 3.'
        """
        found = self._session.read(f"/api/v1/courses/{course}/pages/{page}")
        text, remaining = excerpt(prose(found.get("body")), offset, BODY_LIMIT)
        return Prose(
            found.get("title", ""), local_time(found.get("updated_at")), text, remaining
        )

    def discussion(self, course: int, topic: int, limit: int = 50) -> Discussion:
        """Read a discussion topic or an announcement with its replies.

        Parameters
        ----------
        course
            Course id from `courses`.
        topic
            Topic id: the `id` of an announcement, or the `content_id` of a
            module item of kind `Discussion`.
        limit
            Most posts to return, in reading order.

        Returns
        -------
        Discussion
            `omitted` counts the posts left out. A long post is cut and
            reports how many characters are `remaining`.

        Examples
        --------
        >>> topic = canvas.discussion(course=101, topic=41)
        >>> [(entry.depth, entry.author) for entry in topic.entries]
        [(0, 'Pat Professor'), (1, 'Sam Student'), (0, None)]
        """
        base = f"/api/v1/courses/{course}/discussion_topics/{topic}"
        found = self._session.read(base)
        view = self._session.read(f"{base}/view")
        names = {
            person["id"]: person.get("display_name")
            for person in view.get("participants") or []
        }
        posts = []

        def walk(replies: list[dict], depth: int) -> None:
            for post in replies:
                posts.append((depth, post))
                walk(post.get("replies") or [], depth + 1)

        walk(view.get("view") or [], 0)
        entries = []
        for depth, post in posts[:limit]:
            text, left = excerpt(prose(post.get("message")), 0, _share(limit))
            entries.append(
                Entry(
                    author=names.get(post.get("user_id")),
                    posted=local_time(post.get("created_at")),
                    depth=depth,
                    text="[deleted]" if post.get("deleted") else text,
                    remaining=left,
                )
            )
        text, remaining = excerpt(prose(found.get("message")), 0, BODY_LIMIT // 2)
        return Discussion(
            title=found.get("title", ""),
            author=found.get("user_name"),
            posted=local_time(found.get("posted_at")),
            text=text,
            remaining=remaining,
            entries=entries,
            omitted=max(len(posts) - limit, 0),
        )

    def raw(self, path: str) -> RawPage:
        """GET any Canvas API path and return one page of its raw JSON.

        Use this for anything the other operations do not cover, such as
        quizzes, the inbox, rosters and groups. Only GET exists.

        Parameters
        ----------
        path
            A path under `/api/v1/`, with its query string if it needs one.
            For example `/api/v1/courses/101/quizzes?per_page=20`.

        Returns
        -------
        RawPage
            `data` is the JSON body. `next` is the path of the next page, or
            None. Pass `next` back as `path` to continue.

        Examples
        --------
        >>> page = canvas.raw("/api/v1/courses?per_page=2")
        >>> len(page.data), page.next
        (2, '/api/v1/courses?per_page=2&page=2')
        """
        url = httpx2.URL(path)
        if url.host or not url.path.startswith("/api/v1/") or ".." in url.path:
            raise CanvasError("raw takes a path under /api/v1/ on the Canvas host")
        refused = REFUSED_QUERY_KEYS & set(url.params)
        if refused or "read_status" in url.params.get_list("include[]"):
            raise CanvasError(
                f"raw refuses {sorted(refused) or 'include[]=read_status'}: "
                "it would act as someone else or change what is marked read"
            )
        if url.path == "/api/v1/canvadoc_session":
            raise CanvasError(
                "raw refuses a document viewer link: it holds no JSON, and "
                "opening it marks annotations read. Use `annotations`."
            )
        if "/conversations" in url.path:
            url = url.copy_set_param("auto_mark_as_read", "false")
        data, following = self._session.page(str(url))
        if following is None:
            return RawPage(data, None)
        following = httpx2.URL(following)
        if following.host != canvas_host():
            raise CanvasError("Canvas pointed the next page at another host")
        return RawPage(data, following.raw_path.decode())

    def _viewers(self, course: int, assignment: int) -> Iterator[tuple[dict, str]]:
        """Open the document viewer on each file of the student's submission."""
        submission = self._session.read(
            f"/api/v1/courses/{course}/assignments/{assignment}/submissions/self"
        )
        for file in submission.get("attachments") or []:
            if (file.get("preview_url") or "").startswith("/api/v1/canvadoc_session"):
                yield file, self._session.viewer(file["preview_url"])

    def _course_directory(self, course: int) -> Path:
        code = self._session.read(f"/api/v1/courses/{course}").get("course_code", "")
        return self._mirror_root / _mirror.safe_name(f"{course}-{code}")

    def _unlocked_file(self, course: int, file: int) -> dict:
        found = self._session.read(f"/api/v1/courses/{course}/files/{file}")
        if found.get("locked_for_user"):
            raise CanvasError(
                found.get("lock_explanation") or "locked by the instructor"
            )
        return found

    def _absolute(self, url: str | None) -> str | None:
        return f"https://{canvas_host()}{url}" if url and url.startswith("/") else url


def _share(posts: int) -> int:
    """Return the characters each of `posts` texts may use of one result."""
    return max(min(POST_LIMIT, BODY_LIMIT // 2 // max(posts, 1)), 20)


def _assignment_row(found: dict, submission: dict) -> AssignmentRow:
    comments = submission.get("submission_comments")
    if comments is not None:
        student = submission.get("user_id")
        comments = sum(comment.get("author_id") != student for comment in comments)
    return AssignmentRow(
        id=found["id"],
        name=found.get("name", ""),
        due=local_time(found.get("due_at")),
        points=found.get("points_possible"),
        state=submission.get("workflow_state"),
        score=submission.get("score"),
        grade=submission.get("grade"),
        late=submission.get("late"),
        missing=submission.get("missing"),
        posted=local_time(submission.get("posted_at")),
        comments=comments,
    )


def _notes(file: str, body: str) -> tuple[list[Annotation], int]:
    """Return the notes in one file's annotations, and how many marks have none."""
    try:
        entries = [
            entry for entry in json.loads(body)["data"] if not entry.get("deleted")
        ]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise CanvasError(
            "the document viewer answered with something other than annotations"
        ) from None
    entries.sort(
        key=lambda entry: (entry.get("page") or 0, entry.get("created_at") or "")
    )
    replies = {}
    for entry in entries:
        if entry.get("inreplyto"):
            replies.setdefault(entry["inreplyto"], []).append(entry)
    notes, wordless = [], 0
    for mark in entries:
        if mark.get("inreplyto"):
            continue
        thread = [
            entry
            for entry in [mark, *replies.get(mark.get("id"), [])]
            if (entry.get("contents") or "").strip()
        ]
        if not thread:
            wordless += 1
        for position, entry in enumerate(thread):
            text, remaining = excerpt(entry["contents"].strip(), 0, POST_LIMIT)
            notes.append(
                Annotation(
                    file=file,
                    page=(mark.get("page") or 0) + 1,
                    # The viewer's name for a pin is `text`.
                    kind="point" if mark.get("type") == "text" else mark.get("type"),
                    author=entry.get("user_name"),
                    posted=local_time(entry.get("created_at")),
                    reply=position > 0,
                    text=text,
                    remaining=remaining,
                )
            )
    return notes, wordless


def _day(moment: datetime | date) -> date:
    return moment.date() if isinstance(moment, datetime) else moment


def operations(canvas: Canvas) -> list[Callable]:
    """List every operation of `canvas` as a bound method, in definition order.

    The CLI and the MCP server both register exactly this list.

    Examples
    --------
    >>> [operation.__name__ for operation in operations(canvas)][:2]
    ['courses', 'due']
    """
    return [
        getattr(canvas, name)
        for name, member in vars(Canvas).items()
        if callable(member) and not name.startswith("_")
    ]
