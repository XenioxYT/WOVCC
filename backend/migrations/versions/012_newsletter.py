"""Local newsletter audience, designs, schedules and delivery ledger.

Revision ID: 012_newsletter
Revises: 011_drop_membership_cards
"""

from alembic import op
import sqlalchemy as sa

revision = '012_newsletter'
down_revision = '011_drop_membership_cards'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'newsletter_subscribers',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('email', sa.String(255), nullable=False),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('status', sa.String(24), nullable=False),
        sa.Column('source', sa.String(32), nullable=False),
        sa.Column('consent_at', sa.DateTime()),
        sa.Column('unsubscribed_at', sa.DateTime()),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_newsletter_subscribers_email', 'newsletter_subscribers', ['email'], unique=True)
    op.create_index('ix_newsletter_subscribers_status', 'newsletter_subscribers', ['status'])
    op.create_table(
        'newsletter_settings',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('document', sa.Text(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('send_weekday', sa.Integer(), nullable=False),
        sa.Column('send_time', sa.String(5), nullable=False),
        sa.Column('daily_limit', sa.Integer(), nullable=False),
        sa.Column('daily_reserve', sa.Integer(), nullable=False),
        sa.Column('next_send_at', sa.DateTime()),
        sa.Column('audience_imported_at', sa.DateTime()),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
    )
    op.create_table(
        'newsletter_campaigns',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('run_key', sa.String(100), nullable=False, unique=True),
        sa.Column('subject', sa.String(255), nullable=False),
        sa.Column('html', sa.Text(), nullable=False),
        sa.Column('plain_text', sa.Text(), nullable=False),
        sa.Column('status', sa.String(24), nullable=False),
        sa.Column('scheduled_at', sa.DateTime(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('completed_at', sa.DateTime()),
        sa.Column('recipient_count', sa.Integer(), nullable=False),
        sa.Column('sent_count', sa.Integer(), nullable=False),
        sa.Column('failed_count', sa.Integer(), nullable=False),
        sa.Column('skipped_count', sa.Integer(), nullable=False),
        sa.Column('error', sa.String(500)),
    )
    op.create_index('ix_newsletter_campaigns_status', 'newsletter_campaigns', ['status'])
    op.create_table(
        'newsletter_deliveries',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('campaign_id', sa.Integer(), sa.ForeignKey('newsletter_campaigns.id'), nullable=False),
        sa.Column('subscriber_id', sa.Integer(), sa.ForeignKey('newsletter_subscribers.id'), nullable=False),
        sa.Column('email', sa.String(255), nullable=False),
        sa.Column('status', sa.String(24), nullable=False),
        sa.Column('attempted_at', sa.DateTime()),
        sa.Column('sent_at', sa.DateTime()),
        sa.Column('error', sa.String(500)),
        sa.UniqueConstraint('campaign_id', 'subscriber_id', name='uq_newsletter_delivery'),
    )
    for field in ('campaign_id', 'subscriber_id', 'status', 'sent_at'):
        op.create_index(f'ix_newsletter_deliveries_{field}', 'newsletter_deliveries', [field])
    op.create_table(
        'email_send_log',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('category', sa.String(32), nullable=False),
        sa.Column('sent_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_email_send_log_sent_at', 'email_send_log', ['sent_at'])


def downgrade():
    for table in ('email_send_log', 'newsletter_deliveries', 'newsletter_campaigns',
                  'newsletter_settings', 'newsletter_subscribers'):
        op.drop_table(table)
