import time

import pytest

from canvas_mcp._timestamps import local_time


@pytest.fixture
def new_york(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize(
    ("utc", "local"),
    [
        ("2026-11-01T03:59:00Z", "2026-10-31T23:59:00-04:00"),
        ("2026-11-02T04:59:00Z", "2026-11-01T23:59:00-05:00"),
        ("2026-03-08T04:59:00Z", "2026-03-07T23:59:00-05:00"),
        ("2026-03-09T03:59:00Z", "2026-03-08T23:59:00-04:00"),
    ],
)
def test_midnight_deadlines_stay_on_their_day_across_dst(new_york, utc, local):
    assert local_time(utc).isoformat() == local


def test_missing_timestamp_stays_missing():
    assert local_time(None) is None
