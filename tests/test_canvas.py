from datetime import date

import httpx2
import pydantic
import pytest

from canvas_mcp._session import Session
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


def test_assignments_carry_the_students_own_result(canvas):
    problem_set, essay = canvas.assignments(101)
    assert (problem_set.state, problem_set.missing) == ("unsubmitted", True)
    assert (essay.score, essay.grade, essay.state) == (17.5, "17.5", "graded")
    assert essay.due.isoformat() == "2026-12-03T23:59:00-05:00"


def test_rows_count_feedback_from_others_and_carry_the_posted_time(canvas):
    problem_set, essay = canvas.assignments(101)
    assert (problem_set.comments, problem_set.posted) == (0, None)
    assert essay.comments == 1
    assert essay.posted.isoformat() == "2026-12-05T10:00:00-05:00"
    assert canvas.assignment(101, 7).summary == essay


def test_the_assignment_list_asks_canvas_for_comments(canvas, monkeypatch):
    asked = []
    monkeypatch.setattr(
        canvas._session, "pages", lambda path, params: asked.append(params) or []
    )
    canvas.assignments(101)
    assert "submission_comments" in asked[0]["include[]"]


def test_a_row_says_when_canvas_leaves_the_comments_out():
    rows = [{"id": 1, "submission": {"score": 3.0}}]
    silent = Canvas(
        Session(httpx2.MockTransport(lambda request: httpx2.Response(200, json=rows)))
    )
    assert silent.assignments(9)[0].comments is None


def test_a_course_without_assignments_is_an_empty_list(canvas):
    assert canvas.assignments(104) == []


def test_assignment_joins_rubric_ratings_and_feedback(canvas):
    essay = canvas.assignment(101, 7)
    assert essay.rubric[0].awarded == 8.0
    assert essay.feedback[0].posted.isoformat() == "2026-12-05T10:00:00-05:00"
    assert "<" not in essay.description


def test_long_text_is_cut_with_a_count_and_can_be_continued(canvas):
    essay = canvas.assignment(101, 7, offset=9)
    assert essay.description.startswith("two page draft")
    welcome = canvas.announcements(since=date(2026, 11, 1))[1]
    assert len(welcome.text) == 2000 and welcome.remaining == 2999
    assert welcome.course_id == 102


def test_syllabus_keeps_schedule_rows_readable(canvas):
    assert "Dec 3 | Exam review" in canvas.syllabus(101).text
    assert canvas.syllabus(102).text == ""


def test_discussion_flattens_replies_and_counts_what_it_omits(canvas):
    topic = canvas.discussion(101, 41)
    assert [(e.depth, e.text) for e in topic.entries] == [
        (0, "I prefer Thursday."),
        (1, "Thursday works."),
        (0, "[deleted]"),
    ]
    assert topic.text == "Which day suits you?"
    assert canvas.discussion(101, 41, limit=2).omitted == 1


def test_results_stay_within_one_tool_response_on_an_oversized_course():
    wall = "<p>" + "word " * 12_000 + "</p>"
    post = {"user_id": 1, "message": wall}
    bodies = {
        "/api/v1/courses": [{"id": 9, "course_code": "BIG", "name": "Big"}],
        "/api/v1/courses/9": {"name": "Big", "syllabus_body": wall},
        "/api/v1/courses/9/pages/long": {"title": "Long", "body": wall},
        "/api/v1/courses/9/assignments/1": {"id": 1, "description": wall},
        "/api/v1/courses/9/assignments/1/submissions/self": {},
        "/api/v1/courses/9/discussion_topics/1": {"title": "Busy", "message": wall},
        "/api/v1/courses/9/discussion_topics/1/view": {"view": [post] * 400},
        "/api/v1/announcements": [
            {"id": n, "context_code": "course_9", "message": wall} for n in range(100)
        ],
    }
    big = Canvas(
        Session(
            httpx2.MockTransport(
                lambda request: httpx2.Response(200, json=bodies[request.url.path])
            )
        )
    )
    results = {
        "syllabus": big.syllabus(9),
        "page": big.page(9, "long"),
        "assignment": big.assignment(9, 1),
        "discussion": big.discussion(9, 1),
        "discussion, 200 posts": big.discussion(9, 1, limit=200),
        "announcements": big.announcements(since=date(2026, 1, 1)),
    }
    for name, result in results.items():
        size = len(pydantic.TypeAdapter(type(result)).dump_json(result))
        assert size < 40_000, name
    assert results["page"].remaining == 39_999
    assert results["discussion"].omitted == 350
    assert all(entry.remaining for entry in results["discussion"].entries)
