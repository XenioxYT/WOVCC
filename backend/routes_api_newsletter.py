"""Admin newsletter workspace and public, signed unsubscribe links."""

from __future__ import annotations

import io
import json
import re
from datetime import date
from functools import wraps
from pathlib import Path
from uuid import uuid4

import requests
from flask import Blueprint, current_app, jsonify, render_template, request
from itsdangerous import BadSignature
from PIL import Image, ImageOps, UnidentifiedImageError

from auth import require_admin
from database import (SessionLocal, NewsletterCampaign, NewsletterDelivery,
                      NewsletterSubscriber, NewsletterSettings)
from email_config import EmailConfig, SITE_BASE_URL
from newsletter_audience import import_mailchimp_audience, set_subscription
from newsletter_content import UNSUBSCRIBE_PLACEHOLDER, bounded_integer, validate_document
from newsletter_service import (audience_capacity, campaign_dict, get_settings,
                                issue_day, next_send_time, queue_campaign,
                                read_unsubscribe_token, render_newsletter,
                                settings_dict, utc_now)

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
            'history': [campaign_dict(campaign) for campaign in history]}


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
    with SessionLocal() as db:
        settings = db.query(NewsletterSettings).filter_by(id=1).with_for_update().one()
        if payload.get('revision') != settings.revision:
            return jsonify(success=False, error='Another admin saved changes. Reload the workspace before saving.'), 409
        schedule_changed = (weekday, clock) != (settings.send_weekday, settings.send_time)
        newly_enabled = enabled and not settings.enabled
        settings.document = json.dumps(document)
        settings.send_weekday, settings.send_time = weekday, clock
        settings.daily_limit, settings.daily_reserve = daily_limit, reserve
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
    with SessionLocal() as db:
        settings = db.query(NewsletterSettings).filter_by(id=1).with_for_update().one()
        campaign = queue_campaign(db, settings,
                                  validate_document(payload.get('document')),
                                  requested_edition(payload, settings))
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
        if campaign.status not in ('queued', 'sending', 'paused'):
            raise ValueError('This edition has already finished.')
        if action == 'cancel':
            campaign.status = 'cancelled'
            campaign.completed_at = utc_now()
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
            if capacity['available_today'] is not None and remaining > capacity['available_today']:
                raise ValueError('There is not enough daily allowance to finish this edition today.')
            db.query(NewsletterDelivery).filter_by(campaign_id=campaign.id, status='failed').update({'status': 'pending'})
            campaign.status, campaign.error, campaign.failed_count = 'queued', None, 0
        db.commit()
        return jsonify(success=True, campaign=campaign_dict(campaign))


@newsletter_bp.route('/api/admin/newsletter/import-mailchimp', methods=['POST'])
@require_admin
@admin_write
def import_audience(user):
    try:
        with SessionLocal() as db:
            settings = get_settings(db)
            result = import_mailchimp_audience(db)
            db.commit()
            return jsonify(**workspace_response(db, settings), imported=result)
    except requests.RequestException:
        current_app.logger.exception('Mailchimp audience import failed')
        return jsonify(success=False, error='Mailchimp could not be reached. The audience was not changed.'), 502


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
