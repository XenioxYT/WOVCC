"""Build Schema.org Event data from the persisted event representation.

The public detail and listing pages both use this module so their structured
-data cannot drift apart.  Optional properties are omitted unless the club
has supplied real values for them.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from urllib.parse import quote, urljoin, urlparse


EVENT_STATUS_VALUES = {
    "scheduled",
    "cancelled",
    "postponed",
    "rescheduled",
    "moved_online",
}

EVENT_STATUS_SCHEMA_URLS = {
    "scheduled": "https://schema.org/EventScheduled",
    "cancelled": "https://schema.org/EventCancelled",
    "postponed": "https://schema.org/EventPostponed",
    "rescheduled": "https://schema.org/EventRescheduled",
    "moved_online": "https://schema.org/EventMovedOnline",
}

ATTENDANCE_MODE_VALUES = {"offline", "online", "mixed"}
ATTENDANCE_MODE_SCHEMA_URLS = {
    "offline": "https://schema.org/OfflineEventAttendanceMode",
    "online": "https://schema.org/OnlineEventAttendanceMode",
    "mixed": "https://schema.org/MixedEventAttendanceMode",
}


def _absolute_url(site_base_url: str, value: str | None) -> str | None:
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return raw
    return urljoin(site_base_url.rstrip("/") + "/", raw.lstrip("/"))


def _physical_location(event: dict) -> dict:
    return {
        "@type": "Place",
        "name": event.get("location") or "Wickersley Old Village Cricket Club",
        "address": {
            "@type": "PostalAddress",
            "streetAddress": "Northfield Lane",
            "addressLocality": "Wickersley",
            "addressRegion": "South Yorkshire",
            "postalCode": "S66 2HL",
            "addressCountry": "GB",
        },
    }


def _offer_price(value):
    if value is None or value == "":
        return None
    try:
        return float(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError):
        return None


def build_event_structured_data(
    event: dict,
    site_base_url: str,
    *,
    include_context: bool = True,
) -> dict:
    """Return a JSON-serialisable Schema.org Event object.

    ``event`` is normally ``Event.to_dict()``.  This function deliberately
    does not invent end times, ticket offers or performers when those values
    are absent.  The API validates online attendance before an event can be
    saved, but the fallback behaviour here keeps malformed legacy rows from
    breaking the whole page.
    """
    base_url = site_base_url.rstrip("/")
    slug_or_id = event.get("slug") or event.get("id") or ""
    event_url = f"{base_url}/events/{quote(str(slug_or_id), safe='-_.~')}"
    status = event.get("event_status") or "scheduled"
    if status not in EVENT_STATUS_VALUES:
        status = "scheduled"
    attendance_mode = event.get("attendance_mode") or "offline"
    if attendance_mode not in ATTENDANCE_MODE_VALUES:
        attendance_mode = "offline"

    data = {
        "@type": "Event",
        "name": event.get("title") or "Event",
        "description": event.get("short_description") or "",
        "url": event_url,
        "image": [
            _absolute_url(site_base_url, event.get("image_url"))
            or f"{base_url}/assets/social-default.webp"
        ],
        "organizer": {
            "@type": "Organization",
            "name": "Wickersley Old Village Cricket Club",
            "url": base_url + "/",
        },
        "eventStatus": EVENT_STATUS_SCHEMA_URLS[status],
        "eventAttendanceMode": ATTENDANCE_MODE_SCHEMA_URLS[attendance_mode],
    }

    if event.get("start_datetime_iso"):
        data["startDate"] = event["start_datetime_iso"]
    if event.get("end_datetime_iso"):
        data["endDate"] = event["end_datetime_iso"]

    physical_location = _physical_location(event)
    virtual_url = _absolute_url(site_base_url, event.get("virtual_location_url"))
    if attendance_mode == "online" and virtual_url:
        data["location"] = {"@type": "VirtualLocation", "url": virtual_url}
    elif attendance_mode == "mixed" and virtual_url:
        data["location"] = [
            physical_location,
            {"@type": "VirtualLocation", "url": virtual_url},
        ]
    else:
        data["location"] = physical_location

    performer = (event.get("performer_name") or "").strip()
    if performer:
        data["performer"] = {"@type": "PerformingGroup", "name": performer}

    price = _offer_price(event.get("offer_price"))
    if price is not None:
        offer = {
            "@type": "Offer",
            "price": price,
            "priceCurrency": (event.get("offer_currency") or "GBP").upper(),
        }
        offer_url = _absolute_url(site_base_url, event.get("offer_url"))
        if offer_url:
            offer["url"] = offer_url
        if price == 0:
            data["isAccessibleForFree"] = True
        data["offers"] = offer

    if include_context:
        return {"@context": "https://schema.org", **data}
    return data
