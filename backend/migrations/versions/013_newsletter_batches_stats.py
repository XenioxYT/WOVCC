"""Daily batches, engagement, bounce handling and a final Mailchimp data import."""
from alembic import op
import sqlalchemy as sa

revision = '013_newsletter_batches_stats'
down_revision = '012_newsletter'
branch_labels = None
depends_on = None


def upgrade():
    additions = {
        'newsletter_subscribers': [
            sa.Column('batch_index', sa.Integer()),
            sa.Column('suppression_reason', sa.String(500)),
            sa.Column('soft_bounce_count', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('last_bounce_campaign_id', sa.Integer()),
            sa.Column('last_bounce_at', sa.DateTime()),
        ],
        'newsletter_settings': [
            sa.Column('batch_mode', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('tracking_enabled', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('audience_cleaned_at', sa.DateTime()),
            sa.Column('mailchimp_disconnected_at', sa.DateTime()),
            sa.Column('webhook_last_event_at', sa.DateTime()),
        ],
        'newsletter_campaigns': [
            sa.Column('next_attempt_at', sa.DateTime()),
            sa.Column('expires_at', sa.DateTime()),
            sa.Column('tracking_enabled', sa.Boolean(), nullable=False, server_default=sa.true()),
        ],
        'newsletter_deliveries': [
            sa.Column('batch_index', sa.Integer()),
            sa.Column('not_before', sa.DateTime()),
            sa.Column('send_by', sa.DateTime()),
            sa.Column('tracking_token', sa.String(64)),
            sa.Column('provider_status', sa.String(32), nullable=False, server_default='pending'),
            *[sa.Column(name, sa.DateTime()) for name in (
                'delivered_at', 'bounced_at', 'first_opened_at', 'last_opened_at', 'first_clicked_at')],
            *[sa.Column(name, sa.Integer(), nullable=False, server_default='0')
              for name in ('open_count', 'click_count', 'attempt_count')],
        ],
    }
    for table, columns in additions.items():
        for column in columns:
            op.add_column(table, column)
    op.create_index('ix_newsletter_campaigns_next_attempt_at', 'newsletter_campaigns', ['next_attempt_at'])
    op.create_index('ix_newsletter_deliveries_tracking_token', 'newsletter_deliveries', ['tracking_token'], unique=True)
    op.create_index('ix_newsletter_deliveries_not_before', 'newsletter_deliveries', ['not_before'])
    op.create_table('newsletter_contact_sources',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('subscriber_id', sa.Integer(), sa.ForeignKey('newsletter_subscribers.id')),
        sa.Column('audience_id', sa.String(80), nullable=False),
        sa.Column('audience_name', sa.String(255), nullable=False),
        sa.Column('contact_id', sa.String(100), nullable=False),
        sa.Column('original_status', sa.String(32), nullable=False),
        sa.Column('record_json', sa.Text(), nullable=False),
        sa.Column('imported_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('audience_id', 'contact_id', name='uq_newsletter_contact_source'))
    op.create_index('ix_newsletter_contact_sources_subscriber_id', 'newsletter_contact_sources', ['subscriber_id'])
    op.create_table('newsletter_legacy_campaigns',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('provider_id', sa.String(100), nullable=False, unique=True),
        sa.Column('subject', sa.String(255), nullable=False),
        sa.Column('sent_at', sa.DateTime()),
        *[sa.Column(name, sa.Integer(), nullable=False) for name in (
            'recipient_count', 'delivered_count', 'unique_opens', 'total_opens',
            'unique_clicks', 'total_clicks', 'hard_bounces', 'soft_bounces')],
        sa.Column('report_json', sa.Text(), nullable=False))
    op.create_index('ix_newsletter_legacy_campaigns_sent_at', 'newsletter_legacy_campaigns', ['sent_at'])
    op.create_table('newsletter_provider_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('delivery_id', sa.Integer(), sa.ForeignKey('newsletter_deliveries.id'), nullable=False),
        sa.Column('event_key', sa.String(64), nullable=False, unique=True),
        sa.Column('kind', sa.String(32), nullable=False),
        sa.Column('occurred_at', sa.DateTime(), nullable=False))
    op.create_index('ix_newsletter_provider_events_delivery_id', 'newsletter_provider_events', ['delivery_id'])
    op.create_table('newsletter_read_sessions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('delivery_id', sa.Integer(), sa.ForeignKey('newsletter_deliveries.id'), nullable=False),
        sa.Column('session_key', sa.String(36), nullable=False),
        sa.Column('active_seconds', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('delivery_id', 'session_key', name='uq_newsletter_read_session'))
    op.create_index('ix_newsletter_read_sessions_delivery_id', 'newsletter_read_sessions', ['delivery_id'])
    op.execute("UPDATE newsletter_deliveries SET provider_status = 'accepted' WHERE status = 'sent'")


def downgrade():
    for table in ('newsletter_read_sessions', 'newsletter_provider_events',
                  'newsletter_legacy_campaigns', 'newsletter_contact_sources'):
        op.drop_table(table)
    op.drop_index('ix_newsletter_deliveries_tracking_token', table_name='newsletter_deliveries')
    op.drop_index('ix_newsletter_deliveries_not_before', table_name='newsletter_deliveries')
    op.drop_index('ix_newsletter_campaigns_next_attempt_at', table_name='newsletter_campaigns')
    for table, fields in {
        'newsletter_deliveries': ('tracking_token', 'provider_status', 'delivered_at', 'bounced_at',
            'first_opened_at', 'last_opened_at', 'first_clicked_at', 'open_count', 'click_count', 'attempt_count',
            'batch_index', 'not_before', 'send_by'),
        'newsletter_campaigns': ('next_attempt_at', 'expires_at', 'tracking_enabled'),
        'newsletter_settings': ('batch_mode', 'tracking_enabled', 'audience_cleaned_at',
            'mailchimp_disconnected_at', 'webhook_last_event_at'),
        'newsletter_subscribers': ('batch_index', 'suppression_reason', 'soft_bounce_count',
            'last_bounce_campaign_id', 'last_bounce_at'),
    }.items():
        for field in fields:
            op.drop_column(table, field)
