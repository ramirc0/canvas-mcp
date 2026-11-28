"""The records that Canvas operations return."""

from dataclasses import dataclass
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
