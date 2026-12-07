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
import math
import re
import secrets
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from itsdangerous import URLSafeSerializer
from PIL import Image, ImageOps
from sqlalchemy import func, text

from database import (SessionLocal, engine, EmailSendLog, Event, FootballScrapedData,
                      ScrapedData, NewsletterCampaign, NewsletterDelivery,
                      NewsletterSettings, NewsletterSubscriber)
from email_config import EmailConfig, SITE_BASE_URL, render_email_template
from newsletter_content import (OPTIONAL_TEXT_DEFAULTS, UNSUBSCRIBE_PLACEHOLDER,
                                default_document, safe_url, validate_document)
from newsletter_audience import suppress_subscriber, assign_batch_groups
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
                                      send_weekday=0, next_send_at=next_send_time(0, '10:00'))
        db.add(settings)
        db.flush()
    return settings


def settings_dict(settings):
    # Older saved designs predate the optional header/sign-off fields.
    document = {**OPTIONAL_TEXT_DEFAULTS, **json.loads(settings.document)}
    return {'document': document, 'enabled': settings.enabled,
            'send_weekday': settings.send_weekday, 'send_time': settings.send_time,
            'daily_limit': settings.daily_limit, 'daily_reserve': settings.daily_reserve,
            'batch_mode': settings.batch_mode, 'tracking_enabled': settings.tracking_enabled,
            'timezone': SITE_TIMEZONE_NAME, 'revision': settings.revision,
            'next_send_at': iso_utc(settings.next_send_at),
            'audience_imported_at': iso_utc(settings.audience_imported_at),
            'audience_cleaned_at': iso_utc(settings.audience_cleaned_at),
            'mailchimp_disconnected_at': iso_utc(settings.mailchimp_disconnected_at)}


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
    # The reserve is for other mail, including mail already sent today. Using
    # five of those slots should not shrink a scheduled 275-person cohort.
    available = max(0, min(settings.daily_limit - settings.daily_reserve - newsletter_sends,
                           settings.daily_limit - used)) if settings.daily_limit else None
    active = counts.get('active', 0)
    problems = []
    if not EmailConfig.is_configured():
        problems.append('Brevo SMTP is not configured on the server.')
    if active == 0:
        problems.append('Import your audience or add newsletter subscribers before sending.')
    if not settings.batch_mode and available is not None and active > available:
        problems.append(f'{active} subscribers exceed the {available} sends available today. '
                        'Enable daily batching to continue over subsequent days.')
    budget = max(1, settings.daily_limit - settings.daily_reserve) if settings.daily_limit else None
    return {'active': active, 'unsubscribed': counts.get('unsubscribed', 0),
            'bounced': counts.get('bounced', 0), 'used_today': used,
            'newsletters_today': newsletter_sends, 'other_emails_today': other_sends,
            'invalid': counts.get('invalid', 0), 'held': counts.get('held', 0), 'pending': counts.get('pending', 0),
            'total': sum(counts.values()), 'batch_days': math.ceil(active / budget) if budget else 1,
            'daily_newsletter_budget': budget, 'batch_mode': settings.batch_mode,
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


def _football_tokens(name):
    cleaned = re.sub(r'[^a-z0-9]+', ' ', str(name or '').lower()).strip()
    stop = {'fc', 'cc', 'afc', 'over', 'veterans', 'vets', 'old', 'village', 'wickersley', 'the', 'o45', 'o45s', '45', '45s', 'united', 'athletic', 'mw'}
    return [tok for tok in cleaned.split() if len(tok) >= 3 and tok not in stop]


def _match_facebook_post_to_result(result, fb_posts, used_post_ids):
    """Match a @JokerWickFC Facebook post to an FA Full-Time result within +/- 4 days."""
    try:
        result_day = date.fromisoformat(str(result.get('date_iso', ''))[:10])
    except ValueError:
        return None
    opp = result.get('away_team') if result.get('is_home') else result.get('home_team')
    opp_tokens = _football_tokens(opp)
    r_home_score = result.get('home_score')
    r_away_score = result.get('away_score')

    best_post, best_score = None, 0
    for post in fb_posts:
        pid = post.get('post_id')
        if pid and pid in used_post_ids:
            continue
        try:
            post_day = date.fromisoformat(str(post.get('date_iso', ''))[:10])
        except ValueError:
            continue
        day_diff = (post_day - result_day).days
        if not (-1 <= day_diff <= 6):
            continue
        writeup = post.get('writeup') or {}
        if not writeup.get('is_match_report'):
            continue
        score = 1
        raw_low = (post.get('raw_text') or '').lower()
        if opp_tokens and any(tok in raw_low for tok in opp_tokens):
            score += 10
        p_hs = writeup.get('parsed_home_score')
        p_as = writeup.get('parsed_away_score')
        if r_home_score is not None and r_away_score is not None and p_hs is not None and p_as is not None:
            if (p_hs, p_as) in ((r_home_score, r_away_score), (r_away_score, r_home_score)):
                score += 6
        if day_diff in (0, 1):
            score += 2
        min_req = 6 if day_diff > 4 else 3
        if score >= min_req and score > best_score:
            best_score, best_post = score, post
    return best_post


def _sanitize_writeup(writeup):
    if not isinstance(writeup, dict):
        return None
    sponsors = []
    for sp in writeup.get('sponsors') or []:
        if not isinstance(sp, dict) or not sp.get('name'):
            continue
        sponsors.append({'name': str(sp['name']), 'url': safe_url(sp.get('url'))})
    return {
        'headline': str(writeup.get('headline') or ''),
        'scoreline': str(writeup.get('scoreline') or ''),
        'paragraphs': [str(p) for p in (writeup.get('paragraphs') or []) if p],
        'mom': str(writeup.get('mom') or ''),
        'clubhouse_note': str(writeup.get('clubhouse_note') or ''),
        'sponsors': sponsors,
    }


def _post_images_for_email(post):
    items = []
    for img in post.get('images') or []:
        if not isinstance(img, dict):
            continue
        url = email_image_url(img.get('url'))
        if url:
            items.append({'url': url, 'alt': str(img.get('alt') or '')[:255]})
    return items


def _normalize_custom_html(raw_html):
    """Rewrite relative/WebP image URLs in custom HTML and detect whether content is non-empty."""
    if not raw_html or not isinstance(raw_html, str):
        return '', False
    soup = BeautifulSoup(raw_html, 'html.parser')
    for image in soup.find_all('img'):
        src = email_image_url(image.get('src'))
        if src:
            image['src'] = src
        else:
            image.decompose()
    has_images = bool(soup.find('img'))
    has_text = bool(soup.get_text(' ', strip=True))
    if not has_images and not has_text:
        return '', False
    return str(soup), True


def build_football_section(football_snapshot, item, edition_date):
    """Build structured results, Facebook match writeups/photos, and upcoming fixtures."""
    is_sunday = item['type'] == 'football_sunday_league'
    team_key = 'wickersley_cc_fc' if is_sunday else 'wov_45s'
    team_data = (football_snapshot.get('teams') or {}).get(team_key) or {}
    fb_posts = football_snapshot.get('facebook_posts') or []
    league_name = team_data.get('league_name') or (
        'Blades Super Draw Sunday Sports League' if is_sunday else 'The Wragg Football League'
    )

    selected_results = []
    for match in team_data.get('results') or []:
        try:
            day = date.fromisoformat(str(match.get('date_iso', ''))[:10])
        except ValueError:
            continue
        if edition_date - timedelta(days=item['days']) <= day <= edition_date:
            selected_results.append((day, match))
    selected_results.sort(key=lambda pair: pair[0], reverse=True)

    used_post_ids = set()
    items = []
    for day, match in selected_results[:item['limit']]:
        entry = {
            'league': league_name,
            'competition': match.get('competition') or 'Match',
            'date': day.strftime('%a %d %b'),
            'time': match.get('time') or '',
            'home': match.get('home_team') or '',
            'away': match.get('away_team') or '',
            'home_score': match.get('home_score'),
            'away_score': match.get('away_score'),
            'score_text': match.get('score_text') or '',
            'notes': match.get('notes') or '',
            'is_home': match.get('is_home') is True,
            'is_win': match.get('is_win') is True,
            'is_draw': match.get('is_draw') is True,
            'is_loss': match.get('is_loss') is True,
            'outcome': match.get('outcome') or 'unknown',
            'url': safe_url(match.get('match_url')),
            'facebook_url': '',
            'images': [],
            'writeup': None,
        }
        if is_sunday and (item.get('include_writeup') or item.get('images')):
            fb_post = _match_facebook_post_to_result(match, fb_posts, used_post_ids)
            if fb_post:
                if fb_post.get('post_id'):
                    used_post_ids.add(fb_post['post_id'])
                entry['facebook_url'] = safe_url(fb_post.get('permalink'))
                if item.get('include_writeup'):
                    entry['writeup'] = _sanitize_writeup(fb_post.get('writeup'))
                if item.get('images'):
                    entry['images'] = _post_images_for_email(fb_post)
        items.append(entry)

    # Fallback: if Facebook already has a match report in this window before FA Full-Time updates
    if is_sunday and (item.get('include_writeup') or item.get('images')) and len(items) < item['limit']:
        for post in fb_posts:
            if len(items) >= item['limit']:
                break
            pid = post.get('post_id')
            if pid and pid in used_post_ids:
                continue
            writeup = post.get('writeup') or {}
            if not writeup.get('is_match_report'):
                continue
            try:
                post_day = date.fromisoformat(str(post.get('date_iso', ''))[:10])
            except ValueError:
                continue
            if not (edition_date - timedelta(days=item['days']) <= post_day <= edition_date):
                continue
            p_home = writeup.get('parsed_home') or 'Wickersley CC'
            p_away = writeup.get('parsed_away') or ''
            p_hs = writeup.get('parsed_home_score')
            p_as = writeup.get('parsed_away_score')
            is_win = is_draw = is_loss = False
            outcome = 'unknown'
            if p_hs is not None and p_as is not None:
                our_home = 'wickersley' in p_home.lower()
                our_away = 'wickersley' in p_away.lower()
                if our_home ^ our_away:
                    og, ag = (p_hs, p_as) if our_home else (p_as, p_hs)
                    if og > ag:
                        is_win, outcome = True, 'won'
                    elif og == ag:
                        is_draw, outcome = True, 'draw'
                    else:
                        is_loss, outcome = True, 'lost'
            items.append({
                'league': league_name,
                'competition': writeup.get('headline') or 'Match Report',
                'date': post_day.strftime('%a %d %b'),
                'time': '',
                'home': p_home,
                'away': p_away,
                'home_score': p_hs,
                'away_score': p_as,
                'score_text': f'{p_hs} - {p_as}' if p_hs is not None and p_as is not None else '',
                'notes': '',
                'is_home': 'wickersley' in p_home.lower(),
                'is_win': is_win,
                'is_draw': is_draw,
                'is_loss': is_loss,
                'outcome': outcome,
                'url': safe_url(team_data.get('url')),
                'facebook_url': safe_url(post.get('permalink')),
                'images': _post_images_for_email(post) if item.get('images') else [],
                'writeup': _sanitize_writeup(writeup) if item.get('include_writeup') else None,
            })
            if pid:
                used_post_ids.add(pid)

    fixtures = []
    if item.get('show_fixtures', True):
        selected_fixtures = []
        for fx in team_data.get('fixtures') or []:
            try:
                day = date.fromisoformat(str(fx.get('date_iso', ''))[:10])
            except ValueError:
                continue
            if edition_date <= day < edition_date + timedelta(days=item['days']):
                selected_fixtures.append((day, fx))
        selected_fixtures.sort(key=lambda pair: pair[0])
        for day, fx in selected_fixtures[:2]:
            fixtures.append({
                'competition': fx.get('competition') or 'League',
                'date': day.strftime('%a %d %b'),
                'time': fx.get('time') or '',
                'home': fx.get('home_team') or '',
                'away': fx.get('away_team') or '',
                'venue': fx.get('venue') or '',
                'url': safe_url(fx.get('match_url')) or safe_url(team_data.get('url')),
            })

    custom_html_norm, has_custom = _normalize_custom_html(item.get('custom_html', ''))
    custom_html_out = ''
    if has_custom:
        if item.get('custom_only_when_empty'):
            has_scraped = any(m.get('writeup') for m in items) if is_sunday else bool(items)
            if not has_scraped:
                custom_html_out = custom_html_norm
        else:
            custom_html_out = custom_html_norm

    return items, fixtures, custom_html_out


def build_sections(db, document, edition_date):
    """Select current, published events and bounded fixture/result date windows."""
    scraped = db.get(ScrapedData, 1)
    snapshot = scraped.to_dict() if scraped else {'fixtures': [], 'results': [], 'last_updated': None}
    fb_row = db.get(FootballScrapedData, 1)
    football_snapshot = fb_row.to_dict() if fb_row else {'teams': {}, 'facebook_posts': [], 'last_updated': None, 'last_scrape_success': True}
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
        elif kind in ('football_wov_45s', 'football_sunday_league'):
            fb_items, fb_fixtures, fb_custom_html = build_football_section(football_snapshot, item, edition_date)
            item['items'] = fb_items
            item['fixtures'] = fb_fixtures
            item['custom_html'] = fb_custom_html
        elif kind == 'image':
            item['image_url'] = email_image_url(item['image_url'])
        elif kind == 'rich_text':
            soup = BeautifulSoup(item['html'], 'html.parser')
            for image in soup.find_all('img'):
                image['src'] = email_image_url(image.get('src'))
            item['html'] = str(soup)
        if kind in ('football_wov_45s', 'football_sunday_league'):
            total_count = len(item['items']) + len(item['fixtures']) + (1 if item.get('custom_html') else 0)
            counts[section['id']] = total_count
            if total_count == 0:
                continue
        elif 'items' in item:
            counts[section['id']] = len(item['items'])
            if not item['items']:
                continue  # Quiet out-of-season sections disappear from the email.
        if kind == 'image' and not item['image_url']:
            continue
        sections.append(item)
    return sections, counts, snapshot.get('last_updated'), football_snapshot.get('last_updated'), football_snapshot.get('last_scrape_success')


def render_newsletter(db, document, edition_date, *, free_plan=True):
    document = validate_document(document)
    sections, counts, updated, fb_updated, fb_ok = build_sections(db, document, edition_date)
    subject = document['subject'].replace('{date}', edition_date.strftime('%d %B %Y'))
    html = render_email_template(
        'emails/newsletter.html', document=document, sections=sections,
        edition_date=edition_date.strftime('%A %d %B %Y'),
        unsubscribe_url=UNSUBSCRIBE_PLACEHOLDER, free_plan=free_plan,
        logo_url=email_image_url('/assets/logo.webp'),
        closing_url=safe_url(document['closing_url']),
    )
    soup = BeautifulSoup(html, 'html.parser')
    for element in soup(['style', 'head']):
        element.decompose()
    for anchor in soup.find_all('a', href=True):
        anchor.append(f' ({anchor["href"]})')
    plain_text = '\n'.join(line.strip() for line in soup.get_text('\n').splitlines() if line.strip())
    return {'html': html, 'plain_text': plain_text, 'subject': subject,
            'counts': counts, 'cricket_updated_at': updated,
            'football_updated_at': fb_updated, 'football_scrape_success': fb_ok,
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
         'created_at': iso_utc(campaign.created_at), 'completed_at': iso_utc(campaign.completed_at),
         'next_attempt_at': iso_utc(campaign.next_attempt_at)}


def queue_campaign(db, settings, document, edition_date, *, scheduled_at=None, send_now=False):
    if not send_now:
        if settings.batch_mode and edition_date.weekday() != settings.send_weekday:
            raise ValueError('Choose an edition date matching the weekly start day so each group keeps its assigned weekday.')
        key = f'edition:{edition_date.isoformat()}'
        existing = db.query(NewsletterCampaign).filter_by(run_key=key).first()
        if existing:
            if existing.status != 'cancelled':
                return existing
            existing.run_key = f'{existing.run_key}:cancelled:{existing.id}'[:100]
            db.flush()
    active = db.query(NewsletterCampaign).filter(NewsletterCampaign.status.in_(['queued', 'sending', 'waiting'])).first()
    if active:
        raise ValueError('An edition is already queued or sending. Wait for it to finish.')
    capacity = audience_capacity(db, settings)
    if send_now:
        if not EmailConfig.is_configured():
            raise ValueError('Brevo SMTP is not configured on the server.')
        if capacity['active'] == 0:
            raise ValueError('Import your audience or add newsletter subscribers before sending.')
        if capacity['available_today'] is not None and capacity['available_today'] < 1:
            raise ValueError('Daily sending allowance has been reached. Switch to the Paid plan in Schedule & audience if you have upgraded Brevo.')
    elif not capacity['can_send']:
        raise ValueError(' '.join(capacity['problems']))
    rendered = render_newsletter(db, document, edition_date, free_plan=settings.daily_limit != 0)
    if send_now:
        now = utc_now()
        key = f'immediate:{now.strftime("%Y%m%d%H%M%S")}-{secrets.token_hex(4)}'
        scheduled_at = now
        expires_at = now + timedelta(days=6, hours=23)
        use_batch_mode = False
    else:
        edition_start = datetime.combine(edition_date, time.fromisoformat(settings.send_time), tzinfo=SITE_TIMEZONE).astimezone(timezone.utc).replace(tzinfo=None)
        scheduled_at = scheduled_at or (edition_start if (settings.batch_mode or edition_start > utc_now()) else utc_now())
        if settings.batch_mode:
            assign_batch_groups(db, settings)
        expires_at = (next_send_time(settings.send_weekday, settings.send_time, after=edition_start)
                      if settings.batch_mode else scheduled_at + timedelta(days=6, hours=23))
        use_batch_mode = settings.batch_mode
    campaign = NewsletterCampaign(run_key=key, subject=rendered['subject'], html=rendered['html'],
                                  plain_text=rendered['plain_text'], scheduled_at=scheduled_at,
                                  tracking_enabled=settings.tracking_enabled, expires_at=expires_at)
    db.add(campaign)
    db.flush()
    subscribers = db.query(NewsletterSubscriber).filter_by(status='active').order_by(NewsletterSubscriber.id).all()
    campaign.recipient_count = len(subscribers)
    for subscriber in subscribers:
        group = subscriber.batch_index if use_batch_mode else 0
        if use_batch_mode:
            start = datetime.combine(edition_date + timedelta(days=group),
                                     time.fromisoformat(settings.send_time), tzinfo=SITE_TIMEZONE)
            end = datetime.combine(edition_date + timedelta(days=group + 1), time.min, tzinfo=SITE_TIMEZONE)
            not_before = start.astimezone(timezone.utc).replace(tzinfo=None)
            send_by = end.astimezone(timezone.utc).replace(tzinfo=None)
        else:
            not_before, send_by = scheduled_at, None
        db.add(NewsletterDelivery(campaign_id=campaign.id, subscriber_id=subscriber.id,
                                  email=subscriber.email, batch_index=group,
                                  not_before=not_before, send_by=send_by))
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


def next_batch_time(settings, *, now=None):
    local = (now or utc_now()).replace(tzinfo=timezone.utc).astimezone(SITE_TIMEZONE)
    hour, minute = map(int, settings.send_time.split(':'))
    target = datetime.combine(local.date() + timedelta(days=1), time(hour, minute), tzinfo=SITE_TIMEZONE)
    return target.astimezone(timezone.utc).replace(tzinfo=None)


def wait_for_daily_allowance(db, campaign, settings):
    campaign.status = 'waiting'
    campaign.next_attempt_at = next_batch_time(settings)
    campaign.error = 'Daily allowance reached. The next weekday group continues automatically; contacts keep their assigned weekday.'
    db.commit()


def _smtp_error_text(exc):
    values = [getattr(exc, 'smtp_error', '')]
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        values.extend(value[1] for value in exc.recipients.values())
    return ' '.join(value.decode('utf-8', errors='replace') if isinstance(value, bytes) else str(value)
                    for value in values).lower()


def process_campaign(db, campaign, settings):
    """SMTP acceptance is recorded once. Ambiguous failures pause for human review."""
    now = utc_now()
    if campaign.scheduled_at > now:
        return
    for delivery in db.query(NewsletterDelivery).filter(
            NewsletterDelivery.campaign_id == campaign.id,
            NewsletterDelivery.status.in_(['pending', 'retry']),
            NewsletterDelivery.send_by.is_not(None), NewsletterDelivery.send_by <= now).all():
        delivery.status, delivery.error = 'skipped', 'The assigned weekday ended before this copy could be submitted.'
        campaign.skipped_count += 1
    if campaign.expires_at and now >= campaign.expires_at:
        campaign.status, campaign.completed_at = 'expired', now
        for delivery in db.query(NewsletterDelivery).filter(
                NewsletterDelivery.campaign_id == campaign.id,
                NewsletterDelivery.status.in_(['pending', 'retry'])).all():
            delivery.status, delivery.error = 'skipped', 'This edition expired before submission.'
            campaign.skipped_count += 1
        campaign.error = 'Unsent copies expired before the following weekly edition.'
        db.commit()
        return
    if campaign.next_attempt_at and campaign.next_attempt_at > now:
        return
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
    campaign.next_attempt_at = None
    campaign.error = None
    db.commit()
    pending_ids = [row[0] for row in db.query(NewsletterDelivery.id).filter(
        NewsletterDelivery.campaign_id == campaign.id,
        NewsletterDelivery.status.in_(['pending', 'retry']),
        (NewsletterDelivery.not_before.is_(None) | (NewsletterDelivery.not_before <= now))
    ).order_by(NewsletterDelivery.id).all()]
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
            wait_for_daily_allowance(db, campaign, settings)
            return
        link = unsubscribe_url(subscriber)
        if not delivery.tracking_token:
            delivery.tracking_token = secrets.token_urlsafe(24)
        from newsletter_analytics import personalize_email
        html, plain = personalize_email(campaign, delivery, link)
        delivery.status = 'sending'
        delivery.attempted_at = utc_now()
        delivery.attempt_count += 1
        db.commit()  # Durable claim before performing the external operation.
        try:
            EmailConfig.send_email(
                delivery.email, campaign.subject,
                plain, body_html=html,
                headers={'List-Unsubscribe': f'<{link}>',
                         'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
                         'List-ID': f'WOVCC newsletter <newsletter.{urlsplit(SITE_BASE_URL).hostname}>',
                         'X-Mailin-custom': f'wovcc_delivery={delivery.tracking_token}',
                         'Message-ID': f'<newsletter-{campaign.id}-{delivery.id}@{urlsplit(SITE_BASE_URL).hostname}>'},
                category='newsletter', raise_on_error=True,
            )
        except Exception as exc:
            definite = isinstance(exc, (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused))
            detail = _smtp_error_text(exc)
            if definite and re.search(r'quota|credit|rate.?limit|daily.?limit|too many', detail):
                delivery.status = 'pending'
                delivery.error = 'Brevo has reached its current sending allowance.'
                wait_for_daily_allowance(db, campaign, settings)
                return
            codes = [value[0] for value in exc.recipients.values()] if isinstance(exc, smtplib.SMTPRecipientsRefused) else [getattr(exc, 'smtp_code', 0)]
            bad_address = definite and re.search(r'5\.1\.[123]|no such user|user unknown|unknown recipient|mailbox.*(?:not found|does not exist)|invalid recipient', detail)
            temporary = definite and ((codes and all(400 <= code < 500 for code in codes)) or 'mailbox full' in detail)
            if bad_address:
                delivery.status, delivery.provider_status = 'failed', 'hard_bounce'
                delivery.bounced_at = utc_now()
                delivery.error = 'The recipient address was rejected as invalid.'
                suppress_subscriber(db, subscriber, 'bounced', delivery.error)
                campaign.failed_count += 1
                db.commit()
                continue
            if temporary:
                delivery.status = 'retry' if delivery.attempt_count < 3 else 'failed'
                delivery.not_before = utc_now() + timedelta(minutes=15)
                delivery.provider_status = 'soft_bounce'
                delivery.error = 'The receiving server temporarily refused the message.'
                if delivery.attempt_count >= 3:
                    suppress_subscriber(db, subscriber, 'held', 'Temporary SMTP delivery failures on three daily attempts; review this address.')
                    campaign.failed_count += 1
                db.commit()
                continue
            delivery.status = 'failed' if definite else 'uncertain'
            delivery.error = ('Brevo rejected this submission.' if definite else
                              'SMTP outcome is uncertain; inspect Brevo logs before resending.')
            campaign.failed_count += 1
            campaign.status = 'paused'
            campaign.error = delivery.error
            logger.exception('Newsletter campaign %s paused during SMTP delivery', campaign.id)
            db.commit()
            return
        db.refresh(delivery)  # A provider callback can arrive before SMTP returns.
        delivery.status = 'sent'
        if delivery.provider_status == 'pending':
            delivery.provider_status = 'accepted'
        delivery.sent_at = utc_now()
        campaign.sent_count += 1
        db.commit()
    if db.query(NewsletterDelivery).filter(
            NewsletterDelivery.campaign_id == campaign.id,
            NewsletterDelivery.status.in_(['pending', 'retry'])).count():
        pending = db.query(NewsletterDelivery).filter(
            NewsletterDelivery.campaign_id == campaign.id,
            NewsletterDelivery.status.in_(['pending', 'retry'])).all()
        campaign.status = 'waiting'
        campaign.next_attempt_at = min(row.not_before or next_batch_time(settings) for row in pending)
        campaign.error = 'Waiting for the next assigned weekday group or a scheduled retry.'
        db.commit()
        return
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
            # Finish/expire existing work before considering a new weekly edition.
            existing = db.query(NewsletterCampaign).filter(
                NewsletterCampaign.status.in_(['queued', 'sending', 'waiting'])).order_by(NewsletterCampaign.id).all()
            for campaign in existing:
                process_campaign(db, campaign, settings)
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
                NewsletterCampaign.status.in_(['queued', 'sending', 'waiting']),
                NewsletterCampaign.scheduled_at <= now,
            ).order_by(NewsletterCampaign.id).all()
            for campaign in campaigns:
                process_campaign(db, campaign, settings)
