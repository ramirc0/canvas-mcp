"""Read-only questions a student asks of Canvas."""

import os
import re
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path

import httpx2

from canvas_mcp import _feed, _mirror
from canvas_mcp._session import Session, canvas_host
from canvas_mcp._timestamps import local_time
from canvas_mcp.errors import CanvasError, StaleSession
from canvas_mcp.records import (
    CalendarEvent,
    Course,
    DueItem,
    MirroredFile,
    MirrorReport,
    Module,
    ModuleItem,
    RawPage,
    SkippedFile,
)

REFUSED_QUERY_KEYS = {"as_user_id", "access_token"}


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
        if "/conversations" in url.path:
            url = url.copy_set_param("auto_mark_as_read", "false")
        data, following = self._session.page(str(url))
        if following is None:
            return RawPage(data, None)
        following = httpx2.URL(following)
        if following.host != canvas_host():
            raise CanvasError("Canvas pointed the next page at another host")
        return RawPage(data, following.raw_path.decode())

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
