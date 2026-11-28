import logging

import pytest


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
