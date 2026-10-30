"""One-off import of an offline Mailchimp export; never called by the application.

Contact source records retain original merge fields, tags, permissions and status.
No API key or live provider connection is required to read the saved snapshot.
"""
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone

from database import (NewsletterContactSource, NewsletterLegacyCampaign,
                      NewsletterSettings, NewsletterSubscriber, User, newsletter_utc_now)
from newsletter_audience import normalize_email, seed_account_subscribers, suppress_subscriber
from sqlalchemy import func


def parse_date(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed
    except ValueError:
        return None


def import_snapshot(db, snapshot):
    if snapshot.get('schema_version') != 1 or not snapshot.get('audiences'):
        raise ValueError('The final audience snapshot is missing or unsupported.')
    grouped = defaultdict(list)
    imported = 0
    for collection in snapshot['audiences']:
        audience = collection['audience']
        for member in collection['members']:
            raw_email = str(member.get('email_address', '')).strip()
            try:
                email = normalize_email(raw_email)
                valid = True
            except ValueError:
                email, valid = raw_email.lower(), False
            subscriber = db.query(NewsletterSubscriber).filter_by(email=email).first() if email else None
            if subscriber is None and email and len(email) <= 255:
                subscriber = NewsletterSubscriber(email=email, name='', status='held', source='mailchimp')
                db.add(subscriber)
                db.flush()
            contact_id = str(member.get('id') or hashlib.sha256(raw_email.encode()).hexdigest())
            source = db.query(NewsletterContactSource).filter_by(
                audience_id=audience['id'], contact_id=contact_id).first()
            if source is None:
                source = NewsletterContactSource(audience_id=audience['id'], contact_id=contact_id)
                db.add(source)
            source.audience_name = audience.get('name', '')[:255]
            source.subscriber_id = subscriber.id if subscriber else None
            source.original_status = str(member.get('status', 'unknown'))[:32]
            source.record_json = json.dumps(member)
            source.imported_at = newsletter_utc_now()
            if subscriber:
                grouped[subscriber.id].append((member, audience, valid))
            imported += 1
            db.flush()
    for subscriber_id, records in grouped.items():
        subscriber = db.get(NewsletterSubscriber, subscriber_id)
        states = {record[0].get('status') for record in records}
        latest = max(records, key=lambda record: record[0].get('last_changed', ''))[0]
        fields = latest.get('merge_fields') or {}
        if not subscriber.name:
            subscriber.name = ' '.join(str(fields.get(key) or '') for key in ('FNAME', 'LNAME')).strip()[:255]
        if not all(record[2] for record in records):
            suppress_subscriber(db, subscriber, 'invalid', 'Invalid email address in the imported contact record.')
        elif 'cleaned' in states:
            suppress_subscriber(db, subscriber, 'bounced', 'Mailchimp recorded a permanent delivery failure.')
        elif subscriber.source != 'mailchimp':
            continue  # Local consent and opt-outs are newer and remain authoritative.
        elif 'unsubscribed' in states:
            suppress_subscriber(db, subscriber, 'unsubscribed', 'Unsubscribed in an imported audience.')
        elif any(member.get('status') == 'subscribed' and 'test' not in audience.get('name', '').lower()
                 for member, audience, valid in records):
            subscriber.status = 'active'
            subscriber.suppression_reason = None
            subscriber.consent_at = parse_date(latest.get('timestamp_opt')) or subscriber.consent_at
        elif 'pending' in states:
            suppress_subscriber(db, subscriber, 'pending', 'The original subscription was awaiting confirmation.')
        else:
            suppress_subscriber(db, subscriber, 'held', 'Imported without a confirmed live-newsletter subscription; review before sending.')
        db.query(User).filter(func.lower(User.email) == subscriber.email).update(
            {User.newsletter: subscriber.status == 'active'}, synchronize_session=False)
    # Preserve reports locally so shutting down Mailchimp does not erase the stats.
    for report in snapshot.get('reports', []):
        record = db.query(NewsletterLegacyCampaign).filter_by(provider_id=report['id']).first()
        if record is None:
            record = NewsletterLegacyCampaign(provider_id=report['id'])
            db.add(record)
        opens, clicks, bounces = report.get('opens') or {}, report.get('clicks') or {}, report.get('bounces') or {}
        record.subject = str(report.get('subject_line') or report.get('campaign_title') or 'Imported newsletter')[:255]
        record.sent_at = parse_date(report.get('send_time'))
        record.recipient_count = int(report.get('emails_sent') or 0)
        record.hard_bounces = int(bounces.get('hard_bounces') or 0)
        record.soft_bounces = int(bounces.get('soft_bounces') or 0)
        record.delivered_count = max(0, record.recipient_count - record.hard_bounces - record.soft_bounces)
        record.unique_opens = int(opens.get('unique_opens') or 0)
        record.total_opens = int(opens.get('opens_total') or 0)
        record.unique_clicks = int(clicks.get('unique_subscriber_clicks') or clicks.get('unique_clicks') or 0)
        record.total_clicks = int(clicks.get('clicks_total') or 0)
        record.report_json = json.dumps(report)
    # Recent bounce evidence supplements the contact's existing cleaned status.
    outcomes = defaultdict(list)
    for campaign in sorted(snapshot.get('recent_activity', []), key=lambda row: row.get('send_time', ''), reverse=True):
        for email in campaign.get('emails', []):
            try:
                address = normalize_email(email.get('email_address'))
            except ValueError:
                continue
            kinds = {str(item.get('type', '')).lower() for item in email.get('activity', [])
                     if item.get('action') == 'bounce'}
            outcomes[address].append('hard' if 'hard' in kinds else 'soft' if 'soft' in kinds else 'ok')
    for email, results in outcomes.items():
        subscriber = db.query(NewsletterSubscriber).filter_by(email=email).first()
        if not subscriber or subscriber.status != 'active':
            continue
        if 'hard' in results:
            suppress_subscriber(db, subscriber, 'bounced', 'Permanent bounce in a recent imported campaign.')
        elif len(results) >= 3 and results[:3] == ['soft', 'soft', 'soft']:
            subscriber.soft_bounce_count = 3
            suppress_subscriber(db, subscriber, 'held', 'Temporary delivery failures in three consecutive imported editions.')
    seed_account_subscribers(db)
    settings = db.get(NewsletterSettings, 1)
    settings.audience_imported_at = newsletter_utc_now()
    db.flush()
    return {'source_records': imported, 'unique_contacts': db.query(NewsletterSubscriber).count(),
            'audiences': len(snapshot['audiences']), 'reports': len(snapshot.get('reports', [])),
            'statuses': dict(db.query(NewsletterSubscriber.status, func.count(NewsletterSubscriber.id))
                             .group_by(NewsletterSubscriber.status).all())}
