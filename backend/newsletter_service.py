"""Newsletter rendering, scheduling and durable, recipient-by-recipient delivery.

The scheduler is the only sender. Web requests save a design or enqueue an
immutable edition. A PostgreSQL advisory lock prevents concurrent workers from
sending the same campaign; the delivery ledger also survives process restarts.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import smtplib
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from itsdangerous import URLSafeSerializer
from PIL import Image, ImageOps
from sqlalchemy import func, text

from database import (SessionLocal, engine, EmailSendLog, Event, ScrapedData,
                      NewsletterCampaign, NewsletterDelivery, NewsletterSettings,
                      NewsletterSubscriber)
from email_config import EmailConfig, SITE_BASE_URL, render_email_template
from newsletter_content import (UNSUBSCRIBE_PLACEHOLDER, default_document,
                                safe_url, validate_document)
from time_utils import SITE_TIMEZONE, SITE_TIMEZONE_NAME

logger = logging.getLogger(__name__)
_local_sender_lock = Lock()
_ADVISORY_LOCK_ID = 904332120


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def next_send_time(weekday, clock, *, after=None):
    """Return the next weekly instant in UTC, preserving the club's clock over DST."""
    after = after or utc_now()
    if after.tzinfo is None:
        after = after.replace(tzinfo=timezone.utc)
    local = after.astimezone(SITE_TIMEZONE)
    target_day = local.date() + timedelta(days=(weekday - local.weekday()) % 7)
    hour, minute = map(int, clock.split(':'))
    target = datetime.combine(target_day, time(hour, minute), tzinfo=SITE_TIMEZONE)
    if target <= local:
        target = datetime.combine(target_day + timedelta(days=7), time(hour, minute), tzinfo=SITE_TIMEZONE)
    return target.astimezone(timezone.utc).replace(tzinfo=None)


def get_settings(db):
    settings = db.get(NewsletterSettings, 1)
    if settings is None:
        settings = NewsletterSettings(id=1, document=json.dumps(default_document()),
                                      next_send_at=next_send_time(1, '10:00'))
        db.add(settings)
        db.flush()
    return settings


def settings_dict(settings):
    return {'document': json.loads(settings.document), 'enabled': settings.enabled,
            'send_weekday': settings.send_weekday, 'send_time': settings.send_time,
            'daily_limit': settings.daily_limit, 'daily_reserve': settings.daily_reserve,
            'timezone': SITE_TIMEZONE_NAME, 'revision': settings.revision,
            'next_send_at': iso_utc(settings.next_send_at),
            'audience_imported_at': iso_utc(settings.audience_imported_at)}


def iso_utc(value):
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def issue_day(settings):
    instant = settings.next_send_at or next_send_time(settings.send_weekday, settings.send_time)
    return instant.replace(tzinfo=timezone.utc).astimezone(SITE_TIMEZONE).date()


def audience_capacity(db, settings, *, now=None):
    today = (now or utc_now()).replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow = today + timedelta(days=1)
    counts = dict(db.query(NewsletterSubscriber.status, func.count(NewsletterSubscriber.id))
                  .group_by(NewsletterSubscriber.status).all())
    other_sends = db.query(EmailSendLog).filter(
        EmailSendLog.category != 'newsletter', EmailSendLog.sent_at >= today,
        EmailSendLog.sent_at < tomorrow,
    ).count()
    newsletter_sends = db.query(NewsletterDelivery).filter(
        NewsletterDelivery.sent_at >= today, NewsletterDelivery.sent_at < tomorrow,
    ).count()
    used = other_sends + newsletter_sends
    available = max(0, settings.daily_limit - settings.daily_reserve - used) if settings.daily_limit else None
    active = counts.get('active', 0)
    problems = []
    if not EmailConfig.is_configured():
        problems.append('Brevo SMTP is not configured on the server.')
    if active == 0:
        problems.append('Import your audience or add newsletter subscribers before sending.')
    if available is not None and active > available:
        problems.append(f'{active} subscribers exceed the {available} sends available today. '
                        'Upgrade Brevo to send the whole newsletter on the same day, then select the paid plan below.')
    return {'active': active, 'unsubscribed': counts.get('unsubscribed', 0),
            'bounced': counts.get('bounced', 0), 'used_today': used,
            'available_today': available, 'daily_limit': settings.daily_limit,
            'daily_reserve': settings.daily_reserve, 'smtp_configured': EmailConfig.is_configured(),
            'can_send': not problems, 'problems': problems}


def email_image_url(value):
    """Use JPEG/PNG for local WebP assets, including older Outlook clients.

    Never fetch arbitrary remote images. Converted images are cached by source
    path and modification time in the existing persistent uploads directory.
    """
    url = safe_url(value, image=True)
    parsed, site = urlsplit(url), urlsplit(SITE_BASE_URL)
    if parsed.netloc != site.netloc or not parsed.path.lower().endswith(('.webp', '.avif')):
        return url
    backend = Path(__file__).resolve().parent
    if parsed.path.startswith('/uploads/'):
        root, relative = backend / 'uploads', parsed.path.removeprefix('/uploads/')
    elif parsed.path.startswith('/assets/'):
        root, relative = backend.parent / 'assets', parsed.path.removeprefix('/assets/')
    else:
        return url
    source = (root / relative).resolve()
    if not source.is_relative_to(root.resolve()) or not source.is_file():
        return url
    digest = hashlib.sha256(f'{source}:{source.stat().st_mtime_ns}'.encode()).hexdigest()[:24]
    folder = backend / 'uploads' / 'newsletter'
    folder.mkdir(parents=True, exist_ok=True)
    output = folder / f'email-{digest}.png'
    if not output.exists():
        try:
            with Image.open(source) as image:
                image = ImageOps.exif_transpose(image)
                image.thumbnail((1200, 1200))
                image.save(output, 'PNG', optimize=True)
        except (OSError, ValueError):
            logger.warning('Could not convert a newsletter image to PNG')
            return url
    return f'{SITE_BASE_URL}/uploads/newsletter/{output.name}'


def build_sections(db, document, edition_date):
    """Select current, published events and bounded fixture/result date windows."""
    scraped = db.get(ScrapedData, 1)
    snapshot = scraped.to_dict() if scraped else {'fixtures': [], 'results': [], 'last_updated': None}
    sections, counts = [], {}
    for section in document['sections']:
        if not section['enabled']:
            continue
        item = dict(section)
        kind = item['type']
        if kind == 'events':
            start = datetime.combine(edition_date, time.min)
            end = start + timedelta(days=item['days'])
            events = db.query(Event).filter(
                Event.is_published.is_(True), Event.date >= start, Event.date < end,
                Event.event_status.in_(['scheduled', 'rescheduled']),
            ).order_by(Event.date, Event.id).limit(item['limit']).all()
            item['items'] = [{
                'title': event.title, 'description': event.short_description,
                'date': event.date.strftime('%a %d %b'), 'time': event.time or '',
                'location': event.location or 'WOVCC Clubhouse', 'category': event.category or 'At the club',
                'image': email_image_url(event.image_url) if item['images'] else '',
                'url': f'{SITE_BASE_URL}/events/{event.slug or event.id}',
            } for event in events]
        elif kind in ('fixtures', 'results'):
            selected = []
            for match in snapshot.get(kind, []):
                try:
                    day = date.fromisoformat(str(match.get('date_iso', ''))[:10])
                except ValueError:
                    continue
                in_window = (edition_date <= day < edition_date + timedelta(days=item['days'])) if kind == 'fixtures' else (
                    edition_date - timedelta(days=item['days']) <= day < edition_date)
                if not in_window:
                    continue
                selected.append((day, match))
            selected.sort(key=lambda pair: pair[0], reverse=kind == 'results')
            item['items'] = [{
                'team': match.get('team_name_scraping', 'WOVCC'),
                'home': match.get('home_team', ''), 'away': match.get('away_team', ''),
                'date': day.strftime('%a %d %b'), 'time': match.get('time', ''),
                'location': match.get('location', ''), 'home_score': match.get('home_score', ''),
                'away_score': match.get('away_score', ''), 'summary': match.get('summary', ''),
                'is_win': match.get('is_win') is True, 'is_loss': match.get('is_loss') is True,
                'url': safe_url(match.get('match_url')) or f'{SITE_BASE_URL}/matches',
            } for day, match in selected[:item['limit']]]
        elif kind == 'image':
            item['image_url'] = email_image_url(item['image_url'])
        elif kind == 'rich_text':
            soup = BeautifulSoup(item['html'], 'html.parser')
            for image in soup.find_all('img'):
                image['src'] = email_image_url(image.get('src'))
            item['html'] = str(soup)
        if 'items' in item:
            counts[section['id']] = len(item['items'])
            if not item['items']:
                continue  # Quiet out-of-season sections disappear from the email.
        if kind == 'image' and not item['image_url']:
            continue
        sections.append(item)
    return sections, counts, snapshot.get('last_updated')


def render_newsletter(db, document, edition_date, *, free_plan=True):
    document = validate_document(document)
    sections, counts, updated = build_sections(db, document, edition_date)
    subject = document['subject'].replace('{date}', edition_date.strftime('%d %B %Y'))
    html = render_email_template(
        'emails/newsletter.html', document=document, sections=sections,
        edition_date=edition_date.strftime('%A %d %B %Y'),
        unsubscribe_url=UNSUBSCRIBE_PLACEHOLDER, free_plan=free_plan,
        logo_url=email_image_url('/assets/logo.webp'),
    )
    soup = BeautifulSoup(html, 'html.parser')
    for element in soup(['style', 'head']):
        element.decompose()
    for anchor in soup.find_all('a', href=True):
        anchor.append(f' ({anchor["href"]})')
    plain_text = '\n'.join(line.strip() for line in soup.get_text('\n').splitlines() if line.strip())
    return {'html': html, 'plain_text': plain_text, 'subject': subject,
            'counts': counts, 'cricket_updated_at': updated,
            'edition_date': edition_date.isoformat()}


def unsubscribe_token(subscriber):
    serializer = URLSafeSerializer(os.environ['JWT_SECRET_KEY'], salt='wovcc-newsletter-unsubscribe-v1')
    # Bind to the address as well as the row, so changing an account's email cannot
    # make an old link unsubscribe an unrelated future subscription.
    return serializer.dumps({'id': subscriber.id, 'email': subscriber.email})


def read_unsubscribe_token(token):
    return URLSafeSerializer(os.environ['JWT_SECRET_KEY'], salt='wovcc-newsletter-unsubscribe-v1').loads(token)


def unsubscribe_url(subscriber):
    return f'{SITE_BASE_URL}/newsletter/unsubscribe/{unsubscribe_token(subscriber)}'


def campaign_dict(campaign):
    return {key: getattr(campaign, key) for key in (
        'id', 'subject', 'status', 'recipient_count', 'sent_count', 'failed_count', 'skipped_count', 'error',
    )} | {'scheduled_at': iso_utc(campaign.scheduled_at),
         'created_at': iso_utc(campaign.created_at), 'completed_at': iso_utc(campaign.completed_at)}


def queue_campaign(db, settings, document, edition_date, *, scheduled_at=None):
    key = f'edition:{edition_date.isoformat()}'
    existing = db.query(NewsletterCampaign).filter_by(run_key=key).first()
    if existing:
        return existing
    active = db.query(NewsletterCampaign).filter(NewsletterCampaign.status.in_(['queued', 'sending'])).first()
    if active:
        raise ValueError('An edition is already queued or sending. Wait for it to finish.')
    capacity = audience_capacity(db, settings)
    if not capacity['can_send']:
        raise ValueError(' '.join(capacity['problems']))
    rendered = render_newsletter(db, document, edition_date, free_plan=settings.daily_limit != 0)
    campaign = NewsletterCampaign(run_key=key, subject=rendered['subject'], html=rendered['html'],
                                  plain_text=rendered['plain_text'], scheduled_at=scheduled_at or utc_now())
    db.add(campaign)
    db.flush()
    subscribers = db.query(NewsletterSubscriber).filter_by(status='active').order_by(NewsletterSubscriber.id).all()
    campaign.recipient_count = len(subscribers)
    db.add_all([NewsletterDelivery(campaign_id=campaign.id, subscriber_id=subscriber.id,
                                   email=subscriber.email) for subscriber in subscribers])
    db.flush()
    return campaign


@contextmanager
def sender_lock():
    """One sender across containers; SQLite is supported for local development/tests."""
    if engine.dialect.name == 'postgresql':
        with engine.connect() as connection:
            acquired = connection.execute(text('SELECT pg_try_advisory_lock(:key)'), {'key': _ADVISORY_LOCK_ID}).scalar()
            try:
                yield bool(acquired)
            finally:
                if acquired:
                    connection.execute(text('SELECT pg_advisory_unlock(:key)'), {'key': _ADVISORY_LOCK_ID})
    else:
        acquired = _local_sender_lock.acquire(blocking=False)
        try:
            yield acquired
        finally:
            if acquired:
                _local_sender_lock.release()


def process_campaign(db, campaign, settings):
    """SMTP acceptance is recorded once. Ambiguous failures pause for human review."""
    interrupted = db.query(NewsletterDelivery).filter_by(campaign_id=campaign.id, status='sending').all()
    if interrupted:
        for delivery in interrupted:
            delivery.status = 'uncertain'
            delivery.error = 'Sender stopped during SMTP submission; check Brevo logs before taking further action.'
        campaign.status = 'paused'
        campaign.error = 'Delivery was interrupted. Uncertain recipients will not be sent another copy automatically.'
        db.commit()
        return
    campaign.status = 'sending'
    db.commit()
    pending_ids = [row[0] for row in db.query(NewsletterDelivery.id).filter_by(
        campaign_id=campaign.id, status='pending').order_by(NewsletterDelivery.id).all()]
    for delivery_id in pending_ids:
        db.refresh(campaign)
        if campaign.status != 'sending':
            return
        delivery = db.get(NewsletterDelivery, delivery_id)
        subscriber = db.get(NewsletterSubscriber, delivery.subscriber_id)
        if subscriber is None or subscriber.status != 'active' or subscriber.email != delivery.email:
            delivery.status = 'skipped'
            campaign.skipped_count += 1
            db.commit()
            continue
        db.refresh(settings)
        capacity = audience_capacity(db, settings)
        if capacity['available_today'] is not None and capacity['available_today'] < 1:
            campaign.status = 'paused'
            campaign.error = 'Daily newsletter allowance reached. Remaining recipients were not submitted to Brevo.'
            db.commit()
            return
        link = unsubscribe_url(subscriber)
        delivery.status = 'sending'
        delivery.attempted_at = utc_now()
        db.commit()  # Durable claim before performing the external operation.
        try:
            EmailConfig.send_email(
                delivery.email, campaign.subject,
                campaign.plain_text.replace(UNSUBSCRIBE_PLACEHOLDER, link),
                body_html=campaign.html.replace(UNSUBSCRIBE_PLACEHOLDER, link),
                headers={'List-Unsubscribe': f'<{link}>',
                         'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
                         'List-ID': f'WOVCC newsletter <newsletter.{urlsplit(SITE_BASE_URL).hostname}>',
                         'Message-ID': f'<newsletter-{campaign.id}-{delivery.id}@{urlsplit(SITE_BASE_URL).hostname}>'},
                category='newsletter', raise_on_error=True,
            )
        except Exception as exc:
            definite = isinstance(exc, (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused))
            delivery.status = 'failed' if definite else 'uncertain'
            delivery.error = ('Brevo rejected this submission.' if definite else
                              'SMTP outcome is uncertain; inspect Brevo logs before resending.')
            if isinstance(exc, smtplib.SMTPRecipientsRefused):
                codes = [value[0] for value in exc.recipients.values()]
                if codes and all(code in (550, 551, 553) for code in codes):
                    subscriber.status = 'bounced'
                    subscriber.updated_at = utc_now()
            campaign.failed_count += 1
            campaign.status = 'paused'
            campaign.error = delivery.error
            logger.exception('Newsletter campaign %s paused during SMTP delivery', campaign.id)
            db.commit()
            return
        delivery.status = 'sent'
        delivery.sent_at = utc_now()
        campaign.sent_count += 1
        db.commit()
    campaign.status = 'completed'
    campaign.completed_at = utc_now()
    campaign.error = None
    db.commit()


def run_newsletter_tick():
    """Called once per minute by the existing Sunday-report scheduler process."""
    with sender_lock() as acquired:
        if not acquired:
            return
        with SessionLocal() as db:
            settings = get_settings(db)
            now = utc_now()
            if settings.enabled and settings.next_send_at and settings.next_send_at <= now:
                scheduled_at = settings.next_send_at
                # Do not send stale editions after extended downtime. A short
                # restart still gets the edition out on its intended calendar day.
                age = now - scheduled_at
                if age < timedelta(hours=12):
                    try:
                        queue_campaign(db, settings, json.loads(settings.document),
                                       issue_day(settings), scheduled_at=scheduled_at)
                    except ValueError as exc:
                        logger.warning('Newsletter was not queued: %s', exc)
                        settings.enabled = False
                else:
                    logger.warning('Skipped a newsletter schedule older than 12 hours')
                settings.next_send_at = next_send_time(settings.send_weekday, settings.send_time, after=now)
            db.commit()
            campaigns = db.query(NewsletterCampaign).filter(
                NewsletterCampaign.status.in_(['queued', 'sending']),
                NewsletterCampaign.scheduled_at <= now,
            ).order_by(NewsletterCampaign.id).all()
            for campaign in campaigns:
                process_campaign(db, campaign, settings)
