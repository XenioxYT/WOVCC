from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from membership_service import (
    as_utc_naive,
    membership_status,
    membership_summary,
)


def membership(**overrides):
    values = {
        'id': 1,
        'state': 'active',
        'tier': 'Annual Member',
        'valid_until': datetime(2026, 11, 1),
        'valid_from': datetime(2026, 1, 1),
        'renewals': [],
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_membership_status_is_active_when_current():
    now = datetime(2026, 8, 26, 12, 0)
    assert membership_status(membership(), now=now) == 'active'


def test_membership_status_is_expiring_soon_for_current_membership():
    now = datetime(2026, 8, 26, 12, 0)
    assert membership_status(membership(valid_until=now + timedelta(days=14)), now=now) == 'expiring_soon'


def test_membership_status_is_expired_when_valid_until_has_passed():
    now = datetime(2026, 8, 26, 12, 0)
    assert membership_status(membership(valid_until=now - timedelta(days=1)), now=now) == 'expired'


def test_membership_status_preserves_cancelled_state():
    now = datetime(2026, 8, 26, 12, 0)
    assert membership_status(membership(state='cancelled'), now=now) == 'cancelled'


def test_membership_status_preserves_pending_state():
    now = datetime(2026, 8, 26, 12, 0)
    assert membership_status(membership(state='pending'), now=now) == 'pending'


def test_membership_summary_exposes_status_and_dates_but_no_card_data():
    summary = membership_summary(membership(valid_until=datetime(2026, 12, 1)))
    assert summary['status'] == 'active'
    assert summary['tier'] == 'Annual Member'
    assert summary['valid_until'] == '2026-12-01T00:00:00'
    assert summary['days_remaining'] >= 1
    # Card number machinery is gone from the summary.
    assert 'cards' not in summary
    assert 'membership_number' not in summary


def test_membership_summary_includes_renewals_when_requested():
    renewal = SimpleNamespace(
        id=1, source='club', renewed_at=datetime(2026, 8, 1),
        valid_until=datetime(2027, 8, 1), note='renewed at till',
        recorded_by_user_id=9, created_at=datetime(2026, 8, 1),
    )
    summary = membership_summary(membership(renewals=[renewal]), include_renewals=True)
    assert summary['renewals'][0]['note'] == 'renewed at till'
    assert summary['renewals'][0]['source'] == 'club'


def test_as_utc_naive_normalises_aware_datetimes():
    aware = datetime(2026, 8, 26, 13, 30, tzinfo=__import__('datetime').timezone.utc)
    assert as_utc_naive(aware) == datetime(2026, 8, 26, 13, 30)
    assert as_utc_naive(None) is None