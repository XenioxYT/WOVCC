"""Timezone-safe helpers for club calendar dates.

Event dates are stored in the existing database as naive datetimes. They are
calendar dates entered by club administrators, not UTC instants, so all
calendar comparisons are made against the Europe/London calendar day.
"""

from __future__ import annotations

import os
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


SITE_TIMEZONE_NAME = os.environ.get("SITE_TIMEZONE", "Europe/London")
try:
    SITE_TIMEZONE = ZoneInfo(SITE_TIMEZONE_NAME)
except Exception:  # pragma: no cover - only reachable with a bad deployment env
    SITE_TIMEZONE_NAME = "Europe/London"
    SITE_TIMEZONE = ZoneInfo(SITE_TIMEZONE_NAME)


def local_today() -> date:
    """Return today's date in the club's configured timezone."""
    return datetime.now(SITE_TIMEZONE).date()


def local_day_bounds(day: date | None = None) -> tuple[datetime, datetime]:
    """Return naive database bounds for one local calendar day.

    The existing Event.date column is ``DateTime`` without timezone. Keeping
    the returned values naive avoids an implicit UTC conversion by drivers
    while still applying the correct London calendar boundary.
    """
    day = day or local_today()
    start = datetime.combine(day, time.min)
    return start, start + timedelta(days=1)


def calendar_date(value: date | datetime | None) -> date | None:
    """Convert a date/datetime to its calendar date in the site timezone."""
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(SITE_TIMEZONE).date()
        return value.date()
    return value


def parse_calendar_datetime(value: str) -> datetime:
    """Parse date-only or legacy ISO datetime form values as local calendar time."""
    raw = (value or "").strip()
    if not raw:
        raise ValueError("A date is required")

    if "T" in raw or " " in raw:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(SITE_TIMEZONE).replace(tzinfo=None)
        return parsed.replace(tzinfo=None)

    return datetime.strptime(raw, "%Y-%m-%d")
