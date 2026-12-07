"""Newsletter contracts: consent, safe rendering, scheduling, access and delivery."""

import io
import json
import os
import smtplib
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault('JWT_SECRET_KEY', 'newsletter-tests-only-secret')

import pytest
from flask import Flask
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import database
import newsletter_audience as audience
import newsletter_service as service
from newsletter_migration import import_snapshot
import routes_api_newsletter as routes
from auth import generate_token
import routes_api_auth as account_routes
import routes_api_admin as admin_routes
import routes_api_contact as contact_routes
from database import (Base, User, Event, ScrapedData, NewsletterSettings,
                      NewsletterSubscriber, NewsletterDelivery, NewsletterCampaign, EmailSendLog)
from email_config import EmailConfig
from newsletter_content import default_document, sanitize_editor_html, validate_document, safe_url


@pytest.fixture
def setup(monkeypatch):
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    for module in (database, audience, service, routes):
        monkeypatch.setattr(module, 'SessionLocal', factory)
    monkeypatch.setattr(service, 'engine', engine)
    monkeypatch.setattr(EmailConfig, 'is_configured', classmethod(lambda cls: True))
    sent = []
    monkeypatch.setattr(EmailConfig, 'send_email', lambda *args, **kwargs: sent.append((args, kwargs)) or True)
    with factory() as db:
        admin = User(name='Admin', email='admin@example.com', password_hash='unused', is_admin=True)
        member = User(name='Member', email='member@example.com', password_hash='unused', is_admin=False)
        db.add_all([admin, member])
        db.flush()
        admin_id, member_id = admin.id, member.id
        settings = service.get_settings(db)
        settings.batch_mode = False  # Existing single-day delivery contracts.
        settings.send_weekday = 1
        db.commit()
    app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / 'templates'))
    app.config['TESTING'] = True
    app.register_blueprint(routes.newsletter_bp)
    app.register_blueprint(account_routes.auth_api_bp)
    app.register_blueprint(admin_routes.admin_api_bp)
    app.register_blueprint(contact_routes.contact_bp)
    app.context_processor(lambda: {'snippets': {}, 'sponsors': [], 'beer_images': [],
                                  'app_config': {'is_debug': True}, 'asset_version': 'test'})
    headers = {'Authorization': 'Bearer ' + generate_token(admin_id, 'admin@example.com')['access_token'],
               'X-Newsletter-Admin': '1'}
    yield SimpleNamespace(db=factory, client=app.test_client(), headers=headers, sent=sent,
                          admin_id=admin_id, member_id=member_id)
    engine.dispose()


def add_subscriber(db, email='reader@example.com', status='active', source='website'):
    subscriber = NewsletterSubscriber(email=email, name='Reader', status=status, source=source)
    db.add(subscriber)
    db.flush()
    return subscriber


@pytest.mark.parametrize('after,expected', [
    (datetime(2026, 3, 24, 11), datetime(2026, 3, 31, 9)),
    (datetime(2026, 10, 20, 10), datetime(2026, 10, 27, 10)),
    (datetime(2026, 11, 3, 9, 59), datetime(2026, 11, 3, 10)),
    (datetime(2026, 11, 3, 10), datetime(2026, 11, 10, 10)),
])
def test_schedule_preserves_london_clock_over_dst(after, expected):
    assert service.next_send_time(1, '10:00', after=after) == expected


@pytest.mark.parametrize('url', ['javascript:alert(1)', 'data:image/png,x', '//evil.example/a', '/\\evil.example/a'])
def test_unsafe_urls_are_rejected(url):
    assert safe_url(url, image=True) == ''


def test_editor_html_keeps_image_size_and_alignment_and_removes_active_content():
    raw = '<script>alert(1)</script><p class="ql-align-right" onclick="bad()"><strong>Hello</strong><img src="/uploads/newsletter/photo.jpg" width="50%" onerror="bad()"></p><a href="javascript:bad()">bad link</a>'
    clean = sanitize_editor_html(raw)
    assert 'text-align:right' in clean
    assert 'width:50%' in clean
    assert '<strong>Hello</strong>' in clean
    assert 'javascript:' not in clean and 'onerror' not in clean and 'onclick' not in clean
    assert 'script' not in clean and 'alert(1)' not in clean


@pytest.mark.parametrize('mutate', [
    lambda doc: doc.update(subject='bad\r\nBcc: x@example.com'),
    lambda doc: doc.update(layout='unknown'),
    lambda doc: doc['sections'][1].update(limit=-1),
    lambda doc: doc['sections'][1].update(days=True),
    lambda doc: doc['sections'].append(doc['sections'][0]),
    lambda doc: doc.update(sections=[]),
    lambda doc: doc.update(header_label='x' * 41),
    lambda doc: doc.update(closing_url='javascript:alert(1)'),
])
def test_invalid_documents_are_rejected(mutate):
    document = default_document()
    mutate(document)
    with pytest.raises(ValueError):
        validate_document(document)


def test_render_filters_dates_publication_and_cancelled_events(setup):
    edition = date(2026, 11, 3)
    with setup.db() as db:
        for title, day, published, status in [
            ('In the edition', 3, True, 'scheduled'), ('Next fortnight boundary', 17, True, 'scheduled'),
            ('Yesterday', 2, True, 'scheduled'), ('Private draft', 4, False, 'scheduled'),
            ('Cancelled event', 5, True, 'cancelled'), ('Postponed event', 6, True, 'postponed'),
        ]:
            db.add(Event(title=title, short_description='Club news', long_description='Details',
                         date=datetime(2026, 11, day), is_published=published,
                         event_status=status, created_by_user_id=setup.admin_id))
        db.add(ScrapedData(id=1, fixtures_data=json.dumps([
            {'date_iso': '2026-11-08', 'home_team': 'WOVCC', 'away_team': 'Visitors'},
            {'date_iso': '2025-11-08', 'home_team': 'Stale fixture'},
        ]), results_data=json.dumps([
            {'date_iso': '2026-10-27', 'home_team': 'Recent result', 'summary': 'WOVCC won'},
            {'date_iso': '2026-11-03', 'home_team': 'Not yet a result'},
        ])))
        db.commit()
        for layout in ('spotlight', 'classic', 'compact'):
            document = default_document()
            document['layout'] = layout
            rendered = service.render_newsletter(db, document, edition)
            assert rendered['counts'] == {'events': 1, 'fixtures': 1, 'results': 1, 'football_sunday_league': 0, 'football_wov_45s': 0}
            assert 'In the edition' in rendered['html'] and 'Recent result' in rendered['html']
            for omitted in ('Private draft', 'Cancelled event', 'Postponed event', 'Yesterday', 'Stale fixture', 'Not yet a result', 'Next fortnight boundary'):
                assert omitted not in rendered['html']
            assert 'Unsubscribe' in rendered['plain_text']


def test_empty_generated_sections_are_omitted(setup):
    with setup.db() as db:
        rendered = service.render_newsletter(db, default_document(), date(2026, 11, 3))
        assert 'Hello from the clubhouse' in rendered['html']
        assert 'The latest results' not in rendered['html']


def test_optional_header_and_closing_text_can_be_customised_or_hidden(setup):
    with setup.db() as db:
        legacy = default_document()
        for key in ('header_label', 'intro', 'closing_heading', 'closing_label', 'closing_url'):
            legacy.pop(key)
        html = service.render_newsletter(db, legacy, date(2026, 11, 3))['html']
        assert 'There’s always a place for you at WOVCC.' in html
        assert 'Weekly edit' not in html and 'Cricket. Community.' not in html

        custom = default_document()
        custom.update(header_label='Club news', intro='Big week ahead.',
                      closing_heading='', closing_label='Book a table', closing_url='/contact')
        html = service.render_newsletter(db, custom, date(2026, 11, 3))['html']
        assert 'Club news' in html and 'Big week ahead.' in html
        assert 'Book a table' in html and '/contact"' in html

        custom.update(closing_label='')
        html = service.render_newsletter(db, custom, date(2026, 11, 3))['html']
        assert 'Book a table' not in html and 'border-radius:12px;border-collapse:separate"><tr><td align="center"' not in html


def test_offline_import_preserves_suppressions_and_local_opt_outs(setup):
    members = [{'email_address': email, 'status': status, 'merge_fields': {}}
               for email, status in [('active@example.com', 'subscribed'),
                                     ('out@example.com', 'unsubscribed'),
                                     ('bad@example.com', 'cleaned'),
                                     ('local-out@example.com', 'subscribed')]]
    snapshot = {'schema_version': 1, 'audiences': [{
        'audience': {'id': 'club', 'name': 'Club newsletter'}, 'members': members}]}
    with setup.db() as db:
        add_subscriber(db, 'local-out@example.com', 'unsubscribed', 'unsubscribe')
        db.add(User(name='Old flag', email='out@example.com', password_hash='unused', newsletter=True))
        db.commit()
        result = import_snapshot(db, snapshot)
        db.commit()
        assert result['statuses']['active'] == 1
        assert db.query(NewsletterSubscriber).filter_by(email='bad@example.com').one().status == 'bounced'
        assert db.query(NewsletterSubscriber).filter_by(email='local-out@example.com').one().status == 'unsubscribed'
        assert db.query(User).filter_by(email='out@example.com').one().newsletter is False
        import_snapshot(db, snapshot)
        db.commit()
        assert db.query(NewsletterSubscriber).count() == 4


def test_subscription_updates_profile_and_explicit_resubscription(setup):
    with setup.db() as db:
        audience.set_subscription(db, 'MEMBER@example.com', True)
        db.commit()
        assert db.get(User, setup.member_id).newsletter is True
        audience.set_subscription(db, 'member@example.com', False, source='unsubscribe')
        db.commit()
        audience.seed_account_subscribers(db)
        assert db.query(NewsletterSubscriber).one().status == 'unsubscribed'
    audience.subscribe_to_newsletter('member@example.com')
    with setup.db() as db:
        assert db.query(NewsletterSubscriber).one().status == 'active'


def test_daily_capacity_reserves_transactional_mail(setup):
    with setup.db() as db:
        settings = service.get_settings(db)
        for index in range(276):
            add_subscriber(db, f'person{index}@example.com')
        db.add(EmailSendLog(category='transactional'))
        db.commit()
        capacity = service.audience_capacity(db, settings)
        assert capacity['available_today'] == 275
        assert not capacity['can_send']
        with pytest.raises(ValueError):
            service.queue_campaign(db, settings, default_document(), date(2026, 11, 3))
        settings.daily_limit = 0
        assert service.audience_capacity(db, settings)['can_send']


def test_queue_is_idempotent_and_opt_out_before_send_is_skipped(setup):
    with setup.db() as db:
        reader = add_subscriber(db)
        settings = service.get_settings(db)
        first = service.queue_campaign(db, settings, default_document(), date(2026, 11, 3))
        again = service.queue_campaign(db, settings, default_document(), date(2026, 11, 3))
        assert first.id == again.id
        reader.status = 'unsubscribed'
        db.commit()
        service.process_campaign(db, first, settings)
        assert first.status == 'completed' and first.skipped_count == 1
        assert not setup.sent


def test_successful_delivery_has_personal_unsubscribe_and_is_not_repeated(setup):
    with setup.db() as db:
        add_subscriber(db)
        settings = service.get_settings(db)
        campaign = service.queue_campaign(db, settings, default_document(), date(2026, 11, 3))
        db.commit()
        service.process_campaign(db, campaign, settings)
        service.process_campaign(db, campaign, settings)
        assert len(setup.sent) == 1 and campaign.sent_count == 1
        headers = setup.sent[0][1]['headers']
        assert headers['List-Unsubscribe-Post'] == 'List-Unsubscribe=One-Click'
        assert '/newsletter/unsubscribe/' in headers['List-Unsubscribe']
        assert '__WOVCC_UNSUBSCRIBE_URL__' not in setup.sent[0][1]['body_html']


def test_ambiguous_smtp_failure_is_paused_without_retry(setup, monkeypatch):
    def fail(*args, **kwargs):
        raise smtplib.SMTPServerDisconnected('Connection ended after DATA')
    monkeypatch.setattr(EmailConfig, 'send_email', fail)
    with setup.db() as db:
        add_subscriber(db)
        settings = service.get_settings(db)
        campaign = service.queue_campaign(db, settings, default_document(), date(2026, 11, 3))
        db.commit()
        service.process_campaign(db, campaign, settings)
        assert campaign.status == 'paused'
        assert db.query(NewsletterDelivery).one().status == 'uncertain'
        identifier = campaign.id
    response = setup.client.post(f'/api/admin/newsletter/campaigns/{identifier}/resume', headers=setup.headers, json={})
    assert response.status_code == 400


def test_interrupted_claim_is_never_automatically_resent(setup):
    with setup.db() as db:
        add_subscriber(db)
        settings = service.get_settings(db)
        campaign = service.queue_campaign(db, settings, default_document(), date(2026, 11, 3))
        db.flush()
        db.query(NewsletterDelivery).one().status = 'sending'
        db.commit()
        service.process_campaign(db, campaign, settings)
        assert campaign.status == 'paused'
        assert db.query(NewsletterDelivery).one().status == 'uncertain'
        assert not setup.sent


def test_scheduler_is_paused_by_default_and_runs_one_due_edition(setup, monkeypatch):
    now = datetime(2026, 11, 3, 10, 1)
    monkeypatch.setattr(service, 'utc_now', lambda: now)
    with setup.db() as db:
        add_subscriber(db)
        settings = service.get_settings(db)
        settings.next_send_at = now - timedelta(minutes=1)
        db.commit()
    service.run_newsletter_tick()
    assert not setup.sent
    with setup.db() as db:
        service.get_settings(db).enabled = True
        db.commit()
    service.run_newsletter_tick()
    service.run_newsletter_tick()
    assert len(setup.sent) == 1
    with setup.db() as db:
        assert db.query(NewsletterCampaign).count() == 1
        assert service.get_settings(db).next_send_at == datetime(2026, 11, 10, 10)


def test_api_requires_real_admin_and_write_header(setup):
    assert setup.client.get('/api/admin/newsletter').status_code == 401
    token = generate_token(setup.member_id, 'member@example.com')['access_token']
    assert setup.client.get('/api/admin/newsletter', headers={'Authorization': 'Bearer ' + token}).status_code == 403
    headers = {'Authorization': setup.headers['Authorization']}
    assert setup.client.post('/api/admin/newsletter/preview', headers=headers, json={}).status_code == 403
    assert setup.client.get('/api/admin/newsletter', headers=setup.headers).status_code == 200


def test_save_detects_concurrent_edits_and_does_not_enable_over_limit(setup):
    payload = setup.client.get('/api/admin/newsletter', headers=setup.headers).json['settings']
    response = setup.client.put('/api/admin/newsletter', headers=setup.headers, json=payload)
    assert response.status_code == 200
    assert setup.client.put('/api/admin/newsletter', headers=setup.headers, json=payload).status_code == 409
    payload = response.json['settings']
    payload['enabled'] = True
    with setup.db() as db:
        for index in range(300):
            add_subscriber(db, f'reader{index}@example.com')
        db.commit()
    assert setup.client.put('/api/admin/newsletter', headers=setup.headers, json=payload).status_code == 400
    with setup.db() as db:
        assert service.get_settings(db).enabled is False


def test_test_email_only_goes_to_authenticated_admin(setup):
    response = setup.client.post('/api/admin/newsletter/test', headers=setup.headers,
                                 json={'document': default_document(), 'email': 'someone-else@example.com'})
    assert response.status_code == 200
    assert setup.sent[0][0][0] == 'admin@example.com'


def test_signed_unsubscribe_get_is_scanner_safe_and_post_is_idempotent(setup):
    with setup.db() as db:
        subscriber = add_subscriber(db)
        token = service.unsubscribe_token(subscriber)
        db.commit()
    path = '/newsletter/unsubscribe/' + token
    assert setup.client.get(path).status_code == 200
    with setup.db() as db:
        assert db.query(NewsletterSubscriber).one().status == 'active'
    for _ in range(2):
        assert setup.client.post(path, data={'List-Unsubscribe': 'One-Click'}).status_code == 200
    with setup.db() as db:
        assert db.query(NewsletterSubscriber).one().status == 'unsubscribed'
    assert setup.client.get(path + 'bad').status_code == 400


def test_image_upload_reencodes_and_rejects_non_images(setup, tmp_path, monkeypatch):
    monkeypatch.setattr(routes, 'Path', lambda value: tmp_path)
    source = io.BytesIO()
    Image.new('RGB', (200, 120), '#1a5f5f').save(source, 'JPEG')
    source.seek(0)
    response = setup.client.post('/api/admin/newsletter/images', headers=setup.headers,
                                 data={'image': (source, 'photo.jpg')})
    assert response.status_code == 200 and response.json['url'].endswith('.jpg')
    assert len(list((tmp_path / 'uploads' / 'newsletter').glob('*.jpg'))) == 1
    response = setup.client.post('/api/admin/newsletter/images', headers=setup.headers,
                                 data={'image': (io.BytesIO(b'<script>bad</script>'), 'photo.jpg')})
    assert response.status_code == 400


def test_public_signup_and_profile_opt_out_share_the_same_audience(setup):
    response = setup.client.post('/api/newsletter/subscribe', json={'email': 'member@example.com'})
    assert response.status_code == 200
    token = generate_token(setup.member_id, 'member@example.com')['access_token']
    response = setup.client.post('/api/user/update', json={'newsletter': False},
                                 headers={'Authorization': 'Bearer ' + token})
    assert response.status_code == 200
    with setup.db() as db:
        assert db.get(User, setup.member_id).newsletter is False
        assert db.query(NewsletterSubscriber).one().status == 'unsubscribed'


def test_account_email_change_moves_consent_atomically(setup, monkeypatch):
    monkeypatch.setattr(account_routes, 'validate_email', lambda value: None)
    audience.subscribe_to_newsletter('member@example.com')
    token = generate_token(setup.member_id, 'member@example.com')['access_token']
    response = setup.client.post('/api/user/change-email', json={'new_email': 'new-member@example.com'},
                                 headers={'Authorization': 'Bearer ' + token})
    assert response.status_code == 200
    with setup.db() as db:
        assert db.get(User, setup.member_id).email == 'new-member@example.com'
        assert db.get(User, setup.member_id).newsletter is True
        assert db.query(NewsletterSubscriber).filter_by(email='member@example.com').one().status == 'unsubscribed'
        assert db.query(NewsletterSubscriber).filter_by(email='new-member@example.com').one().status == 'active'


def test_admin_preference_and_deletion_update_the_audience(setup):
    response = setup.client.put(f'/api/admin/users/{setup.member_id}', headers=setup.headers,
                                json={'newsletter': True})
    assert response.status_code == 200
    with setup.db() as db:
        assert db.query(NewsletterSubscriber).filter_by(email='member@example.com').one().status == 'active'
    response = setup.client.delete(f'/api/admin/users/{setup.member_id}', headers=setup.headers)
    assert response.status_code == 200
    with setup.db() as db:
        assert db.query(NewsletterSubscriber).filter_by(email='member@example.com').one().status == 'unsubscribed'


@pytest.mark.parametrize('existing_account', [False, True])
def test_paid_signup_records_consent_in_the_checkout_transaction(setup, monkeypatch, existing_account):
    import routes_api_webhooks as webhook_routes
    from database import PendingRegistration
    setup.client.application.register_blueprint(webhook_routes.webhooks_api_bp)
    monkeypatch.setattr(webhook_routes, 'STRIPE_WEBHOOK_SECRET', 'test-only')
    monkeypatch.setattr(webhook_routes, 'log_signup', lambda **kwargs: None)
    monkeypatch.setattr(EmailConfig, 'send_welcome_receipt_email', lambda **kwargs: True)
    email = 'member@example.com' if existing_account else 'new-signup@example.com'
    with setup.db() as db:
        pending = PendingRegistration(name='New Member', email=email, password_hash='unused',
                                      activation_token='test-activation', newsletter=True)
        db.add(pending)
        db.flush()
        pending_id = pending.id
        db.commit()
    event = {'type': 'checkout.session.completed', 'data': {'object': {
        'id': 'cs_test', 'payment_status': 'paid', 'metadata': {'pending_id': str(pending_id)},
        'amount_total': 1500, 'currency': 'gbp', 'customer': 'cus_test',
    }}}
    monkeypatch.setattr(webhook_routes, 'verify_webhook_signature', lambda *args: event)
    response = setup.client.post('/api/payments/webhook', data='test-event')
    assert response.status_code == 200
    with setup.db() as db:
        assert db.query(User).filter_by(email=email).one().newsletter is True
        assert db.query(NewsletterSubscriber).filter_by(email=email).one().status == 'active'
        assert db.get(PendingRegistration, pending_id) is None


def test_send_now_overrides_schedule_and_batch_mode(setup):
    with setup.db() as db:
        settings = service.get_settings(db)
        settings.batch_mode = True
        settings.send_weekday = 0  # Monday
        settings.daily_limit = 0
        settings.enabled = False
        s1 = add_subscriber(db, email='group0@example.com')
        s2 = add_subscriber(db, email='group1@example.com')
        s1.batch_index = 0
        s2.batch_index = 1
        db.add(NewsletterCampaign(
            run_key='edition:2026-11-24',
            subject='Earlier cancelled edition',
            html='<p>old</p>',
            plain_text='old',
            status='cancelled',
            scheduled_at=service.utc_now(),
        ))
        db.commit()

    bad = setup.client.post(
        '/api/admin/newsletter/send',
        headers=setup.headers,
        json={'document': default_document(), 'edition_date': '2026-11-24', 'send_now': 'yes'},
    )
    assert bad.status_code == 400

    wrong_day = setup.client.post(
        '/api/admin/newsletter/send',
        headers=setup.headers,
        json={'document': default_document(), 'edition_date': '2026-11-24', 'send_now': False},
    )
    assert wrong_day.status_code == 400

    response = setup.client.post(
        '/api/admin/newsletter/send',
        headers=setup.headers,
        json={'document': default_document(), 'edition_date': '2026-11-24', 'send_now': True},
    )
    assert response.status_code == 202
    data = response.get_json()
    campaign_id = data['campaign']['id']

    with setup.db() as db:
        settings = service.get_settings(db)
        campaign = db.get(NewsletterCampaign, campaign_id)
        assert campaign.run_key.startswith('immediate:')
        deliveries = db.query(NewsletterDelivery).filter_by(campaign_id=campaign.id).all()
        assert len(deliveries) == 2
        assert all(d.batch_index == 0 and d.send_by is None and d.not_before <= service.utc_now() for d in deliveries)
        service.process_campaign(db, campaign, settings)
        db.refresh(campaign)
        db.refresh(settings)
        assert campaign.status == 'completed'
        assert campaign.sent_count == 2
        assert settings.batch_mode is True
        assert settings.enabled is False
    assert len(setup.sent) == 2
