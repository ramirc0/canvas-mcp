from datetime import date

import pytest

from canvas_mcp import _feed
from canvas_mcp.errors import CanvasError


def vevent(*lines):
    return "\r\n".join(["BEGIN:VCALENDAR", "BEGIN:VEVENT", *lines, "END:VEVENT", ""])


def test_timed_events_become_local_and_all_day_events_stay_dates(canvas):
    essay, lab = [e for e in canvas.calendar(date(2026, 12, 2), date(2026, 12, 31))]
    assert essay.start.isoformat() == "2026-12-03T23:59:00-05:00"
    assert (
        essay.url == "https://canvas.test/calendar?include_contexts=course_101&month=12"
    )
    assert (lab.title, lab.location) == ("Lab, part 2", "Room 4; east wing")
    reading = canvas.calendar(date(2026, 12, 1), date(2026, 12, 1))
    assert [e.start for e in reading] == [date(2026, 12, 1)]


def test_events_outside_the_window_are_dropped(canvas):
    titles = [e.title for e in canvas.calendar(date(2026, 12, 1), date(2026, 12, 31))]
    assert "Next term" not in titles


@pytest.mark.parametrize(
    "line",
    [
        "DTSTART;TZID=America/New_York:20261203T235900",
        "DTSTART:20261203T235900",
        "DTSTART:20261203T235900Z\r\nRRULE:FREQ=WEEKLY",
    ],
)
def test_forms_this_parser_cannot_read_are_refused_not_guessed(line):
    with pytest.raises(CanvasError, match="calendar feed"):
        _feed.events(vevent(line, "SUMMARY:x"))


def test_missing_feed_url_is_named(canvas, monkeypatch):
    monkeypatch.delenv("CANVAS_ICS_URL")
    with pytest.raises(CanvasError, match="CANVAS_ICS_URL is not set"):
        canvas.calendar()
