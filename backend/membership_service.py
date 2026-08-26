"""Membership-card domain helpers.

The physical club remains authoritative for renewal and card issuance. This
module contains the shared rules used by payment webhooks, member APIs and the
admin workflow so those paths cannot drift apart.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any, Optional


CARD_NUMBER_RE = re.compile(r'^[A-Z0-9]{3,64}$')
CARD_STATES = {
    'pending_assignment', 'issued', 'linked', 'lost', 'replaced', 'retired'
}
MEMBERSHIP_STATES = {'active', 'pending', 'cancelled'}
CARD_ROLES = {'primary', 'additional'}


def utcnow_naive() -> datetime:
    """Return a UTC timestamp compatible with the existing naive DB columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def as_utc_naive(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def normalise_card_number(value: Any) -> str:
    """Normalise presentation whitespace/hyphens without accepting arbitrary text."""
    normalised = re.sub(r'[\s-]+', '', str(value or '')).upper()
    if not CARD_NUMBER_RE.fullmatch(normalised):
        raise ValueError('Enter the card number exactly as printed on the card.')
    return normalised


def card_number_display(card_number: Optional[str]) -> str:
    """Mask a physical card number for member-facing views."""
    if not card_number:
        return 'Awaiting number'
    suffix = str(card_number)[-4:]
    return f'•••• {suffix}'


def membership_status(membership: Any, now: Optional[datetime] = None) -> str:
    """Return the one status presented to staff and members.

    Expiry is computed from the canonical validity date rather than trusting a
    stale copied payment flag on ``users``.
    """
    now = as_utc_naive(now) or utcnow_naive()
    state = (getattr(membership, 'state', None) or 'active').lower()
    if state == 'cancelled':
        return 'cancelled'
    if state == 'pending':
        return 'pending'

    valid_until = as_utc_naive(getattr(membership, 'valid_until', None))
    if valid_until and valid_until <= now:
        return 'expired'
    if valid_until:
        days_remaining = math.ceil((valid_until - now).total_seconds() / 86400)
        if days_remaining <= 30:
            return 'expiring_soon'
    return 'active'


def membership_status_label(status: str) -> str:
    return {
        'active': 'Active',
        'expiring_soon': 'Renew soon',
        'expired': 'Expired',
        'pending': 'Pending',
        'cancelled': 'Cancelled',
    }.get(status, 'Pending')


def legacy_payment_status(status: str) -> str:
    """Map canonical status to the old fields still used by legacy UI paths."""
    if status == 'expiring_soon':
        return 'active'
    return status if status in {'active', 'pending', 'expired', 'cancelled'} else 'pending'


def sync_legacy_user_membership(user: Any, membership: Any) -> None:
    """Keep the legacy User fields coherent during the incremental migration."""
    status = membership_status(membership)
    user.membership_tier = membership.tier or user.membership_tier
    user.membership_start_date = membership.valid_from
    user.membership_expiry_date = membership.valid_until
    user.payment_status = legacy_payment_status(status)
    user.is_member = membership.state != 'cancelled'


def ensure_membership_for_user(db: Any, user: Any, create_cards: bool = True) -> Any:
    """Return a member's canonical record, backfilling missing legacy records.

    This is deliberately idempotent: Stripe retries and existing-account
    checkout edge cases must not create duplicate placeholder cards.
    """
    from database import Membership, MembershipCard

    membership = db.query(Membership).filter(Membership.owner_user_id == user.id).first()
    if membership is None:
        payment_status = (user.payment_status or 'active').lower()
        state = 'cancelled' if payment_status == 'cancelled' else (
            'pending' if payment_status == 'pending' else 'active'
        )
        membership = Membership(
            owner_user_id=user.id,
            tier=user.membership_tier or 'Annual Member',
            state=state,
            valid_from=as_utc_naive(user.membership_start_date) or as_utc_naive(user.join_date) or utcnow_naive(),
            valid_until=as_utc_naive(user.membership_expiry_date),
        )
        db.add(membership)
        db.flush()

    if not create_cards:
        return membership

    primary = db.query(MembershipCard).filter(
        MembershipCard.membership_id == membership.id,
        MembershipCard.card_role == 'primary',
    ).first()
    if primary is None:
        db.add(MembershipCard(
            membership_id=membership.id,
            card_role='primary',
            state='pending_assignment',
            holder_name=user.name,
            holder_email=user.email,
        ))

    if user.has_spouse_card:
        additional = db.query(MembershipCard).filter(
            MembershipCard.membership_id == membership.id,
            MembershipCard.card_role == 'additional',
            MembershipCard.holder_email == user.spouse_card_email,
        ).first()
        if additional is None:
            db.add(MembershipCard(
                membership_id=membership.id,
                card_role='additional',
                state='pending_assignment',
                holder_name=user.spouse_card_name,
                holder_email=user.spouse_card_email,
            ))

    return membership


def card_summary(card: Any, include_full_number: bool = False) -> dict[str, Any]:
    return {
        'id': card.id,
        'role': card.card_role,
        'state': card.state,
        'card_number': card.card_number if include_full_number else None,
        'display_number': card.card_number if include_full_number else card_number_display(card.card_number),
        'holder_name': card.holder_name,
        'holder_email': card.holder_email,
        'linked_user_id': card.linked_user_id,
        'issued_at': card.issued_at.isoformat() if card.issued_at else None,
        'linked_at': card.linked_at.isoformat() if card.linked_at else None,
        'updated_at': card.updated_at.isoformat() if card.updated_at else None,
    }


def set_membership_number(db: Any, membership: Any, raw_number: Any) -> str:
    """Assign the one shared membership number and mirror it onto every card.

    The number is printed on every physical card of this membership (primary
    and additional). Assigning it issues any pending cards.
    """
    from database import Membership

    number = normalise_card_number(raw_number)
    duplicate = db.query(Membership).filter(
        Membership.membership_number == number,
        Membership.id != membership.id,
    ).first()
    if duplicate:
        raise ValueError('That membership number is already in use by another membership.')
    membership.membership_number = number
    for card in getattr(membership, 'cards', []) or []:
        card.card_number = number
        if card.state == 'pending_assignment':
            card.state = 'issued'
            card.issued_at = card.issued_at or utcnow_naive()
    return number


def membership_can_be_linked_by_user(membership: Any, user: Any) -> bool:
    """Allow the membership owner, or any pre-recorded cardholder, to link."""
    if not membership or not user:
        return False
    if membership.owner_user_id == user.id:
        return True
    email = (user.email or '').strip().lower()
    if not email:
        return False
    return any(
        (card.holder_email or '').strip().lower() == email
        for card in getattr(membership, 'cards', []) or []
    )


def link_membership_cards_to_user(db: Any, membership: Any, user: Any) -> tuple[Any, bool]:
    """Link every card of a membership to one website account. Idempotent.

    Returns ``(membership, already_linked)``. ``already_linked`` is True when
    every card was already linked to this same account.
    """
    now = utcnow_naive()
    cards = getattr(membership, 'cards', []) or []
    already_linked = bool(cards) and all(
        card.linked_user_id == user.id for card in cards
    )
    for card in cards:
        card.linked_user_id = user.id
        card.linked_at = card.linked_at or now
        if card.state in {'issued', 'pending_assignment'}:
            card.state = 'linked'
    db.commit()
    db.refresh(membership)
    return membership, already_linked


def renewal_summary(renewal: Any) -> dict[str, Any]:
    return {
        'id': renewal.id,
        'source': renewal.source,
        'renewed_at': renewal.renewed_at.isoformat() if renewal.renewed_at else None,
        'valid_until': renewal.valid_until.isoformat() if renewal.valid_until else None,
        'note': renewal.note,
        'recorded_by_user_id': renewal.recorded_by_user_id,
        'created_at': renewal.created_at.isoformat() if renewal.created_at else None,
    }


def membership_summary(
    membership: Any,
    *,
    include_full_card_numbers: bool = False,
    include_renewals: bool = False,
) -> dict[str, Any]:
    now = utcnow_naive()
    status = membership_status(membership, now=now)
    valid_until = as_utc_naive(membership.valid_until)
    days_remaining = None
    if valid_until:
        days_remaining = max(0, math.ceil((valid_until - now).total_seconds() / 86400))

    cards = sorted(getattr(membership, 'cards', []) or [], key=lambda card: (card.card_role != 'primary', card.id))
    data = {
        'id': membership.id,
        'tier': membership.tier,
        'state': membership.state,
        'status': status,
        'status_label': membership_status_label(status),
        # The one shared number printed on every card of this membership.
        'membership_number': membership.membership_number,
        'valid_from': membership.valid_from.isoformat() if membership.valid_from else None,
        'valid_until': membership.valid_until.isoformat() if membership.valid_until else None,
        'days_remaining': days_remaining,
        'cards': [card_summary(card, include_full_number=include_full_card_numbers) for card in cards],
    }
    if include_renewals:
        renewals = sorted(getattr(membership, 'renewals', []) or [], key=lambda renewal: renewal.created_at or datetime.min, reverse=True)
        data['renewals'] = [renewal_summary(renewal) for renewal in renewals]
    return data
