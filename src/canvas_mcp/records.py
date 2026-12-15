"""The records that Canvas operations return."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any


@dataclass(frozen=True)
class Course:
    """One course the student is enrolled in.

    Examples
    --------
    >>> canvas.courses()[0]
    Course(id=101, code='BIO 500', name='Methods in Biology', term='Fall 2026', score=91.5, grade='A-')
    """  # noqa: E501

    id: int
    code: str
    name: str
    term: str | None
    score: float | None
    grade: str | None


@dataclass(frozen=True)
class DueItem:
    """One dated item from the planner: an assignment, quiz, event or note.

    `submitted`, `graded`, `missing` and `late` are None for items that take
    no submission, such as calendar events.

    Examples
    --------
    >>> from datetime import date
    >>> item = canvas.due(since=date(2026, 12, 1), until=date(2026, 12, 5))[1]
    >>> item.title, item.due.isoformat(), item.submitted
    ('Essay draft', '2026-12-03T23:59:00-05:00', False)
    """

    course_id: int | None
    course: str | None
    kind: str
    id: int
    title: str
    due: datetime
    points: float | None
    submitted: bool | None
    graded: bool | None
    missing: bool | None
    late: bool | None
    url: str | None


@dataclass(frozen=True)
class CalendarEvent:
    """One entry of the calendar feed.

    `start` is a local datetime for a timed event and a plain date for an
    all-day one. The feed says nothing about submissions.

    Examples
    --------
    >>> from datetime import date
    >>> canvas.calendar(since=date(2026, 12, 1), until=date(2026, 12, 2))
    [CalendarEvent(start=datetime.date(2026, 12, 1), end=None, title='Reading day', course=None, location=None, url=None)]
    """  # noqa: E501

    start: datetime | date
    end: datetime | date | None
    title: str
    course: str | None
    location: str | None
    url: str | None


@dataclass(frozen=True)
class ModuleItem:
    """One entry of a module.

    `content_id` is the file, assignment, quiz or discussion id, depending on
    `kind`. `page` is the slug to pass to `Canvas.page` when `kind` is `Page`.
    `requirement` is the completion rule, such as `must_view`, and `completed`
    says whether the student has met it.

    Examples
    --------
    >>> canvas.modules(101)[0].items[0]
    ModuleItem(kind='File', title='Lecture 1 slides', content_id=501, page=None, indent=0, url='https://canvas.test/courses/101/modules/items/1', requirement=None, completed=None)
    """  # noqa: E501

    kind: str
    title: str
    content_id: int | None
    page: str | None
    indent: int
    url: str | None
    requirement: str | None
    completed: bool | None


@dataclass(frozen=True)
class Module:
    """One module of a course with its items in order.

    Examples
    --------
    >>> [(module.position, module.name) for module in canvas.modules(101)]
    [(1, 'Week 1'), (2, 'Week 2')]
    """

    id: int
    position: int
    name: str
    state: str | None
    items: list[ModuleItem]


@dataclass(frozen=True)
class AssignmentRow:
    """One assignment with the student's own result on it.

    `state` is the submission state: `unsubmitted`, `submitted`, `graded` or
    `pending_review`. `posted` is when the grade and the comments were
    released to the student. Canvas hides both until then. `comments` counts
    the comments other people left, and is None when Canvas does not say.

    Examples
    --------
    >>> canvas.assignments(101)[0]
    AssignmentRow(id=8, name='Problem set', due=datetime.datetime(2026, 11, 19, 23, 59, tzinfo=datetime.timezone(datetime.timedelta(days=-1, seconds=68400), 'EST')), points=10.0, state='unsubmitted', score=None, grade=None, late=False, missing=True, posted=None, comments=0)
    """  # noqa: E501

    id: int
    name: str
    due: datetime | None
    points: float | None
    state: str | None
    score: float | None
    grade: str | None
    late: bool | None
    missing: bool | None
    posted: datetime | None
    comments: int | None


@dataclass(frozen=True)
class RubricRow:
    """One rubric criterion, with the grader's rating once it is assessed.

    Examples
    --------
    >>> row = canvas.assignment(101, 7).rubric[0]
    >>> row.criterion, row.points, row.awarded, row.comment
    ('Clarity', 10.0, 8.0, 'Tighten the aims.')
    """

    criterion: str
    points: float | None
    awarded: float | None
    comment: str | None


@dataclass(frozen=True)
class Comment:
    """One comment left on the student's submission.

    Examples
    --------
    >>> canvas.assignment(101, 7).feedback[0].author
    'Pat Professor'
    """

    author: str | None
    posted: datetime | None
    text: str


@dataclass(frozen=True)
class Assignment:
    """One assignment in full: instructions, rubric and feedback.

    `remaining` counts the characters of `description` not yet returned.
    Pass that offset back to read on.

    Examples
    --------
    >>> essay = canvas.assignment(101, 7)
    >>> essay.summary.name, essay.submission_types, essay.remaining
    ('Essay draft', ['online_upload'], 0)
    """

    summary: AssignmentRow
    submission_types: list[str]
    url: str | None
    description: str
    remaining: int
    rubric: list[RubricRow]
    feedback: list[Comment]


@dataclass(frozen=True)
class Annotation:
    """One note a grader or the student left on a submitted file.

    `page` counts from 1. `kind` is the mark the note sits on: `highlight`,
    `strikeout`, `square`, `ink`, `freetext`, or `point` for a pin. `reply`
    is True when the note answers the one before it on the same mark.
    `remaining` counts the characters of `text` that were cut.

    Examples
    --------
    >>> note = canvas.annotations(101, 7).notes[1]
    >>> note.file, note.page, note.kind, note.reply, note.author, note.text
    ('essay.pdf', 1, 'highlight', True, 'Sam Student', 'Will do.')
    """

    file: str
    page: int
    kind: str
    author: str | None
    posted: datetime | None
    reply: bool
    text: str
    remaining: int


@dataclass(frozen=True)
class Annotations:
    """The notes on one submission's files, in reading order.

    `omitted` counts the notes after the last one returned. Pass the number
    of notes already read to `Canvas.annotations` as `offset` to read on.
    `wordless` counts marks with no text, such as a bare highlight.

    Examples
    --------
    >>> found = canvas.annotations(101, 7)
    >>> len(found.notes), found.omitted, found.wordless
    (4, 0, 1)
    """

    notes: list[Annotation]
    omitted: int
    wordless: int


@dataclass(frozen=True)
class Announcement:
    """One course announcement.

    `id` is a discussion topic id. Pass it to `Canvas.discussion` for the
    full text and replies when `remaining` is not zero.

    Examples
    --------
    >>> from datetime import date
    >>> news = canvas.announcements(since=date(2026, 11, 1))[0]
    >>> news.course_id, news.title, news.text
    (101, 'Room change', 'We meet in Room 4 (https://canvas.test/courses/101/files/501) from now on.')
    """  # noqa: E501

    course_id: int
    id: int
    title: str
    posted: datetime | None
    author: str | None
    text: str
    remaining: int


@dataclass(frozen=True)
class Prose:
    """A syllabus or a page as plain text.

    `remaining` counts the characters not yet returned. Pass the number of
    characters already read as `offset` to read on.

    Examples
    --------
    >>> canvas.page(101, "reading-guide")
    Prose(title='Reading guide', updated=datetime.datetime(2026, 11, 2, 10, 0, tzinfo=datetime.timezone(datetime.timedelta(days=-1, seconds=68400), 'EST')), text='Read chapters 1 to 3.', remaining=0)
    """  # noqa: E501

    title: str
    updated: datetime | None
    text: str
    remaining: int


@dataclass(frozen=True)
class Entry:
    """One post in a discussion. `depth` is 0 for a top-level post.

    Examples
    --------
    >>> reply = canvas.discussion(101, 41).entries[1]
    >>> reply.author, reply.depth, reply.text
    ('Sam Student', 1, 'Thursday works.')
    """

    author: str | None
    posted: datetime | None
    depth: int
    text: str
    remaining: int


@dataclass(frozen=True)
class Discussion:
    """A discussion topic or announcement with its posts in reading order.

    `omitted` counts the posts beyond `limit` that were left out.

    Examples
    --------
    >>> topic = canvas.discussion(101, 41, limit=1)
    >>> topic.title, len(topic.entries), topic.omitted
    ('Pick a journal club day', 1, 2)
    """

    title: str
    author: str | None
    posted: datetime | None
    text: str
    remaining: int
    entries: list[Entry]
    omitted: int


@dataclass(frozen=True)
class MirroredFile:
    """One course file on the local disk.

    `state` is `downloaded`, `unchanged` or `edited locally`. A file the
    student edited after Canvas last changed it is kept as it is. An annotated
    PDF is rendered anew on every call, so its state is always `downloaded`.

    Examples
    --------
    >>> stored = canvas.file(course=101, file=501)
    >>> stored.path.endswith("Canvas/101-BIO 500/linked/lecture.pdf"), stored.state
    (True, 'downloaded')
    """

    path: str
    size: int
    updated: datetime
    state: str


@dataclass(frozen=True)
class SkippedFile:
    """A module file the mirror left alone, and why.

    Examples
    --------
    >>> canvas.mirror(101).skipped
    [SkippedFile(title='Protocol', reason='open it in Canvas first: the module requires viewing it')]
    """  # noqa: E501

    title: str
    reason: str


@dataclass(frozen=True)
class MirrorReport:
    """What one mirror run did.

    `downloaded` and `edited_locally` hold paths relative to `root`.

    Examples
    --------
    >>> report = canvas.mirror(101)
    >>> report.downloaded
    ['01-Week 1/lecture (501).pdf', '01-Week 1/lecture (502).pdf']
    >>> canvas.mirror(101).unchanged
    2
    """

    root: str
    downloaded: list[str]
    unchanged: int
    edited_locally: list[str]
    skipped: list[SkippedFile]


@dataclass(frozen=True)
class RawPage:
    """One page of an arbitrary API response.

    `next` is the path of the following page, ready to pass back to
    `Canvas.raw`. It is None on the last page.

    Examples
    --------
    >>> canvas.raw("/api/v1/users/self")
    RawPage(data={'id': 1, 'name': 'Sam Student'}, next=None)
    """

    data: Any
    next: str | None
