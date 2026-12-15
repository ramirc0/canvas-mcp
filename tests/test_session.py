import httpx2
import pytest

from canvas_mcp import _firefox, _session
from canvas_mcp.errors import CanvasError, MissingCookie, NotPermitted, StaleSession


def session(handler):
    return _session.Session(httpx2.MockTransport(handler))


def json_ok(body, **headers):
    return httpx2.Response(200, json=body, headers=headers)


def test_token_wins_and_goes_out_as_a_bearer_header():
    seen = []

    def handler(request):
        seen.append(request.headers)
        return json_ok({"id": 1})

    assert session(handler).read("/api/v1/users/self") == {"id": 1}
    assert seen[0]["authorization"] == "Bearer CANARY-token"
    assert "cookie" not in seen[0]


def test_cookie_is_used_when_no_token_is_set(monkeypatch):
    monkeypatch.delenv("CANVAS_TOKEN")
    asked = []

    def cookie(name, host):
        asked.append((name, host))
        return "CANARY-cookie"

    monkeypatch.setattr(_firefox, "session_cookie", cookie)
    seen = []

    def handler(request):
        seen.append(request.headers)
        return json_ok([])

    session(handler).read("/api/v1/courses")
    assert asked == [("canvas_session", "canvas.test")]
    assert seen[0]["cookie"] == "canvas_session=CANARY-cookie"
    assert "authorization" not in seen[0]


def test_missing_host_is_named(monkeypatch):
    monkeypatch.delenv("CANVAS_HOST")
    with pytest.raises(CanvasError, match="CANVAS_HOST is not set"):
        session(lambda request: json_ok({})).read("/api/v1/users/self")


def test_constructing_a_session_reads_nothing(monkeypatch):
    monkeypatch.delenv("CANVAS_HOST")
    monkeypatch.delenv("CANVAS_TOKEN")
    _session.Session(httpx2.MockTransport(lambda request: json_ok({})))


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_writes_are_refused_before_they_are_sent(method):
    sent = []
    pinned = _session.Pinned(httpx2.MockTransport(sent.append), "canvas.test")
    client = httpx2.Client(transport=pinned)
    with pytest.raises(CanvasError, match=f"refused {method}"):
        client.request(method, "https://canvas.test/api/v1/courses/1")
    assert sent == []


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_no_client_a_session_holds_can_send_a_write(method):
    sent = []
    canvas = session(lambda request: sent.append(request) or json_ok({}))
    for client in (canvas._bare, canvas._connect()):
        with pytest.raises(CanvasError, match=f"refused {method}"):
            client.request(method, "https://canvas.test/api/v1/courses/1")
    assert sent == []


@pytest.mark.parametrize(
    "url", ["https://elsewhere.test/api/v1/x", "http://canvas.test/api/v1/x"]
)
def test_other_hosts_and_plain_http_never_see_the_credential(url):
    sent = []
    canvas = session(lambda request: sent.append(request) or json_ok({}))
    with pytest.raises(CanvasError, match="refused GET"):
        canvas.read(url)
    assert sent == []


def test_pagination_follows_link_headers_past_the_first_page():
    def handler(request):
        if request.url.params.get("page") == "2":
            return json_ok([{"id": 3}])
        assert request.url.params["per_page"] == "100"
        return json_ok(
            [{"id": 1}, {"id": 2}],
            Link='<https://canvas.test/api/v1/courses?page=2&per_page=100>; rel="next"',
        )

    items = list(session(handler).pages("/api/v1/courses"))
    assert [item["id"] for item in items] == [1, 2, 3]


def test_a_next_link_on_another_host_fails_loudly():
    def handler(request):
        return json_ok([], Link='<https://elsewhere.test/api/v1/x>; rel="next"')

    with pytest.raises(CanvasError, match="refused GET"):
        list(session(handler).pages("/api/v1/courses"))


def test_while_prefix_is_stripped():
    def handler(request):
        return httpx2.Response(200, text='while(1);{"id": 7}')

    assert session(handler).read("/api/v1/users/self") == {"id": 7}


def test_dead_session_is_named_after_one_fresh_resolve(monkeypatch):
    monkeypatch.delenv("CANVAS_TOKEN")
    cookies = iter(["CANARY-old", "CANARY-older"])
    monkeypatch.setattr(_firefox, "session_cookie", lambda name, host: next(cookies))
    seen = []

    def handler(request):
        seen.append(request.headers["cookie"])
        return httpx2.Response(401, json={"status": "unauthenticated"})

    with pytest.raises(StaleSession) as raised:
        session(handler).read("/api/v1/planner/items")
    assert len(seen) == 2 and seen[0] != seen[1]
    assert "CANARY" not in str(raised.value)


def test_a_fresh_cookie_recovers_without_an_error(monkeypatch):
    monkeypatch.delenv("CANVAS_TOKEN")
    cookies = iter(["CANARY-old", "CANARY-new"])
    monkeypatch.setattr(_firefox, "session_cookie", lambda name, host: next(cookies))

    def handler(request):
        if "old" in request.headers["cookie"]:
            return httpx2.Response(401, json={"status": "unauthenticated"})
        return json_ok([{"id": 1}])

    assert session(handler).read("/api/v1/courses") == [{"id": 1}]


def test_redirect_to_login_is_a_dead_session():
    def handler(request):
        return httpx2.Response(302, headers={"Location": "https://canvas.test/login"})

    with pytest.raises(StaleSession):
        session(handler).read("/api/v1/courses")


@pytest.mark.parametrize("status", [401, 403])
def test_a_denied_resource_is_not_a_dead_session(status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx2.Response(status, json={"status": "unauthorized"})

    with pytest.raises(NotPermitted, match="/api/v1/courses/9/files"):
        session(handler).read("/api/v1/courses/9/files")
    assert len(calls) == 1


def test_missing_cookie_propagates(monkeypatch):
    monkeypatch.delenv("CANVAS_TOKEN")

    def no_cookie(name, host):
        raise MissingCookie("no canvas_session cookie")

    monkeypatch.setattr(_firefox, "session_cookie", no_cookie)
    with pytest.raises(MissingCookie):
        session(lambda request: json_ok({})).read("/api/v1/users/self")


def test_not_found_and_server_errors_name_the_path_only():
    def handler(request):
        return httpx2.Response(404 if "missing" in request.url.path else 500)

    canvas = session(handler)
    with pytest.raises(CanvasError, match="Canvas has no /api/v1/missing$"):
        canvas.read("/api/v1/missing", {"secret": "CANARY-param"})
    with pytest.raises(CanvasError, match="HTTP 500 for /api/v1/broken$"):
        canvas.read("/api/v1/broken")


def test_a_json_read_that_redirects_is_named_without_its_target():
    def handler(request):
        return httpx2.Response(
            302, headers={"Location": "https://viewer.test/sessions/CANARY-id/view"}
        )

    with pytest.raises(CanvasError) as raised:
        session(handler).read("/api/v1/canvadoc_session", {"blob": "CANARY-blob"})
    assert str(raised.value) == (
        "Canvas redirects /api/v1/canvadoc_session instead of answering with JSON"
    )


VIEWER = "https://canvadocs.instructure.com"


def test_viewer_returns_only_the_session_id():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx2.Response(
            302, headers={"Location": f"{VIEWER}/1/sessions/CANARY-id/view?theme=dark"}
        )

    opened = session(handler).viewer("/api/v1/canvadoc_session?blob=CANARY-blob")
    assert opened == "CANARY-id"
    assert seen[0].url.params["blob"] == "CANARY-blob"
    assert seen[0].headers["authorization"] == "Bearer CANARY-token"


@pytest.mark.parametrize(
    "location",
    [
        "https://elsewhere.test/1/sessions/CANARY-id/view",
        f"{VIEWER}.elsewhere.test/1/sessions/CANARY-id/view",
        "http://canvadocs.instructure.com/1/sessions/CANARY-id/view",
        f"{VIEWER}/1/sessions/CANARY-id/edit",
        f"{VIEWER}/1/sessions/CANARY-id/extra/view",
        None,
    ],
)
def test_a_viewer_anywhere_else_is_refused_without_its_url(location):
    def handler(request):
        if location is None:
            return json_ok({})
        return httpx2.Response(302, headers={"Location": location})

    with pytest.raises(CanvasError, match="document viewer") as raised:
        session(handler).viewer("/api/v1/canvadoc_session?blob=CANARY-blob")
    assert "CANARY" not in str(raised.value)


RENDER = f"{VIEWER}/1/sessions/CANARY-id/annotated.pdf"


@pytest.mark.parametrize(
    ("method", "url", "body"),
    [
        ("PUT", RENDER, None),
        ("DELETE", RENDER, None),
        ("PATCH", RENDER, None),
        ("POST", RENDER, b"x"),
        ("POST", f"{RENDER}?page=1", None),
        ("POST", f"{RENDER}/is_ready", None),
        ("POST", f"{VIEWER}/1/sessions/CANARY-id/annotations", None),
        ("POST", f"{VIEWER}/2018-04-06/sessions/CANARY-id/annotated.pdf", None),
        ("POST", f"{VIEWER}/1/sessions/CANARY-id/more/annotated.pdf", None),
        ("POST", f"{VIEWER}.elsewhere.test/1/sessions/CANARY-id/annotated.pdf", None),
        ("POST", RENDER.replace("https", "http"), None),
    ],
)
def test_a_near_miss_of_the_render_post_is_never_sent(method, url, body):
    sent = []
    canvas = session(lambda request: sent.append(request) or httpx2.Response(202))
    with pytest.raises(CanvasError, match=f"refused {method}") as raised:
        canvas._bare.request(method, url, content=body)
    assert "CANARY" not in str(raised.value)
    assert sent == []


def test_the_credentialed_client_refuses_the_render_post(monkeypatch):
    monkeypatch.setenv("CANVAS_HOST", "canvadocs.instructure.com")
    sent = []
    canvas = session(lambda request: sent.append(request) or httpx2.Response(202))
    with pytest.raises(CanvasError, match="refused POST"):
        canvas._connect().post(RENDER)
    assert sent == []


def test_a_redirected_render_post_is_not_replayed():
    sent = []

    def handler(request):
        sent.append(request.url.host)
        return httpx2.Response(
            307,
            headers={"Location": "https://elsewhere.test/1/sessions/x/annotated.pdf"},
        )

    with pytest.raises(CanvasError, match="refused POST"):
        session(handler).render("CANARY-id")
    assert sent == ["canvadocs.instructure.com"]


def test_render_orders_the_pdf_bare_and_waits_until_it_is_ready(monkeypatch):
    monkeypatch.setattr(_session, "POLL_SECONDS", 0)
    seen = []

    def handler(request):
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers
        seen.append((request.method, str(request.url)))
        if request.method == "POST":
            return httpx2.Response(202)
        if len(seen) < 4:
            return httpx2.Response(404, json={"ready": False})
        return httpx2.Response(200, json={"ready": True})

    assert session(handler).render("CANARY-id") == RENDER
    assert seen == [("POST", RENDER)] + [("GET", f"{RENDER}/is_ready")] * 3


@pytest.mark.parametrize(
    ("order", "poll", "requests", "reason"),
    [
        (500, 404, 1, "HTTP 500"),
        (202, 500, 2, "HTTP 500"),
        (202, 404, 1 + _session.POLLS, "did not finish"),
    ],
)
def test_render_gives_up_with_a_named_error(monkeypatch, order, poll, requests, reason):
    monkeypatch.setattr(_session, "POLL_SECONDS", 0)
    sent = []

    def handler(request):
        sent.append(request)
        return httpx2.Response(order if request.method == "POST" else poll)

    with pytest.raises(CanvasError, match=reason) as raised:
        session(handler).render("CANARY-id")
    assert "CANARY" not in str(raised.value)
    assert len(sent) == requests


def test_secret_urls_go_out_bare_and_stay_out_of_errors(tmp_path):
    seen = []

    def handler(request):
        seen.append(request)
        if "gone" in request.url.path:
            return httpx2.Response(404)
        if request.url.host == "canvas.test":
            return httpx2.Response(
                302, headers={"Location": "https://files.test/blob?token=CANARY-b"}
            )
        return httpx2.Response(200, content=b"lecture bytes")

    canvas = session(handler)
    target = tmp_path / "lecture.pdf"
    url = "https://canvas.test/files/5/download?verifier=CANARY-verifier"
    assert canvas.download(url, target, "file 5") == 13
    assert target.read_bytes() == b"lecture bytes"
    assert canvas.text("https://feeds.test/CANARY-feed.ics", "calendar feed")
    carried = {r.url.host for r in seen if "authorization" in r.headers}
    assert carried == {"canvas.test"}
    assert all("cookie" not in r.headers for r in seen)

    for call in (
        lambda: canvas.text("https://feeds.test/gone/CANARY.ics", "calendar feed"),
        lambda: canvas.download("https://files.test/gone/CANARY", target, "file 5"),
        lambda: canvas.text("http://feeds.test/CANARY.ics", "calendar feed"),
    ):
        with pytest.raises(CanvasError) as raised:
            call()
        assert "CANARY" not in str(raised.value)
        assert raised.value.__context__ is None or raised.value.__suppress_context__
