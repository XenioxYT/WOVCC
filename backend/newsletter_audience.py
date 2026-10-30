"""Local newsletter consent and suppression. No external audience provider is used."""

from __future__ import annotations

from email_validator import validate_email, EmailNotValidError
from sqlalchemy import func

from database import SessionLocal, NewsletterSubscriber, NewsletterSettings, User, newsletter_utc_now


def normalize_email(value):
    try:
        return validate_email(str(value or '').strip(), check_deliverability=False).normalized.lower()
    except EmailNotValidError as exc:
        raise ValueError('Please provide a valid email address.') from exc


def set_subscription(db, email, subscribed, name='', source='website'):
    """Update consent in the caller's transaction, including the account preference."""
    email = normalize_email(email)
    subscriber = db.query(NewsletterSubscriber).filter_by(email=email).first()
    if subscriber is None:
        subscriber = NewsletterSubscriber(email=email, name=(name or '')[:255], source=source)
        db.add(subscriber)
    # A known bounced address needs correcting, not another attempt at the same mailbox.
    if subscribed and subscriber.status in ('bounced', 'invalid'):
        raise ValueError('This address could not receive mail. Please use another email address.')
    now = newsletter_utc_now()
    subscriber.status = 'active' if subscribed else 'unsubscribed'
    subscriber.source = source
    subscriber.updated_at = now
    if name:
        subscriber.name = name[:255]
    if subscribed:
        subscriber.suppression_reason = None
        subscriber.soft_bounce_count = 0
        subscriber.consent_at = now
        subscriber.unsubscribed_at = None
    else:
        subscriber.suppression_reason = 'Unsubscribed from club news.'
        subscriber.unsubscribed_at = now
    db.query(User).filter(func.lower(User.email) == email).update(
        {User.newsletter: subscribed}, synchronize_session=False,
    )
    settings = db.get(NewsletterSettings, 1)
    if subscribed and settings and settings.batch_mode:
        db.flush()
        assign_batch_groups(db, settings)
    return subscriber


def subscribe_to_newsletter(email, name=None, merge_fields=None):
    """Store a website or signup opt-in without requiring a Mailchimp account."""
    with SessionLocal() as db:
        normalized = normalize_email(email)
        existing = db.query(NewsletterSubscriber).filter_by(email=normalized).first()
        already = bool(existing and existing.status == 'active')
        set_subscription(db, normalized, True, name or '')
        db.commit()
        return {'success': True, 'already_subscribed': already,
                'message': 'You are subscribed to the WOVCC newsletter.'}


def unsubscribe_from_newsletter(email):
    with SessionLocal() as db:
        set_subscription(db, email, False, source='unsubscribe')
        db.commit()
    return {'success': True, 'message': 'You have been unsubscribed.'}


def suppress_subscriber(db, subscriber, status, reason):
    """Exclude a contact without destroying its consent/import history."""
    if status not in ('bounced', 'invalid', 'held', 'pending', 'unsubscribed'):
        raise ValueError('Unknown exclusion status.')
    subscriber.status = status
    subscriber.suppression_reason = reason[:500]
    subscriber.updated_at = newsletter_utc_now()
    db.query(User).filter(func.lower(User.email) == subscriber.email).update(
        {User.newsletter: False}, synchronize_session=False,
    )


def assign_batch_groups(db, settings):
    """Allocate new contacts without changing anyone's existing weekly group."""
    db.flush()
    size = max(1, settings.daily_limit - settings.daily_reserve) if settings.daily_limit else 275
    counts = dict(db.query(NewsletterSubscriber.batch_index, func.count(NewsletterSubscriber.id)).filter(
        NewsletterSubscriber.batch_index.is_not(None),
        NewsletterSubscriber.status.notin_(['bounced', 'invalid'])
    ).group_by(NewsletterSubscriber.batch_index).all())
    if any(count > size for count in counts.values()):
        raise ValueError('The existing weekday groups are larger than this daily allowance. Keep enough capacity for their assigned day.')
    for subscriber in db.query(NewsletterSubscriber).filter_by(status='active', batch_index=None).order_by(NewsletterSubscriber.id):
        group = next((index for index in range(7) if counts.get(index, 0) < size), None)
        if group is None:
            raise ValueError('The weekly groups are full. Increase the sending allowance before adding another group.')
        subscriber.batch_index = group
        counts[group] = counts.get(group, 0) + 1
    db.flush()


def seed_account_subscribers(db):
    """Seed existing member opt-ins once, preserving all prior suppression records."""
    existing = {email for (email,) in db.query(NewsletterSubscriber.email).all()}
    for user in db.query(User).filter(User.newsletter.is_(True)).all():
        try:
            email = normalize_email(user.email)
        except ValueError:
            continue
        if email not in existing:
            db.add(NewsletterSubscriber(email=email, name=user.name, status='active',
                                        source='member', consent_at=user.created_at))
            existing.add(email)
    db.flush()
