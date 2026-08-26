from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from membership_service import (
    card_number_display,
    membership_status,
    normalise_card_number,
)


def membership(**overrides):
    values = {
        'state': 'active',
        'valid_until': datetime(2026, 11, 1),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_normalise_card_number_removes_presentation_characters():
    assert normalise_card_number(' wovcc- 001 ') == 'WOVCC001'
    assert normalise_card_number('abc 12-3') == 'ABC123'


@pytest.mark.parametrize('value', ['', '  ', 'AB!', 'AB'])
def test_normalise_card_number_rejects_missing_or_invalid_values(value):
    with pytest.raises(ValueError):
        normalise_card_number(value)


def test_card_number_display_masks_all_but_last_four_characters():
    assert card_number_display('WOVCC001') == '•••• C001'
    assert card_number_display('ABC') == '•••• ABC'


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
