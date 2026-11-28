import pytest

from canvas_mcp.canvas import Canvas, operations
from canvas_mcp.errors import CanvasError


def test_courses_are_deduplicated_by_id_only(canvas):
    courses = canvas.courses()
    assert [c.id for c in courses] == [101, 102, 103, 104]
    assert courses[1].name == courses[2].name and courses[1].code == courses[2].code


def test_operations_are_the_public_methods_in_order(canvas):
    names = [operation.__name__ for operation in operations(canvas)]
    assert names[0] == "courses" and names[-1] == "raw"
    assert names == [n for n in vars(Canvas) if not n.startswith("_")]


def test_raw_returns_one_page_and_a_path_to_the_next(canvas):
    first = canvas.raw("/api/v1/courses?per_page=2")
    assert len(first.data) == 2
    second = canvas.raw(first.next)
    assert [c["id"] for c in second.data] == [103, 101]


@pytest.mark.parametrize(
    "path",
    [
        "https://elsewhere.test/api/v1/users/self",
        "//elsewhere.test/api/v1/users/self",
        "/courses/101",
        "/api/v1/../login",
        "/api/v1/users/self?as_user_id=2",
        "/api/v1/users/self?access_token=x",
        "/api/v1/courses/1/students/submissions?include[]=read_status",
    ],
)
def test_raw_refuses_paths_that_leave_the_read_only_api(canvas, path):
    with pytest.raises(CanvasError, match="raw "):
        canvas.raw(path)


def test_raw_never_marks_a_conversation_read(canvas, monkeypatch):
    asked = []
    monkeypatch.setattr(
        canvas._session, "page", lambda url: asked.append(url) or ({}, None)
    )
    canvas.raw("/api/v1/conversations/5?include[]=participant_avatars")
    assert "auto_mark_as_read=false" in asked[0]
