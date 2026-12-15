from datetime import date
from pathlib import Path

import httpx2
import pydantic
import pytest

import conftest
from canvas_mcp._session import Session
from canvas_mcp.canvas import Canvas, operations
from canvas_mcp.errors import CanvasError
from canvas_mcp.records import Annotations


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
        "/api/v1/canvadoc_session?blob=x",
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


def test_annotations_put_each_reply_under_its_mark_in_page_order(canvas):
    found = canvas.annotations(101, 7)
    assert [(n.page, n.kind, n.reply, n.author, n.text) for n in found.notes] == [
        (1, "highlight", False, "Pat Professor", "Tighten this claim."),
        (1, "highlight", True, "Sam Student", "Will do."),
        (1, "freetext", False, "Pat Professor", "Good figure."),
        (2, "point", False, "Pat Professor", "Cite the source."),
    ]
    assert (found.omitted, found.wordless) == (0, 1)
    assert {n.file for n in found.notes} == {"essay.pdf"}
    assert found.notes[0].posted.isoformat() == "2026-12-05T10:01:30-05:00"
    assert "CANARY" not in repr(found)


def test_annotations_read_on_from_an_offset(canvas):
    rest = canvas.annotations(101, 7, offset=3)
    assert [n.text for n in rest.notes] == ["Cite the source."]
    assert canvas.annotations(101, 7, offset=9) == Annotations([], 0, 1)


def test_a_submission_without_files_has_no_annotations(canvas):
    assert canvas.annotations(101, 8) == Annotations([], 0, 0)


def test_a_viewer_that_answers_something_else_is_named(canvas, monkeypatch):
    monkeypatch.setattr(canvas._session, "text", lambda url, what: "<html>")
    with pytest.raises(CanvasError, match="document viewer") as raised:
        canvas.annotations(101, 7)
    assert "CANARY" not in str(raised.value)


def test_annotated_pdfs_land_under_annotated_after_one_order_each(canvas, tmp_path):
    [saved] = canvas.annotated_pdfs(101, 7)
    target = tmp_path / "Canvas/101-BIO 500/annotated/7-essay.pdf"
    assert (saved.path, saved.state) == (str(target), "downloaded")
    assert saved.size == len(conftest.ANNOTATED_PDF)
    assert target.read_bytes() == conftest.ANNOTATED_PDF
    assert [path.name for path in target.parent.iterdir()] == ["7-essay.pdf"]
    assert [method for method, _ in conftest.VIEWER_REQUESTS].count("POST") == 1


def test_annotated_pdf_names_are_distinct_safe_and_end_in_pdf(canvas, monkeypatch):
    files = [
        {"id": 1, "display_name": "notes.docx"},
        {"id": 2, "display_name": "notes.docx"},
        {"id": 3, "display_name": "../../evil.PDF"},
    ]
    monkeypatch.setattr(
        canvas,
        "_viewers",
        lambda course, assignment: [(f, "CANARY-viewer") for f in files],
    )
    saved = [Path(file.path) for file in canvas.annotated_pdfs(101, 7)]
    assert [path.name for path in saved] == [
        "7-notes (1).docx.pdf",
        "7-notes (2).docx.pdf",
        "7-evil.PDF",
    ]
    assert {path.parent.name for path in saved} == {"annotated"}


def test_something_other_than_a_pdf_never_replaces_a_saved_one(canvas, monkeypatch):
    [saved] = canvas.annotated_pdfs(101, 7)
    monkeypatch.setattr(conftest, "ANNOTATED_PDF", b"<html>Sorry</html>")
    with pytest.raises(CanvasError, match="other than a PDF"):
        canvas.annotated_pdfs(101, 7)
    assert Path(saved.path).read_bytes().startswith(b"%PDF-")
    assert [path.name for path in Path(saved.path).parent.iterdir()] == ["7-essay.pdf"]


def test_a_submission_without_files_saves_nothing(canvas):
    assert canvas.annotated_pdfs(101, 8) == []
    assert conftest.VIEWER_REQUESTS == []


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
        "/api/v1/courses/9/assignments/1/submissions/self": {
            "attachments": [
                {"display_name": "big.pdf", "preview_url": "/api/v1/canvadoc_session"}
            ]
        },
        "/2018-04-06/sessions/big/annotations": {
            "data": [
                {"id": n, "type": "freetext", "page": n, "contents": wall}
                for n in range(400)
            ]
        },
        "/api/v1/courses/9/discussion_topics/1": {"title": "Busy", "message": wall},
        "/api/v1/courses/9/discussion_topics/1/view": {"view": [post] * 400},
        "/api/v1/announcements": [
            {"id": n, "context_code": "course_9", "message": wall} for n in range(100)
        ],
    }

    def oversized(request):
        if request.url.path == "/api/v1/canvadoc_session":
            view = "https://canvadocs.instructure.com/1/sessions/big/view"
            return httpx2.Response(302, headers={"Location": view})
        return httpx2.Response(200, json=bodies[request.url.path])

    big = Canvas(Session(httpx2.MockTransport(oversized)))
    results = {
        "syllabus": big.syllabus(9),
        "page": big.page(9, "long"),
        "assignment": big.assignment(9, 1),
        "annotations": big.annotations(9, 1),
        "discussion": big.discussion(9, 1),
        "discussion, 200 posts": big.discussion(9, 1, limit=200),
        "announcements": big.announcements(since=date(2026, 1, 1)),
    }
    for name, result in results.items():
        size = len(pydantic.TypeAdapter(type(result)).dump_json(result))
        assert size < 40_000, name
    assert results["page"].remaining == 39_999
    assert results["annotations"].omitted == 395
    assert all(note.remaining for note in results["annotations"].notes)
    assert big.annotations(9, 1, offset=5).notes[0].page == 6
    assert results["discussion"].omitted == 350
    assert all(entry.remaining for entry in results["discussion"].entries)
