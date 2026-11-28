"""Read-only questions a student asks of Canvas."""

from collections.abc import Callable
from pathlib import Path

import httpx2

from canvas_mcp._session import Session, canvas_host
from canvas_mcp.errors import CanvasError
from canvas_mcp.records import Course, RawPage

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


def operations(canvas: Canvas) -> list[Callable]:
    """List every operation of `canvas` as a bound method, in definition order.

    The CLI and the MCP server both register exactly this list.

    Examples
    --------
    >>> [operation.__name__ for operation in operations(canvas)][:2]
    ['courses', 'raw']
    """
    return [
        getattr(canvas, name)
        for name, member in vars(Canvas).items()
        if callable(member) and not name.startswith("_")
    ]
