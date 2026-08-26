"""Membership domain helpers.

The physical club remains authoritative for membership status and renewals.
This module contains the shared rules used by payment webhooks, member APIs
and the admin workflow so those paths cannot drift apart.

Spouse/additional-card entitlement lives on ``users.has_spouse_card``; there
are no per-card records or card numbers in the system (owner decision,
2026-08-26).
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Optional


MEMBERSHIP_STATES = {'active', 'pending', 'cancelled'}


def utcnow_naive() -> datetime:
    """Return a UTC timestamp compatible with the existing naive DB columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def as_utc_naive(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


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
    """Keep the legacy User fields coherent with the canonical record."""
    status = membership_status(membership)
    user.membership_tier = membership.tier or user.membership_tier
    user.membership_start_date = membership.valid_from
    user.membership_expiry_date = membership.valid_until
    user.payment_status = legacy_payment_status(status)
    user.is_member = membership.state != 'cancelled'


def ensure_membership_for_user(db: Any, user: Any) -> Any:
    """Return a member's canonical record, backfilling missing legacy records.

    This is deliberately idempotent: Stripe retries and existing-account
    checkout edge cases must not create duplicate membership rows.
    """
    from database import Membership

    membership = db.query(Membership).filter(Membership.owner_user_id == user.id).first()
    if membership is not None:
        return membership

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
    return membership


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


def membership_summary(membership: Any, *, include_renewals: bool = False) -> dict[str, Any]:
    now = utcnow_naive()
    status = membership_status(membership, now=now)
    valid_until = as_utc_naive(membership.valid_until)
    days_remaining = None
    if valid_until:
        days_remaining = max(0, math.ceil((valid_until - now).total_seconds() / 86400))

    data = {
        'id': membership.id,
        'tier': membership.tier,
        'state': membership.state,
        'status': status,
        'status_label': membership_status_label(status),
        'valid_from': membership.valid_from.isoformat() if membership.valid_from else None,
        'valid_until': membership.valid_until.isoformat() if membership.valid_until else None,
        'days_remaining': days_remaining,
    }
    if include_renewals:
        renewals = sorted(
            getattr(membership, 'renewals', []) or [],
            key=lambda renewal: renewal.created_at or datetime.min,
            reverse=True,
        )
        data['renewals'] = [renewal_summary(renewal) for renewal in renewals]
    return data