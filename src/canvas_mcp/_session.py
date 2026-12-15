"""Authenticated, GET-only reads from one Canvas host."""

import json
import logging
import os
import re
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2

from canvas_mcp import _firefox
from canvas_mcp.errors import CanvasError, NotPermitted, StaleSession

# httpx2 logs every request URL at INFO. File and feed URLs are bearer secrets.
logging.getLogger("httpx2").setLevel(logging.WARNING)


VIEWER = "https://canvadocs.instructure.com"
VIEW = re.compile(re.escape(VIEWER) + r"/1/sessions/([^/?#]+)/view(\?.*)?")
RENDER = re.compile(re.escape(VIEWER) + r"/1/sessions/[^/?#]+/annotated\.pdf")
POLLS = 20
POLL_SECONDS = 1.5


def canvas_host() -> str:
    host = os.environ.get("CANVAS_HOST")
    if not host:
        raise CanvasError(
            "CANVAS_HOST is not set. Set it to the Canvas host name, "
            "such as school.instructure.com."
        )
    return host


def credential_headers(host: str) -> dict[str, str]:
    token = os.environ.get("CANVAS_TOKEN")
    if token:
        return {"Authorization": f"Bearer {token}"}
    return {
        "Cookie": f"canvas_session={_firefox.session_cookie('canvas_session', host)}"
    }


class ReadOnly(httpx2.BaseTransport):
    """Refuse every request that is not a GET over https.

    One other request passes: the empty POST that asks the document viewer to
    render an annotated PDF. It changes nothing in the course.
    """

    def __init__(self, inner: httpx2.BaseTransport):
        self.inner = inner

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        url = request.url
        render = (
            request.method == "POST"
            and RENDER.fullmatch(str(url))
            and request.headers.get("content-length") == "0"
        )
        if (request.method, url.scheme) != ("GET", "https") and not render:
            raise CanvasError(
                f"refused {request.method} {url.scheme}://{url.host}. "
                "Only GET over https leaves this client."
            )
        return self.inner.handle_request(request)


class Pinned(httpx2.BaseTransport):
    """Refuse every request that is not a GET over https to one host."""

    def __init__(self, inner: httpx2.BaseTransport, host: str):
        self.inner = inner
        self.host = host

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        url = request.url
        if (request.method, url.scheme, url.host) != ("GET", "https", self.host):
            raise CanvasError(
                f"refused {request.method} {url.scheme}://{url.host}. "
                f"Only GET https://{self.host} carries the credential."
            )
        return self.inner.handle_request(request)


def is_dead_session(response: httpx2.Response) -> bool:
    if response.is_redirect:
        return "/login" in response.headers.get("location", "")
    return response.status_code == 401 and denial(response) != "unauthorized"


def denial(response: httpx2.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    return body.get("status") if isinstance(body, dict) else None


class Session:
    """Lazy connection to Canvas. Nothing is read until the first request."""

    def __init__(self, transport: httpx2.BaseTransport | None = None):
        self._transport = ReadOnly(transport or httpx2.HTTPTransport())
        self._client: httpx2.Client | None = None
        self._lock = threading.Lock()
        self._bare = httpx2.Client(
            transport=self._transport, follow_redirects=True, timeout=60
        )

    def _connect(self) -> httpx2.Client:
        host = canvas_host()
        return httpx2.Client(
            base_url=f"https://{host}",
            headers=credential_headers(host),
            transport=Pinned(self._transport, host),
            timeout=30,
        )

    def _send(self, url: str, params: dict | None) -> httpx2.Response:
        with self._lock:
            for _ in range(2):
                if self._client is None:
                    self._client = self._connect()
                try:
                    response = self._client.get(url, params=params)
                except httpx2.HTTPError as error:
                    reason = type(error).__name__
                    raise CanvasError(f"could not reach Canvas: {reason}") from None
                if not is_dead_session(response):
                    return response
                self._client.close()
                self._client = None
        raise StaleSession(
            "Canvas rejected the credential. Log into Canvas in Firefox "
            "again, or replace CANVAS_TOKEN if it is set."
        )

    def _response(self, url: str, params: dict | None) -> httpx2.Response:
        path = httpx2.URL(url).path
        response = self._send(url, params)
        if denial(response) == "unauthorized":
            raise NotPermitted(f"Canvas denies this student access to {path}")
        if response.status_code == 404:
            raise CanvasError(f"Canvas has no {path}")
        if response.status_code != 200 and not response.is_redirect:
            raise CanvasError(f"Canvas answered HTTP {response.status_code} for {path}")
        return response

    def page(self, url: str, params: dict | None = None) -> tuple[Any, str | None]:
        """Return one response body and the URL of the next page, if any."""
        response = self._response(url, params)
        if response.is_redirect:
            path = httpx2.URL(url).path
            raise CanvasError(f"Canvas redirects {path} instead of answering with JSON")
        body = json.loads(response.text.removeprefix("while(1);"))
        return body, response.links.get("next", {}).get("url")

    def read(self, path: str, params: dict | None = None) -> Any:
        """Return the JSON body of one GET."""
        return self.page(path, params)[0]

    def pages(self, path: str, params: dict | None = None) -> Iterator[Any]:
        """Yield every item of a paginated list, following `Link` headers."""
        body, following = self.page(path, {"per_page": 100, **(params or {})})
        yield from body
        while following:
            body, following = self.page(following)
            yield from body

    def viewer(self, preview: str) -> str:
        """Open the document viewer on a submitted file and return its session id.

        The id is a secret. Whoever holds it can annotate as the student.
        Canvas marks the file's annotations read when it opens the viewer.
        """
        location = self._response(preview, None).headers.get("location", "")
        opened = VIEW.fullmatch(location)
        if opened is None:
            raise CanvasError("Canvas did not open its document viewer on this file")
        return opened[1]

    def render(self, viewer: str) -> str:
        """Order an annotated PDF from a viewer session and return its URL once ready.

        The order is the one request this client sends that is not a GET. It
        goes out without the credential.
        """
        url = f"{VIEWER}/1/sessions/{viewer}/annotated.pdf"
        try:
            ordered = self._bare.post(url)
            if not ordered.is_success:
                raise CanvasError(
                    f"the document viewer answered HTTP {ordered.status_code} "
                    "to a render order"
                )
            for _ in range(POLLS):
                ready = self._bare.get(f"{url}/is_ready")
                if ready.status_code == 200:
                    return url
                if ready.status_code != 404:
                    raise CanvasError(
                        f"the document viewer answered HTTP {ready.status_code} "
                        "while rendering"
                    )
                time.sleep(POLL_SECONDS)
        except httpx2.HTTPError as error:
            reason = type(error).__name__
            raise CanvasError(
                f"could not reach the document viewer: {reason}"
            ) from None
        raise CanvasError(
            f"the document viewer did not finish in {POLLS * POLL_SECONDS:.0f} seconds"
        )

    def text(self, url: str, what: str) -> str:
        """Return the body at a secret URL, sent without the credential."""
        try:
            response = self._bare.get(url)
        except httpx2.HTTPError as error:
            reason = type(error).__name__
            raise CanvasError(f"could not fetch the {what}: {reason}") from None
        if response.status_code != 200:
            raise CanvasError(f"the {what} answered HTTP {response.status_code}")
        return response.text

    def download(self, url: str, target: Path, what: str) -> int:
        """Stream a file URL to `target` and return the byte count.

        A URL on the Canvas host is asked once with the credential, for the
        signed location Canvas redirects to. Every later hop goes out bare.
        """
        if httpx2.URL(url).host == canvas_host():
            url = self._response(url, None).headers.get("location", url)
        try:
            with self._bare.stream("GET", url) as response:
                if response.status_code != 200:
                    raise CanvasError(
                        f"{what} answered HTTP {response.status_code} on download"
                    )
                with target.open("wb") as out:
                    return sum(out.write(chunk) for chunk in response.iter_bytes())
        except httpx2.HTTPError as error:
            reason = type(error).__name__
            raise CanvasError(f"could not download {what}: {reason}") from None
