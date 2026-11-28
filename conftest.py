import logging
import time

import httpx2
import pytest

from canvas_mcp._session import Session
from canvas_mcp.canvas import Canvas


def course(id, code, name, score=None, grade=None):
    return {
        "id": id,
        "course_code": code,
        "name": name,
        "term": {"name": "Fall 2026"},
        "enrollments": [
            {"computed_current_score": score, "computed_current_grade": grade}
        ],
    }


COURSES = [
    course(101, "BIO 500", "Methods in Biology", 91.5, "A-"),
    course(102, "BIO 850", "Research Rotation"),
    course(103, "BIO 850", "Research Rotation"),
    course(101, "BIO 500", "Methods in Biology", 91.5, "A-"),
    course(104, "BIO 620", "Seminar Without Assignments"),
]


def planned(kind, id, title, when, flags=False, points=None, course=101):
    return {
        "course_id": course,
        "context_name": "Methods in Biology",
        "plannable_type": kind,
        "plannable_id": id,
        "plannable_date": when,
        "plannable": {"title": title, "points_possible": points},
        "submissions": flags,
        "html_url": f"/courses/{course}/{kind}s/{id}",
    }


def flags(submitted=False, missing=False):
    return {"submitted": submitted, "graded": False, "late": False, "missing": missing}


PLANNER = [
    planned(
        "assignment", 8, "Problem set", "2026-11-20T04:59:00Z", flags(missing=True)
    ),
    planned("calendar_event", 31, "Seminar", "2026-12-02T17:00:00Z"),
    planned("assignment", 7, "Essay draft", "2026-12-04T04:59:00Z", flags(), 20.0),
    planned("assignment", 7, "Essay draft", "2026-12-04T04:59:00Z", flags(), 20.0),
    planned("quiz", 12, "Quiz 3", "2026-12-06T04:59:00Z", flags(submitted=True)),
    planned("assignment", 9, "Final report", "2027-02-01T04:59:00Z", flags(), 100.0),
]


def module_item(id, kind, title, **extra):
    return {
        "id": id,
        "type": kind,
        "title": title,
        "indent": 0,
        "html_url": f"https://canvas.test/courses/101/modules/items/{id}",
        **extra,
    }


WEEK_2_ITEMS = [
    module_item(3, "Page", "Reading guide", page_url="reading-guide"),
    module_item(4, "Assignment", "Essay draft", content_id=7),
    module_item(
        5,
        "File",
        "Protocol",
        content_id=503,
        completion_requirement={"type": "must_view", "completed": False},
    ),
]

MODULES = [
    {
        "id": 11,
        "position": 1,
        "name": "Week 1",
        "state": "completed",
        "items": [
            module_item(1, "File", "Lecture 1 slides", content_id=501),
            module_item(2, "File", "Lecture 1 notes", content_id=502),
        ],
    },
    {"id": 12, "position": 2, "name": "Week 2", "state": "unlocked"},
]

ROUTES = {
    "/api/v1/users/self": {"id": 1, "name": "Sam Student"},
    "/api/v1/courses": COURSES,
    "/api/v1/planner/items": PLANNER,
    "/api/v1/courses/101/modules": MODULES,
    "/api/v1/courses/101/modules/12/items": WEEK_2_ITEMS,
    "/api/v1/courses/104/modules": [],
}


def synthetic_canvas(request: httpx2.Request) -> httpx2.Response:
    """Serve an invented Canvas. No value here comes from a real account."""
    body = ROUTES.get(request.url.path)
    if body is None:
        return httpx2.Response(404, json={"errors": [{"message": "not found"}]})
    if not isinstance(body, list):
        return httpx2.Response(200, json=body)
    size = min(int(request.url.params.get("per_page", 10)), 2)
    page = int(request.url.params.get("page", 1))
    rows = body[(page - 1) * size : page * size]
    headers = {}
    if page * size < len(body):
        following = request.url.copy_set_param("page", page + 1)
        headers["Link"] = f'<{following}>; rel="next"'
    return httpx2.Response(200, json=rows, headers=headers)


@pytest.fixture(autouse=True)
def canary(monkeypatch, capfd, caplog, tmp_path):
    """Fail any test that lets a secret reach output, logs or files."""
    monkeypatch.setenv("CANVAS_HOST", "canvas.test")
    monkeypatch.setenv("CANVAS_TOKEN", "CANARY-token")
    monkeypatch.setenv("CANVAS_ICS_URL", "https://feeds.test/CANARY-feed.ics")
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    caplog.set_level(logging.DEBUG)
    yield
    captured = capfd.readouterr()
    assert "CANARY" not in captured.out + captured.err + caplog.text
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert b"CANARY" not in path.read_bytes(), path


@pytest.fixture
def canvas(tmp_path):
    session = Session(httpx2.MockTransport(synthetic_canvas))
    return Canvas(session, mirror_root=tmp_path / "Canvas")


@pytest.fixture(autouse=True)
def canvas_in_doctests(doctest_namespace, canvas):
    doctest_namespace["canvas"] = canvas
