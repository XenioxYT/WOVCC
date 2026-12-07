"""Observed engagement and authenticated provider callbacks.

Image fetches are estimates of opens, never proof of a human reading an email.
Active reading duration is collected only on the optional web edition.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from itsdangerous import URLSafeSerializer
from sqlalchemy import func

from database import (NewsletterCampaign, NewsletterDelivery, NewsletterLegacyCampaign,
                      NewsletterProviderEvent, NewsletterReadSession, NewsletterSettings,
                      NewsletterSubscriber, newsletter_utc_now)
from email_config import SITE_BASE_URL
from newsletter_audience import suppress_subscriber
from newsletter_content import UNSUBSCRIBE_PLACEHOLDER, safe_url


def token_serializer():
    return URLSafeSerializer(os.environ['JWT_SECRET_KEY'], salt='wovcc-newsletter-click-v1')


def webhook_secret():
    return hmac.new(os.environ['JWT_SECRET_KEY'].encode(), b'wovcc-newsletter-provider-events-v1', hashlib.sha256).hexdigest()


def provider_setup(settings, *, reveal_secret=False):
    result = {'connected': bool(settings.webhook_last_event_at),
              'last_event_at': iso_date(settings.webhook_last_event_at),
              'url': f'{SITE_BASE_URL}/api/newsletter/brevo-events',
              'header_name': 'X-WOVCC-Webhook-Token',
              'events': ['delivered', 'hardBounce', 'softBounce', 'blocked', 'spam', 'invalid', 'deferred', 'unsubscribed']}
    if reveal_secret:
        result['header_value'] = webhook_secret()
    return result


def iso_date(value):
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def personalize_email(campaign, delivery, unsubscribe_url):
    html = campaign.html.replace(UNSUBSCRIBE_PLACEHOLDER, unsubscribe_url)
    plain = campaign.plain_text.replace(UNSUBSCRIBE_PLACEHOLDER, unsubscribe_url)
    if not campaign.tracking_enabled or not delivery.tracking_token:
        return html, plain
    soup = BeautifulSoup(html, 'html.parser')
    for anchor in soup.find_all('a', href=True):
        target = safe_url(anchor['href'])
        if not target or urlsplit(target).scheme not in ('http', 'https'):
            continue
        if '/newsletter/unsubscribe/' in target or urlsplit(target).hostname in ('www.brevo.com', 'brevo.com'):
            continue
        token = token_serializer().dumps({'delivery': delivery.tracking_token, 'url': target})
        tracked = f'{SITE_BASE_URL}/newsletter/click/{token}'
        anchor['href'] = tracked
        plain = plain.replace(f'({target})', f'({tracked})')
    body = soup.body or soup
    online = soup.new_tag('p', style='font:11px Arial,sans-serif;text-align:center;margin:18px 0;color:#71827c')
    link = soup.new_tag('a', href=f'{SITE_BASE_URL}/newsletter/read/{delivery.tracking_token}')
    link['style'] = 'color:#1a5f5f'
    link.string = 'Read this edition online'
    online.append(link)
    body.insert(0, online)
    pixel = soup.new_tag('img', src=f'{SITE_BASE_URL}/newsletter/open/{delivery.tracking_token}.gif',
                         width='1', height='1', alt='')
    pixel['style'] = 'display:block;width:1px;height:1px;border:0'
    body.append(pixel)
    plain += f'\n\nRead online: {SITE_BASE_URL}/newsletter/read/{delivery.tracking_token}'
    return str(soup), plain


def record_open(db, delivery):
    """Atomic increments prevent two proxy fetches from overwriting one another."""
    now = newsletter_utc_now()
    db.query(NewsletterDelivery).filter_by(id=delivery.id).update({
        NewsletterDelivery.first_opened_at: func.coalesce(NewsletterDelivery.first_opened_at, now),
        NewsletterDelivery.last_opened_at: now,
        NewsletterDelivery.open_count: NewsletterDelivery.open_count + 1,
    }, synchronize_session=False)


def record_click(db, delivery):
    now = newsletter_utc_now()
    db.query(NewsletterDelivery).filter_by(id=delivery.id).update({
        NewsletterDelivery.first_clicked_at: func.coalesce(NewsletterDelivery.first_clicked_at, now),
        NewsletterDelivery.click_count: NewsletterDelivery.click_count + 1,
    }, synchronize_session=False)


def campaign_metrics(db, campaign):
    rows = db.query(NewsletterDelivery).filter_by(campaign_id=campaign.id)
    accepted = campaign.sent_count
    delivered = rows.filter(NewsletterDelivery.delivered_at.is_not(None)).count()
    hard_bounces = rows.filter_by(provider_status='hard_bounce').count()
    soft_bounces = rows.filter_by(provider_status='soft_bounce').count()
    opens = rows.filter(NewsletterDelivery.first_opened_at.is_not(None)).count()
    clicks = rows.filter(NewsletterDelivery.first_clicked_at.is_not(None)).count()
    reads = db.query(NewsletterReadSession).join(
        NewsletterDelivery, NewsletterDelivery.id == NewsletterReadSession.delivery_id
    ).filter(NewsletterDelivery.campaign_id == campaign.id, NewsletterReadSession.active_seconds > 0)
    sessions = reads.count()
    seconds = reads.with_entities(func.coalesce(func.sum(NewsletterReadSession.active_seconds), 0)).scalar()
    return {'source': 'WOVCC', 'subject': campaign.subject, 'sent_at': iso_date(campaign.scheduled_at),
            'recipients': campaign.recipient_count, 'accepted': accepted,
            'delivered': delivered, 'delivery_unknown': rows.filter_by(provider_status='accepted').count(),
            'hard_bounces': hard_bounces, 'soft_bounces': soft_bounces,
            'unique_opens': opens, 'unique_clicks': clicks,
            'open_rate': round(opens / accepted * 100, 1) if accepted else 0,
            'click_rate': round(clicks / accepted * 100, 1) if accepted else 0,
            'total_opens': rows.with_entities(func.coalesce(func.sum(NewsletterDelivery.open_count), 0)).scalar(),
            'online_readers': reads.with_entities(NewsletterReadSession.delivery_id).distinct().count(),
            'online_sessions': sessions, 'average_online_seconds': round(seconds / sessions) if sessions else None,
            'pending': 0 if campaign.status in ('cancelled', 'completed', 'expired') else rows.filter(NewsletterDelivery.status.in_(['pending', 'retry'])).count(),
            'skipped': campaign.skipped_count, 'inbox_reading_time_available': False}


def legacy_metrics(campaign):
    denominator = campaign.delivered_count
    return {'source': 'Mailchimp import', 'subject': campaign.subject, 'sent_at': iso_date(campaign.sent_at),
            'recipients': campaign.recipient_count, 'accepted': campaign.recipient_count,
            'delivered': campaign.delivered_count, 'delivery_unknown': 0,
            'hard_bounces': campaign.hard_bounces, 'soft_bounces': campaign.soft_bounces,
            'unique_opens': campaign.unique_opens, 'unique_clicks': campaign.unique_clicks,
            'total_opens': campaign.total_opens,
            'open_rate': round(campaign.unique_opens / denominator * 100, 1) if denominator else 0,
            'click_rate': round(campaign.unique_clicks / denominator * 100, 1) if denominator else 0,
            'online_readers': 0, 'online_sessions': 0, 'average_online_seconds': None,
            'pending': 0, 'skipped': 0, 'inbox_reading_time_available': False}


def stats_response(db, edition=None):
    local = db.query(NewsletterCampaign).order_by(NewsletterCampaign.id.desc()).limit(30).all()
    historical = db.query(NewsletterLegacyCampaign).order_by(NewsletterLegacyCampaign.sent_at.desc()).limit(50).all()
    choices = [{'id': f'local:{row.id}', 'subject': row.subject, 'source': 'WOVCC',
                'date': iso_date(row.created_at)} for row in local]
    choices += [{'id': f'legacy:{row.id}', 'subject': row.subject, 'source': 'Mailchimp import',
                 'date': iso_date(row.sent_at)} for row in historical]
    edition = edition or (choices[0]['id'] if choices else None)
    metrics = None
    if edition:
        match = re.fullmatch(r'(local|legacy):(\d+)', str(edition))
        if not match:
            raise ValueError('Choose a valid edition.')
        model = NewsletterCampaign if match[1] == 'local' else NewsletterLegacyCampaign
        selected = db.get(model, int(match[2]))
        if selected is None:
            raise ValueError('Edition not found.')
        metrics = campaign_metrics(db, selected) if match[1] == 'local' else legacy_metrics(selected)
    recent = [campaign_metrics(db, row) for row in local[:8]]
    recent.extend(legacy_metrics(row) for row in historical[:max(0, 8 - len(recent))])
    return {'editions': choices, 'selected': edition, 'metrics': metrics, 'recent': recent,
            'legacy_campaign_count': db.query(NewsletterLegacyCampaign).count()}


def _event_time(payload):
    raw = payload.get('ts_event') or payload.get('ts')
    if not raw and payload.get('ts_epoch'):
        raw = float(payload['ts_epoch']) / 1000
    try:
        return datetime.fromtimestamp(float(raw), timezone.utc).replace(tzinfo=None)
    except (TypeError, ValueError, OverflowError, OSError):
        return newsletter_utc_now()


def apply_provider_event(db, payload):
    custom = str(payload.get('X-Mailin-custom') or payload.get('X-Mailin-Custom') or '')
    match = re.search(r'wovcc_delivery=([\w-]{20,64})', custom)
    delivery = db.query(NewsletterDelivery).filter_by(tracking_token=match[1]).with_for_update().first() if match else None
    if delivery is None:
        return False
    if str(payload.get('email', '')).lower() != delivery.email.lower():
        return False
    kind = str(payload.get('event', '')).replace('_', '').lower()
    kinds = {'delivered': 'delivered', 'hardbounce': 'hard_bounce', 'softbounce': 'soft_bounce',
             'invalid': 'hard_bounce', 'invalidemail': 'hard_bounce', 'blocked': 'blocked',
             'spam': 'spam', 'unsubscribed': 'unsubscribed', 'deferred': 'deferred', 'error': 'error'}
    if kind not in kinds:
        return False
    event_key = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    if db.query(NewsletterProviderEvent).filter_by(event_key=event_key).first():
        return False
    kind, occurred = kinds[kind], _event_time(payload)
    db.add(NewsletterProviderEvent(delivery_id=delivery.id, event_key=event_key, kind=kind, occurred_at=occurred))
    subscriber = db.get(NewsletterSubscriber, delivery.subscriber_id)
    permanent = delivery.provider_status in ('hard_bounce', 'spam', 'unsubscribed')
    if kind == 'delivered':
        if not permanent:
            delivery.provider_status = 'delivered'
            delivery.delivered_at = occurred
            if subscriber and subscriber.status == 'active':
                subscriber.soft_bounce_count = 0
    elif kind == 'soft_bounce':
        if not permanent and (not delivery.delivered_at or occurred > delivery.delivered_at):
            delivery.provider_status = kind
            delivery.bounced_at = occurred
        if subscriber and subscriber.status == 'active' and subscriber.last_bounce_campaign_id != delivery.campaign_id:
            subscriber.soft_bounce_count += 1
            subscriber.last_bounce_campaign_id = delivery.campaign_id
            subscriber.last_bounce_at = occurred
            if subscriber.soft_bounce_count >= 3:
                suppress_subscriber(db, subscriber, 'held', 'Temporary delivery failures in three consecutive editions.')
    elif kind == 'hard_bounce':
        delivery.provider_status, delivery.bounced_at = kind, occurred
        if subscriber:
            subscriber.last_bounce_at = occurred
            suppress_subscriber(db, subscriber, 'bounced', 'Brevo reported a permanent delivery failure.')
    elif kind in ('unsubscribed', 'spam'):
        delivery.provider_status = kind
        if subscriber:
            suppress_subscriber(db, subscriber, 'unsubscribed' if kind == 'unsubscribed' else 'held',
                                'Unsubscribed through Brevo.' if kind == 'unsubscribed' else 'Reported the newsletter as spam.')
    elif not permanent:
        delivery.provider_status = kind
    settings = db.get(NewsletterSettings, 1)
    if settings:
        settings.webhook_last_event_at = newsletter_utc_now()
    db.flush()
    return True
