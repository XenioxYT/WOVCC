from datetime import date, datetime

from time_utils import calendar_date, event_end_iso, event_start_iso


def test_event_start_iso_uses_london_summer_offset():
    assert event_start_iso(date(2026, 8, 26), '19:45') == '2026-08-26T19:45:00+01:00'


def test_event_start_iso_uses_london_winter_offset():
    assert event_start_iso(date(2026, 12, 26), '20:00') == '2026-12-26T20:00:00+00:00'


def test_event_start_iso_accepts_12_hour_time():
    assert event_start_iso(date(2026, 8, 26), '7:45 PM') == '2026-08-26T19:45:00+01:00'


def test_event_start_iso_does_not_invent_midnight_for_unknown_time():
    assert event_start_iso(date(2026, 8, 26), 'TBC') == '2026-08-26'


def test_event_start_iso_returns_none_without_date():
    assert event_start_iso(None, '19:45') is None


def test_event_end_iso_uses_explicit_end_date_and_london_offset():
    assert event_end_iso(date(2026, 8, 26), date(2026, 8, 26), '22:30') == '2026-08-26T22:30:00+01:00'


def test_event_end_iso_uses_start_date_when_only_end_time_is_set():
    assert event_end_iso(date(2026, 12, 26), None, '21:00') == '2026-12-26T21:00:00+00:00'


def test_event_end_iso_returns_none_when_no_end_is_set():
    assert event_end_iso(date(2026, 8, 26), None, None) is None


def test_calendar_date_normalises_datetime_for_date_comparisons():
    assert calendar_date(datetime(2026, 5, 19, 20, 0)) == date(2026, 5, 19)
