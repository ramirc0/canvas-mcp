import logging
import time

import httpx2
import pytest

from canvas_mcp import _session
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


FEED = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
    "BEGIN:VEVENT\r\nDTSTART:20261204T045900Z\r\nDTEND:20261204T045900Z\r\n"
    "SUMMARY:Essay draft [BIO 500]\r\n"
    "URL:https://canvas.test/calendar?include_contexts=course_101\r\n"
    " &month=12\r\nEND:VEVENT\r\n"
    "BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20261201\r\nSUMMARY:Reading day\r\n"
    "END:VEVENT\r\n"
    "BEGIN:VEVENT\r\nDTSTART:20261210T190000Z\r\nDTEND:20261210T200000Z\r\n"
    "SUMMARY:Lab\\, part 2\r\nLOCATION:Room 4\\; east wing\r\nEND:VEVENT\r\n"
    "BEGIN:VEVENT\r\nDTSTART:20270115T190000Z\r\nSUMMARY:Next term\r\nEND:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)


def stored_file(id, name, course=101, **extra):
    return {
        "id": id,
        "display_name": name,
        "size": len(FILE_BYTES),
        "updated_at": "2026-11-02T15:00:00Z",
        "url": f"https://canvas.test/files/{id}/download?download_frd=1",
        "locked_for_user": False,
        **extra,
    }


FILE_BYTES = b"lecture bytes"

HOSTILE_MODULES = [
    {
        "id": 21,
        "position": 1,
        "name": "../../Escape",
        "items": [
            module_item(6, "File", "Hidden script", content_id=504),
            module_item(7, "File", "Exam key", content_id=505),
            module_item(8, "File", "Staff only", content_id=506),
            module_item(9, "File", "Truncated", content_id=507),
        ],
    }
]

DENIED = {"/api/v1/courses/102/files/506"}


def assignment(id, name, due, points, **submission):
    return {
        "id": id,
        "name": name,
        "due_at": due,
        "points_possible": points,
        "submission_types": ["online_upload"],
        "html_url": f"https://canvas.test/courses/101/assignments/{id}",
        "submission": {
            "user_id": 1,
            "late": False,
            "missing": False,
            "submission_comments": [],
            **submission,
        },
    }


def comment(author_id, author, when, text):
    return {
        "author_id": author_id,
        "author_name": author,
        "created_at": when,
        "comment": text,
    }


ESSAY = assignment(
    7,
    "Essay draft",
    "2026-12-04T04:59:00Z",
    20.0,
    workflow_state="graded",
    score=17.5,
    grade="17.5",
    posted_at="2026-12-05T15:00:00Z",
    submission_comments=[
        comment(2, "Pat Professor", "2026-12-05T15:00:00Z", "Strong start."),
        comment(1, "Sam Student", "2026-12-06T15:00:00Z", "Thank you."),
    ],
) | {
    "description": (
        "<p>Submit a two page draft. Use "
        '<a href="https://canvas.test/courses/101/files/503">the template</a>.</p>'
    ),
    "rubric": [{"id": "_1", "description": "Clarity", "points": 10.0}],
}

ASSIGNMENTS = [
    assignment(
        8,
        "Problem set",
        "2026-11-20T04:59:00Z",
        10.0,
        workflow_state="unsubmitted",
        missing=True,
    ),
    ESSAY,
]

ESSAY_SUBMISSION = ESSAY["submission"] | {
    "rubric_assessment": {"_1": {"points": 8.0, "comments": "Tighten the aims."}},
    "attachments": [
        {
            "id": 601,
            "display_name": "essay.pdf",
            "preview_url": "/api/v1/canvadoc_session?blob=CANARY-blob",
        },
        {"id": 602, "display_name": "data.zip", "preview_url": None},
    ],
}

VIEWER = "https://canvadocs.instructure.com"
VIEW = f"{VIEWER}/1/sessions/CANARY-viewer/view?theme=dark"


def mark(id, kind, page, when, **extra):
    return {"id": id, "type": kind, "page": page, "created_at": when, **extra}


def reply(id, parent, page, author, when, text, **extra):
    return mark(
        id,
        "commentReply",
        page,
        when,
        inreplyto=parent,
        user_name=author,
        contents=text,
        **extra,
    )


PAT, SAM = "Pat Professor", "Sam Student"

ESSAY_ANNOTATIONS = [
    mark("m2", "text", 1, "2026-12-05T15:03:00.000Z"),
    reply("r3", "m2", 1, PAT, "2026-12-05T15:03:30.000Z", "Cite the source."),
    reply("r2", "m1", 0, SAM, "2026-12-06T15:00:00.000Z", "Will do."),
    mark("m3", "highlight", 1, "2026-12-05T15:04:00.000Z"),
    mark(
        "m4",
        "freetext",
        0,
        "2026-12-05T15:02:00.000Z",
        user_name=PAT,
        contents="Good figure.",
    ),
    mark("m1", "highlight", 0, "2026-12-05T15:01:00.000Z"),
    reply("r1", "m1", 0, PAT, "2026-12-05T15:01:30.000Z", "Tighten this claim."),
    reply("r4", "m1", 0, PAT, "2026-12-05T15:05:00.000Z", "Never mind.", deleted=True),
]

ANNOUNCEMENTS = [
    {
        "id": 42,
        "context_code": "course_101",
        "title": "Room change",
        "posted_at": "2026-11-20T15:00:00Z",
        "user_name": "Pat Professor",
        "message": (
            '<p>We meet in <a href="https://canvas.test/courses/101/files/501">'
            "Room 4</a> from now on.</p>"
        ),
    },
    {
        "id": 40,
        "context_code": "course_102",
        "title": "Welcome",
        "posted_at": "2026-11-03T15:00:00Z",
        "user_name": "Lee Mentor",
        "message": "<p>" + "Welcome to the rotation. " * 200 + "</p>",
    },
]

SYLLABUS = (
    "<h2>Schedule</h2><table><tr><th>Date</th><th>Topic</th></tr>"
    "<tr><td>Dec 3</td><td>Exam review</td></tr></table>"
)

TOPIC = {
    "id": 41,
    "title": "Pick a journal club day",
    "user_name": "Pat Professor",
    "posted_at": "2026-11-10T15:00:00Z",
    "message": "<p>Which day suits you?</p>",
}

TOPIC_VIEW = {
    "participants": [
        {"id": 1, "display_name": "Sam Student"},
        {"id": 2, "display_name": "Pat Professor"},
    ],
    "view": [
        {
            "id": 1,
            "user_id": 2,
            "created_at": "2026-11-10T16:00:00Z",
            "message": "<p>I prefer Thursday.</p>",
            "replies": [{"id": 2, "user_id": 1, "message": "<p>Thursday works.</p>"}],
        },
        {"id": 3, "deleted": True},
    ],
}

ROUTES = {
    "/api/v1/courses/101/assignments": ASSIGNMENTS,
    "/api/v1/courses/104/assignments": [],
    "/api/v1/courses/101/assignments/7": ESSAY,
    "/api/v1/courses/101/assignments/7/submissions/self": ESSAY_SUBMISSION,
    "/api/v1/courses/101/assignments/8/submissions/self": ASSIGNMENTS[0]["submission"],
    "/api/v1/announcements": ANNOUNCEMENTS,
    "/api/v1/courses/101/pages/reading-guide": {
        "title": "Reading guide",
        "updated_at": "2026-11-02T15:00:00Z",
        "body": "<p>Read chapters 1 to 3.</p>",
    },
    "/api/v1/courses/101/discussion_topics/41": TOPIC,
    "/api/v1/courses/101/discussion_topics/41/view": TOPIC_VIEW,
    "/api/v1/courses/101": COURSES[0] | {"syllabus_body": SYLLABUS},
    "/api/v1/courses/102": COURSES[1],
    "/api/v1/courses/101/files/501": stored_file(501, "lecture.pdf"),
    "/api/v1/courses/101/files/502": stored_file(502, "lecture.pdf"),
    "/api/v1/courses/101/files/503": stored_file(503, "protocol.pdf"),
    "/api/v1/courses/102/files/504": stored_file(504, "../../.hidden/evil.py"),
    "/api/v1/courses/102/files/505": stored_file(
        505, "key.pdf", locked_for_user=True, lock_explanation="Locked until 12 Dec."
    ),
    "/api/v1/courses/102/files/507": stored_file(507, "short.pdf", size=99),
    "/api/v1/courses/102/modules": HOSTILE_MODULES,
    "/api/v1/users/self": {"id": 1, "name": "Sam Student"},
    "/api/v1/courses": COURSES,
    "/api/v1/planner/items": PLANNER,
    "/api/v1/courses/101/modules": MODULES,
    "/api/v1/courses/101/modules/12/items": WEEK_2_ITEMS,
    "/api/v1/courses/104/modules": [],
}


ANNOTATED_PDF = b"%PDF-1.7 essay with marks"
VIEWER_REQUESTS = []


def synthetic_viewer(request: httpx2.Request) -> httpx2.Response:
    """Serve one viewer session. Its PDF exists only once it was ordered."""
    pdf = "/1/sessions/CANARY-viewer/annotated.pdf"
    asked = (request.method, request.url.path)
    ordered = ("POST", pdf) in VIEWER_REQUESTS
    polled = asked in VIEWER_REQUESTS
    VIEWER_REQUESTS.append(asked)
    if asked == ("GET", "/2018-04-06/sessions/CANARY-viewer/annotations"):
        return httpx2.Response(200, json={"data": ESSAY_ANNOTATIONS})
    if asked == ("POST", pdf):
        return httpx2.Response(202)
    if asked == ("GET", f"{pdf}/is_ready"):
        ready = ordered and polled
        return httpx2.Response(200 if ready else 404, json={"ready": ready})
    if asked == ("GET", pdf) and ordered:
        return httpx2.Response(200, content=ANNOTATED_PDF)
    return httpx2.Response(500 if asked == ("GET", pdf) else 404)


def synthetic_canvas(request: httpx2.Request) -> httpx2.Response:
    """Serve an invented Canvas. No value here comes from a real account."""
    if request.url.host != "canvas.test":
        assert "cookie" not in request.headers
        assert "authorization" not in request.headers
    if request.url.host == "feeds.test":
        return httpx2.Response(200, text=FEED)
    if request.url.host == "files.test":
        return httpx2.Response(200, content=FILE_BYTES)
    if request.url.host == "canvadocs.instructure.com":
        return synthetic_viewer(request)
    if request.url.path == "/api/v1/canvadoc_session":
        return httpx2.Response(302, headers={"Location": VIEW})
    if request.url.path.startswith("/files/"):
        signed = f"https://files.test{request.url.path}?sf_verifier=CANARY-verifier"
        return httpx2.Response(302, headers={"Location": signed})
    if request.url.path in DENIED:
        return httpx2.Response(403, json={"status": "unauthorized"})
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
    monkeypatch.setattr(_session, "POLL_SECONDS", 0)
    VIEWER_REQUESTS.clear()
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
