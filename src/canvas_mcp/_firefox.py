"""Read a session cookie out of the Firefox session store."""

import json
import struct
import time
from pathlib import Path

from canvas_mcp.errors import MissingCookie

MAGIC = b"mozLz40\0"
SESSION_STORE = "sessionstore-backups/recovery.jsonlz4"
SESSION_RESTORE_PREF = 'user_pref("browser.startup.page", 3);'


def profile_roots() -> list[Path]:
    return [Path.home() / ".mozilla/firefox", Path.home() / ".config/mozilla/firefox"]


def lz4_block(block: bytes, size: int) -> bytes:
    out = bytearray()
    i = 0
    try:
        while i < len(block):
            token = block[i]
            i += 1
            literals = token >> 4
            if literals == 15:
                while block[i] == 255:
                    literals += 255
                    i += 1
                literals += block[i]
                i += 1
            out += block[i : i + literals]
            i += literals
            if i >= len(block):
                break
            offset = block[i] | block[i + 1] << 8
            i += 2
            length = (token & 15) + 4
            if length == 19:
                while block[i] == 255:
                    length += 255
                    i += 1
                length += block[i]
                i += 1
            start = len(out) - offset
            if offset == 0 or start < 0:
                raise ValueError("LZ4 match points outside the output")
            if offset >= length:
                out += out[start : start + length]
            else:
                out += (bytes(out[start:]) * (length // offset + 1))[:length]
    except IndexError:
        raise ValueError("LZ4 block is truncated") from None
    if len(out) != size:
        raise ValueError(f"LZ4 block decoded to {len(out)} bytes, expected {size}")
    return bytes(out)


def mozlz4(raw: bytes) -> bytes:
    if raw[:8] != MAGIC:
        raise ValueError("not a mozlz4 file")
    return lz4_block(raw[12:], struct.unpack("<I", raw[8:12])[0])


def profiles(roots: list[Path]) -> list[Path]:
    return sorted(prefs.parent for root in roots for prefs in root.glob("*/prefs.js"))


def cookie_values(profile: Path, name: str, host: str) -> set[str]:
    store_path = profile / SESSION_STORE
    if not store_path.exists():
        return set()
    store = json.loads(mozlz4(store_path.read_bytes()))
    cookies = store.get("cookies", []) + [
        cookie
        for window in store.get("windows", [])
        for cookie in window.get("cookies", [])
    ]
    return {
        cookie["value"]
        for cookie in cookies
        if cookie.get("name") == name
        and cookie.get("host") == host
        and not cookie.get("originAttributes", {}).get("partitionKey")
    }


def wait_for_rewrite(stores: list[Path], patience: float) -> None:
    def mtimes() -> list[float]:
        return [store.stat().st_mtime for store in stores if store.exists()]

    before = mtimes()
    deadline = time.monotonic() + patience
    while time.monotonic() < deadline and mtimes() == before:
        time.sleep(0.5)


def session_cookie(
    name: str, host: str, roots: list[Path] | None = None, patience: float = 20.0
) -> str:
    """Return the value of the first-party cookie `name` set by exactly `host`.

    A miss waits up to `patience` seconds for Firefox to rewrite the session
    store, then reads once more before raising `MissingCookie`.
    """
    found = profiles(profile_roots() if roots is None else roots)
    for attempt in range(2):
        values = set().union(*(cookie_values(p, name, host) for p in found))
        if values or attempt:
            break
        wait_for_rewrite([p / SESSION_STORE for p in found], patience)
    if len(values) == 1:
        return values.pop()
    if values:
        raise MissingCookie(
            f"{len(values)} different {name} cookies exist for {host}. "
            "Close the extra containers or profiles that are logged into Canvas."
        )
    searched = [
        f"{p} (session restore "
        f"{'on' if SESSION_RESTORE_PREF in (p / 'prefs.js').read_text() else 'OFF'}, "
        f"session store {'present' if (p / SESSION_STORE).exists() else 'ABSENT'})"
        for p in found
    ]
    raise MissingCookie(
        f"no {name} cookie for {host}. "
        f"Profiles searched: {'; '.join(searched) or 'none found'}. "
        "Canvas must be open in a non-private Firefox window, and "
        "browser.startup.page must be 3 so Firefox saves session cookies."
    )
