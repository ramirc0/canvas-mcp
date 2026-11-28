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
class MirroredFile:
    """One course file on the local disk.

    `state` is `downloaded`, `unchanged` or `edited locally`. A file the
    student edited after Canvas last changed it is kept as it is.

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
