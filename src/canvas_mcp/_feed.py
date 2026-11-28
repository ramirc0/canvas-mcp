"""Parse the Canvas calendar feed, an iCalendar document."""

import re
from datetime import date, datetime

from canvas_mcp.errors import CanvasError

ESCAPES = {"\\n": "\n", "\\N": "\n", "\\,": ",", "\\;": ";", "\\\\": "\\"}


def unescaped(text: str) -> str:
    return re.sub(r"\\[nN,;\\]", lambda match: ESCAPES[match[0]], text)


def moment(name: str, parameters: list[str], value: str) -> datetime | date:
    if "VALUE=DATE" in parameters:
        return datetime.strptime(value, "%Y%m%d").date()
    if not parameters and value.endswith("Z"):
        return datetime.strptime(value, "%Y%m%dT%H%M%S%z").astimezone()
    raise CanvasError(
        f"the calendar feed gives {name} in a form this tool does not read "
        f"({';'.join(parameters) or 'floating time'})"
    )


def events(feed: str) -> list[dict]:
    """Return one dict per VEVENT with `start`, `end` and its text fields.

    A timed event becomes an aware local datetime. An all-day event stays a
    date. Recurrence rules and zoned times raise, so nothing is misread.
    """
    found = []
    event = None
    for line in re.sub(r"\r?\n[ \t]", "", feed).splitlines():
        head, _, value = line.partition(":")
        name, *parameters = head.split(";")
        if line == "BEGIN:VEVENT":
            event = {}
        elif line == "END:VEVENT":
            found.append(event)
            event = None
        elif event is None:
            continue
        elif name in ("DTSTART", "DTEND"):
            event[name] = moment(name, parameters, value)
        elif name == "RRULE":
            raise CanvasError("the calendar feed holds a repeating event")
        elif name in ("SUMMARY", "LOCATION", "URL"):
            event[name] = unescaped(value)
    return found
