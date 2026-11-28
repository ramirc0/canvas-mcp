from datetime import date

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


def test_due_filters_client_side_and_deduplicates(canvas):
    items = canvas.due(since=date(2026, 12, 1), until=date(2026, 12, 4))
    assert [(i.kind, i.id) for i in items] == [
        ("calendar_event", 31),
        ("assignment", 7),
    ]


def test_due_keeps_a_midnight_deadline_on_its_local_day(canvas):
    essay = canvas.due(since=date(2026, 12, 3), until=date(2026, 12, 3))
    assert [i.title for i in essay] == ["Essay draft"]
    assert essay[0].due.isoformat() == "2026-12-03T23:59:00-05:00"
    assert canvas.due(since=date(2026, 12, 4), until=date(2026, 12, 4)) == []


def test_due_distinguishes_owed_from_not_submittable(canvas):
    items = {i.title: i for i in canvas.due(date(2026, 11, 1), date(2026, 12, 31))}
    assert items["Seminar"].submitted is None
    assert items["Problem set"].missing is True
    assert items["Quiz 3"].submitted is True
    assert items["Essay draft"].url == "https://canvas.test/courses/101/assignments/7"


def test_modules_fetch_items_that_canvas_left_out(canvas):
    week_1, week_2 = canvas.modules(101)
    assert [i.content_id for i in week_1.items] == [501, 502]
    assert [i.title for i in week_2.items] == [
        "Reading guide",
        "Essay draft",
        "Protocol",
    ]
    assert week_2.items[0].page == "reading-guide"
    assert (week_2.items[2].requirement, week_2.items[2].completed) == (
        "must_view",
        False,
    )


def test_a_course_with_nothing_in_it_is_not_an_error(canvas):
    assert canvas.modules(104) == []
