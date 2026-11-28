"""Convert Canvas UTC timestamps to the student's local time."""

from datetime import datetime


def local_time(timestamp: str | None) -> datetime | None:
    """Return a Canvas UTC timestamp as an aware local datetime.

    Each instant gets its own UTC offset, so times on both sides of a
    daylight saving change are right.
    """
    if not timestamp:
        return None
    return datetime.fromisoformat(timestamp).astimezone()
