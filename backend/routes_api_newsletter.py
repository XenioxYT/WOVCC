"""Admin newsletter workspace and public, signed unsubscribe links."""

from __future__ import annotations

import io
import base64
import csv
import hmac
import json
import re
from datetime import date, timezone
from functools import wraps
from pathlib import Path
from uuid import UUID, uuid4
from urllib.parse import urlsplit

from flask import Blueprint, Response, current_app, jsonify, render_template, request, redirect
from bs4 import BeautifulSoup
from itsdangerous import BadSignature
from PIL import Image, ImageOps, UnidentifiedImageError

from auth import require_admin
from database import (SessionLocal, FootballScrapedData, NewsletterCampaign, NewsletterDelivery,
                      NewsletterSubscriber, NewsletterSettings, NewsletterContactSource,
                      NewsletterReadSession)
from email_config import EmailConfig, SITE_BASE_URL
from newsletter_audience import set_subscription, assign_batch_groups
from sqlalchemy import func
from newsletter_analytics import (stats_response, provider_setup, record_open, record_click,
                                  token_serializer, webhook_secret, apply_provider_event, campaign_metrics)
from newsletter_cleanup import clean_audience
from newsletter_content import UNSUBSCRIBE_PLACEHOLDER, bounded_integer, validate_document
from newsletter_service import (audience_capacity, campaign_dict, get_settings,
                                issue_day, next_send_time, queue_campaign,
                                read_unsubscribe_token, render_newsletter,
                                settings_dict, utc_now)
from time_utils import SITE_TIMEZONE

newsletter_bp = Blueprint('newsletter', __name__)


def admin_write(view):
    """Require the admin workspace header and reject cross-site browser writes."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if request.headers.get('X-Newsletter-Admin') != '1' or request.headers.get('Sec-Fetch-Site') == 'cross-site':
            return jsonify(success=False, error='Please use the newsletter admin screen.'), 403
        return view(*args, **kwargs)
    return wrapped


@newsletter_bp.errorhandler(ValueError)
def invalid_input(exc):
    return jsonify(success=False, error=str(exc)), 400


def requested_edition(payload, settings):
    raw = payload.get('edition_date')
    if raw is None:
        return issue_day(settings)
    if not isinstance(raw, str):
        raise ValueError('Choose a valid edition date.')
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError('Choose a valid edition date.') from exc


def workspace_response(db, settings):
    history = db.query(NewsletterCampaign).order_by(NewsletterCampaign.id.desc()).limit(12).all()
    return {'success': True, 'settings': settings_dict(settings),
            'capacity': audience_capacity(db, settings), 'edition_date': issue_day(settings).isoformat(),
            'history': [campaign_dict(campaign) | {'stats': campaign_metrics(db, campaign)} for campaign in history],
            'provider': provider_setup(settings),
            'imported_contacts': db.query(NewsletterContactSource).count(),
            'groups': [{'group': group, 'weekday': (settings.send_weekday + group) % 7, 'contacts': count}
                       for group, count in db.query(NewsletterSubscriber.batch_index, func.count(NewsletterSubscriber.id))
                       .filter(NewsletterSubscriber.status == 'active', NewsletterSubscriber.batch_index.is_not(None))
                       .group_by(NewsletterSubscriber.batch_index).order_by(NewsletterSubscriber.batch_index).all()]}


@newsletter_bp.route('/api/admin/newsletter', methods=['GET'])
@require_admin
def get_workspace(user):
    with SessionLocal() as db:
        settings = get_settings(db)
        db.commit()
        return jsonify(workspace_response(db, settings))


@newsletter_bp.route('/api/admin/newsletter', methods=['PUT'])
@require_admin
@admin_write
def save_workspace(user):
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        raise ValueError('Use a valid newsletter settings object.')
    document = validate_document(payload.get('document'))
    weekday = bounded_integer(payload.get('send_weekday'), 0, 6, 'Send day')
    clock = payload.get('send_time', '')
    if not isinstance(clock, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', clock):
        raise ValueError('Choose a valid send time.')
    enabled = payload.get('enabled')
    if type(enabled) is not bool:
        raise ValueError('Choose whether to enable weekly sending.')
    daily_limit = payload.get('daily_limit')
    if type(daily_limit) is not int or daily_limit not in (0, 300):
        raise ValueError('Choose the Brevo plan you currently have.')
    reserve = bounded_integer(payload.get('daily_reserve', 25), 0, 100, 'Daily email reserve')
    batch_mode = payload.get('batch_mode', True)
    tracking_enabled = payload.get('tracking_enabled', True)
    if type(batch_mode) is not bool or type(tracking_enabled) is not bool:
        raise ValueError('Batching and engagement tracking must be true or false.')
    with SessionLocal() as db:
        settings = db.query(NewsletterSettings).filter_by(id=1).with_for_update().one()
        if payload.get('revision') != settings.revision:
            return jsonify(success=False, error='Another admin saved changes. Reload the workspace before saving.'), 409
        schedule_changed = (weekday, clock) != (settings.send_weekday, settings.send_time)
        newly_enabled = enabled and not settings.enabled
        settings.document = json.dumps(document)
        settings.send_weekday, settings.send_time = weekday, clock
        settings.daily_limit, settings.daily_reserve = daily_limit, reserve
        settings.batch_mode, settings.tracking_enabled = batch_mode, tracking_enabled
        if batch_mode:
            assign_batch_groups(db, settings)
        if enabled:
            capacity = audience_capacity(db, settings)
            if not capacity['can_send']:
                raise ValueError(' '.join(capacity['problems']))
        settings.enabled = enabled
        if schedule_changed or newly_enabled or settings.next_send_at is None:
            settings.next_send_at = next_send_time(weekday, clock)
        settings.revision += 1
        db.commit()
        return jsonify(workspace_response(db, settings))


@newsletter_bp.route('/api/admin/newsletter/preview', methods=['POST'])
@require_admin
@admin_write
def preview_newsletter(user):
    payload = request.get_json(silent=True) or {}
    with SessionLocal() as db:
        settings = get_settings(db)
        document = payload.get('document') or json.loads(settings.document)
        rendered = render_newsletter(db, document, requested_edition(payload, settings),
                                     free_plan=payload.get('daily_limit', settings.daily_limit) != 0)
        rendered['html'] = rendered['html'].replace(
            UNSUBSCRIBE_PLACEHOLDER, f'{SITE_BASE_URL}/newsletter/unsubscribe/preview')
        return jsonify(success=True, **rendered)


@newsletter_bp.route('/api/admin/newsletter/test', methods=['POST'])
@require_admin
@admin_write
def test_newsletter(user):
    """Test mail can only go to the authenticated administrator's own address."""
    payload = request.get_json(silent=True) or {}
    with SessionLocal() as db:
        settings = get_settings(db)
        capacity = audience_capacity(db, settings)
        if capacity['available_today'] is not None and capacity['available_today'] < 1:
            raise ValueError('The website’s daily newsletter allowance has been used.')
        rendered = render_newsletter(db, payload.get('document') or json.loads(settings.document),
                                     requested_edition(payload, settings), free_plan=settings.daily_limit != 0)
    link = f'{SITE_BASE_URL}/newsletter/unsubscribe/preview'
    sent = EmailConfig.send_email(
        user.email, '[TEST] ' + rendered['subject'],
        rendered['plain_text'].replace(UNSUBSCRIBE_PLACEHOLDER, link),
        body_html=rendered['html'].replace(UNSUBSCRIBE_PLACEHOLDER, link), category='newsletter_test',
    )
    if not sent:
        return jsonify(success=False, error='Brevo did not accept the test email. Check the server email logs.'), 502
    return jsonify(success=True, message='Test email sent to your admin account.')


@newsletter_bp.route('/api/admin/newsletter/send', methods=['POST'])
@require_admin
@admin_write
def send_edition(user):
    payload = request.get_json(silent=True) or {}
    send_now = payload.get('send_now', False)
    if type(send_now) is not bool:
        raise ValueError('send_now must be true or false.')
    with SessionLocal() as db:
        settings = db.query(NewsletterSettings).filter_by(id=1).with_for_update().one()
        if payload.get('edition_date') is None and send_now:
            edition_date = utc_now().replace(tzinfo=timezone.utc).astimezone(SITE_TIMEZONE).date()
        else:
            edition_date = requested_edition(payload, settings)
        campaign = queue_campaign(db, settings,
                                  validate_document(payload.get('document')),
                                  edition_date, send_now=send_now)
        db.commit()
        return jsonify(success=True, campaign=campaign_dict(campaign)), 202


@newsletter_bp.route('/api/admin/newsletter/campaigns/<int:campaign_id>/<action>', methods=['POST'])
@require_admin
@admin_write
def change_campaign(user, campaign_id, action):
    if action not in ('cancel', 'resume'):
        raise ValueError('Unknown campaign action.')
    with SessionLocal() as db:
        campaign = db.query(NewsletterCampaign).filter_by(id=campaign_id).with_for_update().first()
        if not campaign:
            return jsonify(success=False, error='Edition not found.'), 404
        if campaign.status not in ('queued', 'sending', 'waiting', 'paused'):
            raise ValueError('This edition has already finished.')
        if action == 'cancel':
            campaign.status = 'cancelled'
            campaign.completed_at = utc_now()
            if ':cancelled:' not in campaign.run_key:
                campaign.run_key = f'{campaign.run_key}:cancelled:{campaign.id}'[:100]
            remaining_rows = db.query(NewsletterDelivery).filter(
                NewsletterDelivery.campaign_id == campaign.id,
                NewsletterDelivery.status.in_(['pending', 'retry']),
            ).all()
            for row in remaining_rows:
                row.status = 'skipped'
                row.error = 'Cancelled before sending.'
                campaign.skipped_count += 1
        else:
            if campaign.status != 'paused':
                raise ValueError('Only paused editions can be resumed.')
            uncertain = db.query(NewsletterDelivery).filter_by(campaign_id=campaign.id, status='uncertain').count()
            if uncertain:
                raise ValueError('Some delivery outcomes are uncertain. Check Brevo’s delivery logs; automatic retry is disabled to prevent duplicate emails.')
            settings = get_settings(db)
            remaining = db.query(NewsletterDelivery).filter(
                NewsletterDelivery.campaign_id == campaign.id,
                NewsletterDelivery.status.in_(['pending', 'failed']),
            ).count()
            capacity = audience_capacity(db, settings)
            if not settings.batch_mode and capacity['available_today'] is not None and remaining > capacity['available_today']:
                raise ValueError('There is not enough daily allowance to finish this edition today.')
            db.query(NewsletterDelivery).filter_by(campaign_id=campaign.id, status='failed').update({'status': 'pending'})
            campaign.status, campaign.error, campaign.failed_count = 'queued', None, 0
            campaign.next_attempt_at = None
        db.commit()
        return jsonify(success=True, campaign=campaign_dict(campaign))


@newsletter_bp.route('/api/admin/newsletter/stats')
@require_admin
def newsletter_stats(user):
    with SessionLocal() as db:
        return jsonify(success=True, **stats_response(db, request.args.get('edition')))


@newsletter_bp.route('/api/admin/newsletter/provider')
@require_admin
def get_provider_setup(user):
    with SessionLocal() as db:
        return jsonify(success=True, **provider_setup(get_settings(db), reveal_secret=True))


def contact_list_query(db):
    """Keep opt-outs and undeliverable addresses out of browsing and exports."""
    return db.query(NewsletterSubscriber).filter(
        NewsletterSubscriber.status.notin_(('unsubscribed', 'bounced', 'invalid')))


@newsletter_bp.route('/api/admin/newsletter/audience')
@require_admin
def list_audience(user):
    with SessionLocal() as db:
        query = contact_list_query(db)
        status = request.args.get('status', '')
        if status:
            query = query.filter_by(status=status)
        search = request.args.get('q', '').strip()[:150]
        if search:
            # Escape wildcard characters; user input remains a bound parameter.
            pattern = '%' + search.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
            query = query.filter(NewsletterSubscriber.email.ilike(pattern, escape='\\') |
                                 NewsletterSubscriber.name.ilike(pattern, escape='\\'))
        try:
            page = max(1, int(request.args.get('page', 1)))
        except ValueError as exc:
            raise ValueError('Choose a valid audience page.') from exc
        total = query.count()
        rows = query.order_by(NewsletterSubscriber.email).offset((page - 1) * 30).limit(30).all()
        settings = get_settings(db)
        return jsonify(success=True, total=total, page=page, contacts=[{
            'id': row.id, 'email': row.email, 'name': row.name, 'status': row.status,
            'reason': row.suppression_reason, 'source': row.source,
            'send_weekday': (settings.send_weekday + row.batch_index) % 7 if row.batch_index is not None else None,
        } for row in rows])


@newsletter_bp.route('/api/admin/newsletter/audience/clean', methods=['POST'])
@require_admin
@admin_write
def clean_contacts(user):
    with SessionLocal() as db:
        result = clean_audience(db)
        db.commit()
        return jsonify(success=True, cleanup=result, capacity=audience_capacity(db, get_settings(db)))


@newsletter_bp.route('/api/admin/newsletter/audience/export')
@require_admin
def export_contacts(user):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Email', 'Name', 'Status', 'Reason', 'Weekly day', 'Source'])
    def safe_cell(value):
        value = str(value or '')
        return "'" + value if value.startswith(('=', '+', '-', '@', '\t', '\r')) else value
    with SessionLocal() as db:
        settings = get_settings(db)
        days = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
        for row in contact_list_query(db).order_by(NewsletterSubscriber.email):
            day = days[(settings.send_weekday + row.batch_index) % 7] if row.batch_index is not None else ''
            writer.writerow([safe_cell(value) for value in (row.email, row.name, row.status, row.suppression_reason, day, row.source)])
    return Response(output.getvalue(), mimetype='text/csv', headers={
        'Content-Disposition': 'attachment; filename="wovcc-newsletter-contacts.csv"'})


_PIXEL = base64.b64decode('R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7')


def tracked_delivery(db, token):
    if not re.fullmatch(r'[\w-]{20,64}', token):
        return None
    delivery = db.query(NewsletterDelivery).filter_by(tracking_token=token).first()
    if not delivery or delivery.sent_at is None:
        return None
    campaign = db.get(NewsletterCampaign, delivery.campaign_id)
    return delivery if campaign and campaign.tracking_enabled else None


@newsletter_bp.route('/newsletter/open/<token>.gif')
def open_pixel(token):
    with SessionLocal() as db:
        delivery = tracked_delivery(db, token)
        if delivery:
            record_open(db, delivery)
            db.commit()
    return Response(_PIXEL, mimetype='image/gif', headers={'Cache-Control': 'no-store, private, max-age=0'})


@newsletter_bp.route('/newsletter/click/<token>')
def clicked_link(token):
    try:
        payload = token_serializer().loads(token)
        target = payload.get('url', '')
        if urlsplit(target).scheme not in ('http', 'https'):
            raise ValueError('Invalid newsletter link.')
    except (BadSignature, AttributeError) as exc:
        raise ValueError('Invalid newsletter link.') from exc
    with SessionLocal() as db:
        delivery = tracked_delivery(db, str(payload.get('delivery', '')))
        if not delivery:
            return 'This newsletter link is unavailable.', 404
        record_click(db, delivery)
        db.commit()
    return redirect(target, code=302)


@newsletter_bp.route('/newsletter/read/<token>')
def read_online(token):
    from newsletter_service import unsubscribe_url
    with SessionLocal() as db:
        delivery = tracked_delivery(db, token)
        if not delivery:
            return 'This newsletter edition is unavailable.', 404
        campaign = db.get(NewsletterCampaign, delivery.campaign_id)
        soup = BeautifulSoup(campaign.html.replace(UNSUBSCRIBE_PLACEHOLDER, unsubscribe_url(
            db.get(NewsletterSubscriber, delivery.subscriber_id))), 'html.parser')
        body = soup.body
        body['data-reading-url'] = f'/api/newsletter/reading/{token}'
        notice = soup.new_tag('p', style='font:12px Arial,sans-serif;text-align:center;padding:12px;color:#456b60')
        notice.string = 'Online edition · Active reading time on this page is included in club newsletter statistics.'
        body.insert(0, notice)
        script = soup.new_tag('script', src='/scripts/newsletter-reader.js?v=1')
        body.append(script)
        return Response(str(soup), mimetype='text/html', headers={'Referrer-Policy': 'no-referrer'})


@newsletter_bp.route('/api/newsletter/reading/<token>', methods=['POST'])
def reading_heartbeat(token):
    if request.headers.get('Sec-Fetch-Site') == 'cross-site':
        return '', 403
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return '', 400
    try:
        session_key = str(UUID(str(payload.get('session_key', ''))))
        seconds = bounded_integer(payload.get('active_seconds'), 0, 1800, 'Reading duration')
    except (TypeError, ValueError):
        return '', 400
    with SessionLocal() as db:
        delivery = tracked_delivery(db, token)
        if not delivery:
            return '', 404
        session = db.query(NewsletterReadSession).filter_by(delivery_id=delivery.id, session_key=session_key).first()
        now = utc_now()
        if session is None:
            session = NewsletterReadSession(delivery_id=delivery.id, session_key=session_key,
                                             active_seconds=0, created_at=now, last_seen_at=now)
            db.add(session)
        else:
            elapsed = max(0, int((now - session.last_seen_at).total_seconds()))
            increment = max(0, min(seconds - session.active_seconds, elapsed + 2, 30))
            session.active_seconds = min(1800, session.active_seconds + increment,
                                         max(0, int((now - session.created_at).total_seconds()) + 2))
            session.last_seen_at = now
        db.commit()
    return '', 204


@newsletter_bp.route('/api/newsletter/brevo-events', methods=['POST'])
def brevo_events():
    supplied = request.headers.get('X-WOVCC-Webhook-Token', '')
    if not supplied and request.headers.get('Authorization', '').startswith('Bearer '):
        supplied = request.headers['Authorization'][7:]
    if not hmac.compare_digest(supplied, webhook_secret()):
        return '', 403
    if request.content_length and request.content_length > 1024 * 1024:
        return '', 413
    payload = request.get_json(silent=True)
    events = payload if isinstance(payload, list) else [payload]
    if len(events) > 200 or any(not isinstance(event, dict) for event in events):
        return '', 400
    with SessionLocal() as db:
        applied = sum(apply_provider_event(db, event) for event in events)
        db.commit()
    return jsonify(success=True, applied=applied)


@newsletter_bp.route('/api/admin/newsletter/football/refresh', methods=['POST'])
@require_admin
@admin_write
def refresh_football_data(user):
    with SessionLocal() as db:
        row = db.get(FootballScrapedData, 1)
        if row is None:
            row = FootballScrapedData(id=1)
            db.add(row)
        row.refresh_requested_at = utc_now()
        db.commit()
    return jsonify(
        success=True,
        message='Football scores and Facebook refresh requested. Check back in ~30 seconds and refresh preview.',
    )


@newsletter_bp.route('/api/admin/newsletter/images', methods=['POST'])
@require_admin
@admin_write
def upload_image(user):
    """Decode and re-encode uploads as email-friendly PNG/JPEG, stripping metadata."""
    if request.content_length and request.content_length > 6 * 1024 * 1024:
        raise ValueError('Choose an image smaller than 5 MB.')
    file = request.files.get('image')
    if file is None:
        raise ValueError('Choose an image to upload.')
    raw = file.read(5 * 1024 * 1024 + 1)
    if len(raw) > 5 * 1024 * 1024:
        raise ValueError('Choose an image smaller than 5 MB.')
    try:
        with Image.open(io.BytesIO(raw)) as original:
            if original.width * original.height > 20_000_000:
                raise ValueError('Choose an image below 20 megapixels.')
            image = ImageOps.exif_transpose(original)
            image.thumbnail((1600, 1600))
            transparent = 'A' in image.getbands() or 'transparency' in image.info
            image = image.convert('RGBA' if transparent else 'RGB')
            extension = 'png' if transparent else 'jpg'
            filename = f'{uuid4().hex}.{extension}'
            folder = Path(current_app.root_path) / 'uploads' / 'newsletter'
            folder.mkdir(parents=True, exist_ok=True)
            image.save(folder / filename, optimize=True, **({'quality': 88} if not transparent else {}))
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError('Upload a valid PNG, JPEG, WebP or GIF image.') from exc
    return jsonify(success=True, url=f'{SITE_BASE_URL}/uploads/newsletter/{filename}')


@newsletter_bp.route('/newsletter/unsubscribe/<token>', methods=['GET', 'POST'])
def unsubscribe(token):
    """GET is scanner-safe; POST also supports RFC 8058 one-click unsubscribe."""
    if token == 'preview':
        return render_template('newsletter-unsubscribe.html', preview=True, done=False, invalid=False)
    try:
        payload = read_unsubscribe_token(token)
    except BadSignature:
        return render_template('newsletter-unsubscribe.html', invalid=True, done=False), 400
    if not isinstance(payload, dict) or not isinstance(payload.get('id'), int):
        return render_template('newsletter-unsubscribe.html', invalid=True, done=False), 400
    with SessionLocal() as db:
        subscriber = db.get(NewsletterSubscriber, payload.get('id'))
        if not subscriber or subscriber.email != payload.get('email'):
            return render_template('newsletter-unsubscribe.html', invalid=True, done=False), 400
        done = subscriber.status != 'active'
        if request.method == 'POST':
            set_subscription(db, subscriber.email, False, source='unsubscribe')
            db.commit()
            done = True
        return render_template('newsletter-unsubscribe.html', done=done, invalid=False, preview=False)
