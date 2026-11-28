import json
import struct

import pytest

from canvas_mcp import _firefox
from canvas_mcp.errors import MissingCookie

RESTORE_ON = 'user_pref("browser.startup.page", 3);\n'


def literals_only(payload: bytes) -> bytes:
    n = len(payload)
    if n < 15:
        return bytes([n << 4]) + payload
    extra = n - 15
    return b"\xf0" + b"\xff" * (extra // 255) + bytes([extra % 255]) + payload


def mozlz4_file(payload: bytes) -> bytes:
    return _firefox.MAGIC + struct.pack("<I", len(payload)) + literals_only(payload)


def cookie(host, value, name="canvas_session", partition=""):
    return {
        "host": host,
        "name": name,
        "value": value,
        "originAttributes": {"partitionKey": partition},
    }


def profile(root, name, store=None, prefs=RESTORE_ON):
    directory = root / name
    (directory / "sessionstore-backups").mkdir(parents=True)
    (directory / "prefs.js").write_text(prefs)
    if store is not None:
        (directory / _firefox.SESSION_STORE).write_bytes(
            mozlz4_file(json.dumps(store).encode())
        )
    return directory


def read(roots, patience=0):
    return _firefox.session_cookie("canvas_session", "canvas.test", roots, patience)


def test_literals_roundtrip_through_long_lengths():
    payload = bytes(range(256)) * 3
    assert _firefox.mozlz4(mozlz4_file(payload)) == payload


def test_overlapping_match_repeats_a_pair():
    assert _firefox.lz4_block(b"\x22ab\x02\x00", 8) == b"abababab"


def test_offset_one_with_extended_length_repeats_a_byte():
    assert _firefox.lz4_block(b"\x1fa\x01\x00\x05", 25) == b"a" * 25


def test_match_followed_by_literals():
    assert _firefox.lz4_block(b"\x40abcd\x04\x00\x10z", 9) == b"abcdabcdz"


@pytest.mark.parametrize(
    ("block", "size"),
    [
        (b"\x10a\x00\x00", 5),
        (b"\x10a\x09\x00", 5),
        (b"\x1fa\x01\x00", 20),
        (b"\x20ab", 3),
    ],
)
def test_malformed_blocks_are_rejected(block, size):
    with pytest.raises(ValueError):
        _firefox.lz4_block(block, size)


def test_wrong_magic_is_rejected():
    with pytest.raises(ValueError):
        _firefox.mozlz4(b"notmozlz" + bytes(8))


def test_cookie_is_matched_by_exact_host(tmp_path):
    store = {
        "cookies": [
            cookie("files.canvas.test", "OTHER-HOST"),
            cookie("canvas.test", "SECRET-ours"),
            cookie("canvas.test", "SECRET-csrf", name="_csrf_token"),
            cookie("canvas.test", "PARTITIONED", partition="(https,elsewhere.test)"),
        ]
    }
    profile(tmp_path, "abc.default", store)
    assert read([tmp_path]) == "SECRET-ours"


def test_window_cookies_are_merged(tmp_path):
    store = {"cookies": [], "windows": [{"cookies": [cookie("canvas.test", "W")]}]}
    profile(tmp_path / "second-root", "abc.default", store)
    assert read([tmp_path / "absent-root", tmp_path / "second-root"]) == "W"


def test_same_cookie_in_both_arrays_counts_once(tmp_path):
    same = cookie("canvas.test", "S")
    profile(tmp_path, "p", {"cookies": [same], "windows": [{"cookies": [same]}]})
    assert read([tmp_path]) == "S"


def test_two_different_cookies_for_the_host_is_an_error(tmp_path):
    profile(tmp_path, "one", {"cookies": [cookie("canvas.test", "SECRET-a")]})
    profile(tmp_path, "two", {"cookies": [cookie("canvas.test", "SECRET-b")]})
    with pytest.raises(MissingCookie, match="2 different") as raised:
        read([tmp_path])
    assert "SECRET" not in str(raised.value)


def test_missing_cookie_names_profiles_and_preconditions(tmp_path):
    off = profile(tmp_path, "off", prefs="")
    on = profile(tmp_path, "on", {"cookies": [cookie("elsewhere.test", "X")]})
    with pytest.raises(MissingCookie) as raised:
        read([tmp_path])
    message = str(raised.value)
    assert f"{off} (session restore OFF, session store ABSENT)" in message
    assert f"{on} (session restore on, session store present)" in message
    assert "non-private" in message


def test_no_profiles_says_so(tmp_path):
    with pytest.raises(MissingCookie, match="none found"):
        read([tmp_path])


def test_a_miss_is_retried_after_the_store_is_rewritten(tmp_path, monkeypatch):
    directory = profile(tmp_path, "p", {"cookies": []})
    late = {"cookies": [cookie("canvas.test", "LATE")]}

    def firefox_rewrites(stores, patience):
        (directory / _firefox.SESSION_STORE).write_bytes(
            mozlz4_file(json.dumps(late).encode())
        )

    monkeypatch.setattr(_firefox, "wait_for_rewrite", firefox_rewrites)
    assert read([tmp_path], patience=20) == "LATE"
