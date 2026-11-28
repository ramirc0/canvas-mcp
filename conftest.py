import logging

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

ROUTES = {
    "/api/v1/users/self": {"id": 1, "name": "Sam Student"},
    "/api/v1/courses": COURSES,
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
