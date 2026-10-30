"""Daily cohorts, durable retries, offline migration and honest engagement metrics."""
import csv
import io
import json
import smtplib
from datetime import date, datetime, timedelta
from uuid import uuid4

import pytest
from bs4 import BeautifulSoup

from test_newsletter import setup, add_subscriber
import newsletter_audience as audience
import newsletter_service as service
import newsletter_analytics as analytics
import newsletter_cleanup as cleanup
import routes_api_newsletter as routes
from newsletter_migration import import_snapshot
from newsletter_content import default_document
from database import (NewsletterSubscriber, NewsletterDelivery, NewsletterCampaign,
                      NewsletterContactSource, NewsletterLegacyCampaign, EmailSendLog,
                      NewsletterReadSession)
from email_config import EmailConfig

MONDAY = datetime(2026, 11, 2, 10, 1)


def grouped_campaign(setup, monkeypatch, counts=(2, 2, 2)):
    clock = [MONDAY]
    monkeypatch.setattr(service, 'utc_now', lambda: clock[0])
    with setup.db() as db:
        settings = service.get_settings(db)
        settings.batch_mode, settings.send_weekday = True, 0
        for group, count in enumerate(counts):
            for index in range(count):
                person = add_subscriber(db, f'group{group}-reader{index}@example.com')
                person.batch_index = group
        campaign = service.queue_campaign(db, settings, default_document(), MONDAY.date())
        identifier = campaign.id
        db.commit()
    return identifier, clock


def test_fixed_weekday_groups_resume_without_duplicates(setup, monkeypatch):
    identifier, clock = grouped_campaign(setup, monkeypatch)
    with setup.db() as db:
        settings = service.get_settings(db)
        campaign = db.get(NewsletterCampaign, identifier)
        for day in range(3):
            clock[0] = MONDAY + timedelta(days=day)
            service.process_campaign(db, campaign, settings)
            assert len(setup.sent) == (day + 1) * 2
            assert all(f'group{day}-' in args[0] for args, kwargs in setup.sent[day * 2:])
            service.process_campaign(db, campaign, settings)
            assert len(setup.sent) == (day + 1) * 2
        assert campaign.status == 'completed'
        assert len({args[0] for args, kwargs in setup.sent}) == 6
        before = {row.email: row.batch_index for row in db.query(NewsletterSubscriber)}
        clock[0] = MONDAY + timedelta(days=7)
        new = service.queue_campaign(db, settings, default_document(), clock[0].date())
        db.commit()
        service.process_campaign(db, new, settings)
        assert len(setup.sent) == 8
        assert before == {row.email: row.batch_index for row in db.query(NewsletterSubscriber)}


def test_real_audience_group_sizes_stay_stable_when_contacts_join(setup):
    with setup.db() as db:
        settings = service.get_settings(db)
        settings.batch_mode = True
        for index in range(584):
            add_subscriber(db, f'reader{index}@example.com')
        audience.assign_batch_groups(db, settings)
        before = {row.email: row.batch_index for row in db.query(NewsletterSubscriber)}
        assert [sum(group == day for group in before.values()) for day in range(3)] == [275, 275, 34]
        db.query(NewsletterSubscriber).filter_by(email='reader0@example.com').one().status = 'unsubscribed'
        newcomer = add_subscriber(db, 'new-reader@example.com')
        audience.assign_batch_groups(db, settings)
        assert newcomer.batch_index == 2
        assert all(before[row.email] == row.batch_index for row in db.query(NewsletterSubscriber)
                   if row.email in before)


def test_other_emails_use_the_reserved_slots_before_reducing_a_cohort(setup):
    with setup.db() as db:
        settings = service.get_settings(db)
        for _ in range(25):
            db.add(EmailSendLog(category='transactional'))
        db.commit()
        assert service.audience_capacity(db, settings)['available_today'] == 275
        db.add(EmailSendLog(category='transactional'))
        db.commit()
        assert service.audience_capacity(db, settings)['available_today'] == 274


def test_missed_weekday_copies_are_not_moved_into_someone_elses_day(setup, monkeypatch):
    identifier, clock = grouped_campaign(setup, monkeypatch)
    clock[0] = MONDAY + timedelta(days=1)
    with setup.db() as db:
        campaign = db.get(NewsletterCampaign, identifier)
        service.process_campaign(db, campaign, service.get_settings(db))
        assert campaign.skipped_count == 2
        assert len(setup.sent) == 2
        assert all('group1-' in args[0] for args, kwargs in setup.sent)


def test_invalid_recipient_is_excluded_and_the_rest_of_the_group_continues(setup, monkeypatch):
    identifier, clock = grouped_campaign(setup, monkeypatch, counts=(3,))
    accepted = []
    def send(email, *args, **kwargs):
        if 'reader0' in email:
            raise smtplib.SMTPRecipientsRefused({email: (550, b'5.1.1 User unknown')})
        accepted.append(email)
        return True
    monkeypatch.setattr(EmailConfig, 'send_email', send)
    with setup.db() as db:
        campaign = db.get(NewsletterCampaign, identifier)
        service.process_campaign(db, campaign, service.get_settings(db))
        assert len(accepted) == 2 and campaign.status == 'completed'
        assert db.query(NewsletterSubscriber).filter_by(email='group0-reader0@example.com').one().status == 'bounced'


def test_temporary_rejection_retries_on_the_same_weekday_and_holds_after_three(setup, monkeypatch):
    identifier, clock = grouped_campaign(setup, monkeypatch, counts=(1,))
    def send(email, *args, **kwargs):
        raise smtplib.SMTPRecipientsRefused({email: (450, b'4.2.2 Mailbox full')})
    monkeypatch.setattr(EmailConfig, 'send_email', send)
    with setup.db() as db:
        campaign = db.get(NewsletterCampaign, identifier)
        settings = service.get_settings(db)
        for attempt in range(3):
            service.process_campaign(db, campaign, settings)
            clock[0] += timedelta(minutes=16)
        assert db.query(NewsletterSubscriber).one().status == 'held'
        assert db.query(NewsletterDelivery).one().attempt_count == 3
        assert campaign.status == 'completed'


def test_provider_quota_does_not_mark_a_valid_address_as_bad(setup, monkeypatch):
    identifier, clock = grouped_campaign(setup, monkeypatch, counts=(1,))
    def send(*args, **kwargs):
        raise smtplib.SMTPDataError(451, b'Daily quota exceeded')
    monkeypatch.setattr(EmailConfig, 'send_email', send)
    with setup.db() as db:
        campaign = db.get(NewsletterCampaign, identifier)
        service.process_campaign(db, campaign, service.get_settings(db))
        assert campaign.status == 'waiting'
        assert db.query(NewsletterSubscriber).one().status == 'active'
        assert db.query(NewsletterDelivery).one().status == 'pending'


def test_cleanup_preserves_unknown_dns_results_and_excludes_definitive_failures(setup):
    with setup.db() as db:
        add_subscriber(db, 'valid@example.com')
        add_subscriber(db, 'bad@no-mail.example.net')
        add_subscriber(db, 'unknown@slow.example.org')
        add_subscriber(db, 'broken-address')
        add_subscriber(db, 'out@example.com', 'unsubscribed')
        result = cleanup.clean_audience(db, lookup=lambda domain: {'example.com': True, 'no-mail.example.net': False, 'slow.example.org': None}[domain])
        db.commit()
        assert result == {'checked': 4, 'newly_excluded': 2, 'unknown_domains': 1}
        assert db.query(NewsletterSubscriber).count() == 5
        assert db.query(NewsletterSubscriber).filter_by(email='unknown@slow.example.org').one().status == 'active'
        assert db.query(NewsletterSubscriber).filter_by(email='out@example.com').one().status == 'unsubscribed'


def test_contacts_and_exports_remove_suppressed_addresses_but_keep_opt_outs(setup):
    statuses = ('active', 'unsubscribed', 'bounced', 'invalid', 'held', 'pending')
    with setup.db() as db:
        for status in statuses:
            add_subscriber(db, f'{status}@example.com', status)
        db.commit()
    expected = {'active@example.com', 'held@example.com', 'pending@example.com'}
    response = setup.client.get('/api/admin/newsletter/audience', headers=setup.headers)
    assert response.status_code == 200
    assert response.json['total'] == 3
    assert {contact['email'] for contact in response.json['contacts']} == expected
    for status in ('unsubscribed', 'bounced', 'invalid'):
        filtered = setup.client.get('/api/admin/newsletter/audience',
                                    query_string={'status': status}, headers=setup.headers)
        searched = setup.client.get('/api/admin/newsletter/audience',
                                    query_string={'q': f'{status}@example.com'}, headers=setup.headers)
        assert filtered.json['total'] == searched.json['total'] == 0
    exported = setup.client.get('/api/admin/newsletter/audience/export', headers=setup.headers)
    assert exported.status_code == 200
    rows = csv.DictReader(io.StringIO(exported.get_data(as_text=True)))
    assert {row['Email'] for row in rows} == expected
    with setup.db() as db:
        assert {row.status for row in db.query(NewsletterSubscriber)} == set(statuses)
        audience.set_subscription(db, 'active@example.com', False)
        db.commit()
    remaining = setup.client.get('/api/admin/newsletter/audience', headers=setup.headers)
    assert remaining.json['total'] == 2
    assert all(contact['email'] != 'active@example.com' for contact in remaining.json['contacts'])


def test_final_snapshot_imports_all_audiences_full_fields_reports_and_suppressions(setup):
    member = lambda email, status='subscribed': {'id': email, 'email_address': email, 'status': status,
                                               'merge_fields': {'FNAME': 'Reader', 'ADDRESS': {'city': 'Wickersley'}},
                                               'tags': [{'name': 'Club'}]}
    snapshot = {'schema_version': 1, 'audiences': [
        {'audience': {'id': 'main', 'name': 'Club'}, 'members': [member('one@example.com'), member('out@example.com', 'unsubscribed')]},
        {'audience': {'id': 'other', 'name': 'Marketing'}, 'members': [member('one@example.com'), member('bad@example.com', 'cleaned')]},
        {'audience': {'id': 'test', 'name': 'Test list'}, 'members': [member('test@example.com')]},
    ], 'reports': [{'id': 'old-1', 'subject_line': 'Old edition', 'emails_sent': 100,
                    'bounces': {'hard_bounces': 2, 'soft_bounces': 1}, 'opens': {'unique_opens': 40, 'opens_total': 55},
                    'clicks': {'unique_subscriber_clicks': 5}, 'send_time': '2026-10-26T10:00:00Z'}]}
    with setup.db() as db:
        result = import_snapshot(db, snapshot)
        db.commit()
        assert result['source_records'] == 5 and result['unique_contacts'] == 4
        assert db.query(NewsletterContactSource).count() == 5
        assert db.query(NewsletterSubscriber).filter_by(email='test@example.com').one().status == 'held'
        assert db.query(NewsletterLegacyCampaign).one().delivered_count == 97
        assert 'Wickersley' in db.query(NewsletterContactSource).first().record_json
        import_snapshot(db, snapshot)
        db.commit()
        assert db.query(NewsletterContactSource).count() == 5
        assert db.query(NewsletterLegacyCampaign).count() == 1
    assert setup.client.post('/api/admin/newsletter/import-mailchimp', headers=setup.headers, json={}).status_code == 404


def accepted_delivery(setup, monkeypatch):
    identifier, clock = grouped_campaign(setup, monkeypatch, counts=(1,))
    with setup.db() as db:
        campaign = db.get(NewsletterCampaign, identifier)
        service.process_campaign(db, campaign, service.get_settings(db))
        delivery = db.query(NewsletterDelivery).one()
        return identifier, delivery.id, delivery.tracking_token, clock


def test_open_pixel_and_signed_click_stats_are_unique_per_recipient(setup, monkeypatch):
    campaign_id, delivery_id, token, clock = accepted_delivery(setup, monkeypatch)
    for _ in range(2):
        response = setup.client.get(f'/newsletter/open/{token}.gif')
        assert response.mimetype == 'image/gif' and response.headers['Cache-Control'].startswith('no-store')
    link = analytics.token_serializer().dumps({'delivery': token, 'url': 'https://wickersleycricket.com/events'})
    assert setup.client.get('/newsletter/click/' + link).status_code == 302
    assert setup.client.get('/newsletter/click/' + link + 'tamper').status_code == 400
    metrics = setup.client.get(f'/api/admin/newsletter/stats?edition=local:{campaign_id}', headers=setup.headers).json['metrics']
    assert metrics['unique_opens'] == 1 and metrics['total_opens'] == 2
    assert metrics['unique_clicks'] == 1 and metrics['inbox_reading_time_available'] is False
    assert metrics['average_online_seconds'] is None


def test_online_time_is_bounded_by_elapsed_time_and_not_reported_as_inbox_time(setup, monkeypatch):
    campaign_id, delivery_id, token, clock = accepted_delivery(setup, monkeypatch)
    monkeypatch.setattr(routes, 'utc_now', lambda: clock[0])
    path = f'/api/newsletter/reading/{token}'
    key = str(uuid4())
    assert setup.client.post(path, json={'session_key': key, 'active_seconds': 0}).status_code == 204
    clock[0] += timedelta(seconds=20)
    assert setup.client.post(path, json={'session_key': key, 'active_seconds': 20}).status_code == 204
    for _ in range(3):
        setup.client.post(path, json={'session_key': key, 'active_seconds': 1000})
    with setup.db() as db:
        assert 20 <= db.query(NewsletterReadSession).one().active_seconds <= 22
    assert setup.client.get('/newsletter/read/' + token).status_code == 200
    metrics = setup.client.get(f'/api/admin/newsletter/stats?edition=local:{campaign_id}', headers=setup.headers).json['metrics']
    assert metrics['online_sessions'] == 1 and metrics['average_online_seconds'] <= 22
    assert metrics['inbox_reading_time_available'] is False


def test_provider_bounces_require_authentication_and_deduplicate_retries(setup, monkeypatch):
    campaign_id, delivery_id, token, clock = accepted_delivery(setup, monkeypatch)
    payload = {'event': 'hard_bounce', 'email': 'group0-reader0@example.com',
               'X-Mailin-custom': f'wovcc_delivery={token}', 'ts_event': 1793613600, 'message-id': 'provider-id'}
    assert setup.client.post('/api/newsletter/brevo-events', json=payload).status_code == 403
    headers = {'X-WOVCC-Webhook-Token': analytics.webhook_secret()}
    assert setup.client.post('/api/newsletter/brevo-events', json=payload, headers=headers).json['applied'] == 1
    assert setup.client.post('/api/newsletter/brevo-events', json=payload, headers=headers).json['applied'] == 0
    with setup.db() as db:
        assert db.query(NewsletterSubscriber).one().status == 'bounced'
        assert db.get(NewsletterDelivery, delivery_id).provider_status == 'hard_bounce'


def test_unsubscribe_links_are_never_wrapped_in_click_tracking(setup, monkeypatch):
    campaign_id, delivery_id, token, clock = accepted_delivery(setup, monkeypatch)
    html = setup.sent[0][1]['body_html']
    soup = BeautifulSoup(html, 'html.parser')
    link = next(anchor for anchor in soup.find_all('a') if anchor.get_text() == 'Unsubscribe')
    assert '/newsletter/unsubscribe/' in link['href'] and '/newsletter/click/' not in link['href']
    assert 'Read this edition online' in html and f'/newsletter/open/{token}.gif' in html
