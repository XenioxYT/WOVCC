from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from membership_service import (
    card_number_display,
    link_membership_cards_to_user,
    membership_can_be_linked_by_user,
    membership_status,
    normalise_card_number,
    set_membership_number,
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


class _FakeDB:
    """Chainable query stub: no duplicate membership number by default."""

    def __init__(self, existing=None):
        self._existing = existing

    def query(self, model):
        return self

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._existing

    def commit(self):
        pass

    def refresh(self, target):
        pass


def test_set_membership_number_mirrors_onto_every_card():
    primary = SimpleNamespace(state='pending_assignment', card_number=None, issued_at=None)
    additional = SimpleNamespace(state='pending_assignment', card_number=None, issued_at=None)
    membership = SimpleNamespace(id=1, membership_number=None, cards=[primary, additional])

    assert set_membership_number(_FakeDB(), membership, 'wovcc- 001') == 'WOVCC001'
    assert membership.membership_number == 'WOVCC001'
    assert primary.card_number == 'WOVCC001'
    assert additional.card_number == 'WOVCC001'
    assert primary.state == 'issued'
    assert additional.state == 'issued'


def test_set_membership_number_rejects_number_used_by_another_membership():
    membership = SimpleNamespace(id=1, membership_number=None, cards=[])
    other_membership = SimpleNamespace(id=2)
    with pytest.raises(ValueError):
        set_membership_number(_FakeDB(existing=other_membership), membership, 'WOVCC001')


def test_membership_can_be_linked_by_owner():
    user = SimpleNamespace(id=7, email='owner@example.com')
    membership = SimpleNamespace(owner_user_id=7, cards=[])
    assert membership_can_be_linked_by_user(membership, user) is True


def test_membership_can_be_linked_by_recorded_cardholder():
    user = SimpleNamespace(id=8, email='spouse@example.com')
    card = SimpleNamespace(holder_email='Spouse@Example.com')
    membership = SimpleNamespace(owner_user_id=7, cards=[card])
    assert membership_can_be_linked_by_user(membership, user) is True


def test_membership_cannot_be_linked_by_a_stranger():
    user = SimpleNamespace(id=9, email='someone@example.com')
    card = SimpleNamespace(holder_email='spouse@example.com')
    membership = SimpleNamespace(owner_user_id=7, cards=[card])
    assert membership_can_be_linked_by_user(membership, user) is False


def test_link_membership_cards_links_every_card_at_once():
    primary = SimpleNamespace(state='issued', linked_user_id=None, linked_at=None)
    additional = SimpleNamespace(state='issued', linked_user_id=None, linked_at=None)
    membership = SimpleNamespace(cards=[primary, additional])

    _membership, already = link_membership_cards_to_user(
        _FakeDB(), membership, SimpleNamespace(id=5, email='owner@example.com')
    )
    assert already is False
    assert primary.linked_user_id == 5 and primary.state == 'linked'
    assert additional.linked_user_id == 5 and additional.state == 'linked'


def test_link_membership_cards_is_idempotent():
    user = SimpleNamespace(id=5, email='owner@example.com')
    primary = SimpleNamespace(state='linked', linked_user_id=5, linked_at='x')
    membership = SimpleNamespace(cards=[primary])

    _membership, already = link_membership_cards_to_user(_FakeDB(), membership, user)
    assert already is True
    assert primary.state == 'linked'
