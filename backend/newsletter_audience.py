"""Local newsletter consent and a read-only migration of the Mailchimp audience."""

from __future__ import annotations

import os

import requests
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
    if subscribed and subscriber.status == 'bounced':
        raise ValueError('This address could not receive mail. Please use another email address.')
    now = newsletter_utc_now()
    subscriber.status = 'active' if subscribed else 'unsubscribed'
    subscriber.source = source
    subscriber.updated_at = now
    if name:
        subscriber.name = name[:255]
    if subscribed:
        subscriber.consent_at = now
        subscriber.unsubscribed_at = None
    else:
        subscriber.unsubscribed_at = now
    db.query(User).filter(func.lower(User.email) == email).update(
        {User.newsletter: subscribed}, synchronize_session=False,
    )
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


def import_mailchimp_audience(db, *, http=requests):
    """Import all statuses atomically; never resubscribe someone who opted out locally.

    Mailchimp is read only. Pending/unsubscribed/cleaned records are retained as
    suppressions before account opt-ins are considered, so old flags cannot
    reactivate an address that previously unsubscribed.
    """
    key, list_id = os.getenv('MAILCHIMP_API_KEY'), os.getenv('MAILCHIMP_LIST_ID')
    if not key or not list_id:
        raise ValueError('Mailchimp credentials are not configured on the server.')
    server = key.rsplit('-', 1)[-1]
    if not server.isalnum():
        raise ValueError('The Mailchimp server configuration is invalid.')
    offset, imported, ignored = 0, 0, 0
    while True:
        response = http.get(
            f'https://{server}.api.mailchimp.com/3.0/lists/{list_id}/members',
            auth=('anystring', key), timeout=30,
            params={'count': 1000, 'offset': offset,
                    'fields': 'members.email_address,members.status,members.merge_fields,total_items'},
        )
        response.raise_for_status()
        payload = response.json()
        members = payload.get('members', [])
        for member in members:
            try:
                email = normalize_email(member.get('email_address'))
            except ValueError:
                ignored += 1
                continue
            existing = db.query(NewsletterSubscriber).filter_by(email=email).first()
            if existing and existing.source != 'mailchimp':
                continue
            fields = member.get('merge_fields', {})
            name = ' '.join(str(fields.get(key, '') or '') for key in ('FNAME', 'LNAME')).strip()
            status = {'subscribed': 'active', 'cleaned': 'bounced'}.get(member.get('status'), 'unsubscribed')
            if existing is None:
                existing = NewsletterSubscriber(email=email, source='mailchimp')
                db.add(existing)
            existing.name = name[:255]
            existing.status = status
            existing.updated_at = newsletter_utc_now()
            db.query(User).filter(func.lower(User.email) == email).update(
                {User.newsletter: status == 'active'}, synchronize_session=False,
            )
            if status != 'active':
                existing.unsubscribed_at = newsletter_utc_now()
            db.flush()
            imported += 1
        offset += len(members)
        if offset >= payload.get('total_items', offset):
            break
        if not members:
            raise ValueError('Mailchimp returned an incomplete audience. Nothing was imported.')
    # Only new addresses are seeded from member consent; existing suppressions always win.
    seed_account_subscribers(db)
    settings = db.get(NewsletterSettings, 1)
    if settings:
        settings.audience_imported_at = newsletter_utc_now()
    db.flush()
    return {'imported': imported, 'ignored': ignored,
            'active': db.query(NewsletterSubscriber).filter_by(status='active').count()}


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
