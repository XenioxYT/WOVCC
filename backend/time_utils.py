"""Timezone-safe helpers for club calendar dates.

Event dates are stored in the existing database as naive datetimes. They are
calendar dates entered by club administrators, not UTC instants, so all
calendar comparisons are made against the Europe/London calendar day.
"""

from __future__ import annotations

import os
import re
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


def parse_clock_time(value: str | None) -> time | None:
    """Parse the time formats historically accepted by Event.time.

    The admin form submits 24-hour ``HH:MM`` values, while legacy rows may
    contain ``h:mm AM/PM`` text. Return ``None`` for blank or invalid values.
    """
    raw_time = (value or "").strip().upper()
    if not raw_time:
        return None

    match = re.fullmatch(r"(\d{1,2}):(\d{2})(?:\s*([AP]M))?", raw_time)
    if not match:
        return None

    hour = int(match.group(1))
    minute = int(match.group(2))
    meridiem = match.group(3)
    if minute > 59:
        return None
    if meridiem:
        if hour < 1 or hour > 12:
            return None
        if meridiem == "AM":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
    elif hour > 23:
        return None

    return time(hour, minute)


def event_start_iso(event_date: date | datetime | None, event_time: str | None = None) -> str | None:
    """Return an ISO-8601 local start value for event structured data.

    Event.date is stored as a calendar date and Event.time is a separate
    administrator-entered value. When a recognised time is available, include
    the correct Europe/London offset. If the time is missing or not parseable,
    return the date only rather than inventing midnight.
    """
    day = calendar_date(event_date)
    if day is None:
        return None

    parsed_time = parse_clock_time(event_time)
    if parsed_time is None:
        return day.isoformat()

    local_start = datetime.combine(day, parsed_time, tzinfo=SITE_TIMEZONE)
    return local_start.isoformat(timespec="seconds")


def event_end_iso(
    event_date: date | datetime | None,
    end_date: date | datetime | None = None,
    end_time: str | None = None,
) -> str | None:
    """Return an ISO-8601 local end value, omitting it when unset.

    An end time without an explicit end date belongs to the event's start
    calendar day. An end date without a time is emitted as a date-only value,
    which is preferable to inventing midnight.
    """
    day = calendar_date(end_date or event_date)
    if day is None:
        return None

    parsed_time = parse_clock_time(end_time)
    if parsed_time is None:
        if end_date is None and not (end_time or "").strip():
            return None
        return day.isoformat()

    local_end = datetime.combine(day, parsed_time, tzinfo=SITE_TIMEZONE)
    return local_end.isoformat(timespec="seconds")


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
