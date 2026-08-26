"""Add canonical memberships, physical cards and in-club renewal audit rows.

Revision ID: 009_membership_cards
Revises: 008_event_lifecycle_metadata
Create Date: 2026-08-26
"""
from alembic import op
import sqlalchemy as sa


revision = '009_membership_cards'
down_revision = '008_event_lifecycle_metadata'
branch_labels = None
depends_on = None


MEMBERSHIP_STATES = "'active', 'pending', 'cancelled'"
CARD_STATES = "'pending_assignment', 'issued', 'linked', 'lost', 'replaced', 'retired'"
CARD_ROLES = "'primary', 'additional'"


def upgrade():
    op.create_table(
        'memberships',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('owner_user_id', sa.Integer(), nullable=False),
        sa.Column('tier', sa.String(length=100), server_default='Annual Member', nullable=False),
        sa.Column('state', sa.String(length=32), server_default='active', nullable=False),
        sa.Column('valid_from', sa.DateTime(), nullable=True),
        sa.Column('valid_until', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.CheckConstraint(f"state IN ({MEMBERSHIP_STATES})", name='ck_memberships_state'),
        sa.ForeignKeyConstraint(['owner_user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('owner_user_id', name='uq_memberships_owner_user_id'),
    )
    op.create_index('ix_memberships_state', 'memberships', ['state'])
    op.create_index('ix_memberships_valid_until', 'memberships', ['valid_until'])

    op.create_table(
        'membership_cards',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('membership_id', sa.Integer(), nullable=False),
        sa.Column('card_number', sa.String(length=64), nullable=True),
        sa.Column('card_role', sa.String(length=24), server_default='primary', nullable=False),
        sa.Column('state', sa.String(length=32), server_default='pending_assignment', nullable=False),
        sa.Column('holder_name', sa.String(length=255), nullable=True),
        sa.Column('holder_email', sa.String(length=255), nullable=True),
        sa.Column('linked_user_id', sa.Integer(), nullable=True),
        sa.Column('issued_at', sa.DateTime(), nullable=True),
        sa.Column('linked_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.CheckConstraint(f"card_role IN ({CARD_ROLES})", name='ck_membership_cards_role'),
        sa.CheckConstraint(f"state IN ({CARD_STATES})", name='ck_membership_cards_state'),
        sa.ForeignKeyConstraint(['linked_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['membership_id'], ['memberships.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('card_number', name='uq_membership_cards_card_number'),
    )
    op.create_index('ix_membership_cards_membership_id', 'membership_cards', ['membership_id'])
    op.create_index('ix_membership_cards_state', 'membership_cards', ['state'])
    op.create_index('ix_membership_cards_holder_email', 'membership_cards', ['holder_email'])
    op.create_index('ix_membership_cards_linked_user_id', 'membership_cards', ['linked_user_id'])

    op.create_table(
        'membership_renewals',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('membership_id', sa.Integer(), nullable=False),
        sa.Column('recorded_by_user_id', sa.Integer(), nullable=True),
        sa.Column('source', sa.String(length=32), server_default='club', nullable=False),
        sa.Column('renewed_at', sa.DateTime(), nullable=False),
        sa.Column('valid_until', sa.DateTime(), nullable=False),
        sa.Column('note', sa.String(length=500), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.CheckConstraint("source = 'club'", name='ck_membership_renewals_source'),
        sa.ForeignKeyConstraint(['membership_id'], ['memberships.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['recorded_by_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_membership_renewals_membership_id', 'membership_renewals', ['membership_id'])
    op.create_index('ix_membership_renewals_valid_until', 'membership_renewals', ['valid_until'])
    op.create_index('ix_membership_renewals_recorded_by_user_id', 'membership_renewals', ['recorded_by_user_id'])

    # Preserve current membership dates and tier. No physical card number is
    # inferred: every historical card starts as a pending assignment.
    op.execute("""
        INSERT INTO memberships (
            owner_user_id, tier, state, valid_from, valid_until, created_at, updated_at
        )
        SELECT
            u.id,
            COALESCE(NULLIF(u.membership_tier, ''), 'Annual Member'),
            CASE
                WHEN LOWER(COALESCE(u.payment_status, 'active')) = 'cancelled' THEN 'cancelled'
                WHEN LOWER(COALESCE(u.payment_status, 'active')) = 'pending' THEN 'pending'
                ELSE 'active'
            END,
            COALESCE(u.membership_start_date, u.join_date, u.created_at, CURRENT_TIMESTAMP),
            u.membership_expiry_date,
            COALESCE(u.created_at, CURRENT_TIMESTAMP),
            COALESCE(u.updated_at, CURRENT_TIMESTAMP)
        FROM users u
        WHERE COALESCE(u.is_member, TRUE) = TRUE
    """)

    op.execute("""
        INSERT INTO membership_cards (
            membership_id, card_role, state, holder_name, holder_email, created_at, updated_at
        )
        SELECT
            m.id,
            'primary',
            'pending_assignment',
            u.name,
            u.email,
            CURRENT_TIMESTAMP,
            CURRENT_TIMESTAMP
        FROM memberships m
        JOIN users u ON u.id = m.owner_user_id
    """)

    op.execute("""
        INSERT INTO membership_cards (
            membership_id, card_role, state, holder_name, holder_email, created_at, updated_at
        )
        SELECT
            m.id,
            'additional',
            'pending_assignment',
            NULLIF(u.spouse_card_name, ''),
            NULLIF(u.spouse_card_email, ''),
            CURRENT_TIMESTAMP,
            CURRENT_TIMESTAMP
        FROM memberships m
        JOIN users u ON u.id = m.owner_user_id
        WHERE COALESCE(u.has_spouse_card, FALSE) = TRUE
    """)


def downgrade():
    op.drop_index('ix_membership_renewals_recorded_by_user_id', table_name='membership_renewals')
    op.drop_index('ix_membership_renewals_valid_until', table_name='membership_renewals')
    op.drop_index('ix_membership_renewals_membership_id', table_name='membership_renewals')
    op.drop_table('membership_renewals')

    op.drop_index('ix_membership_cards_linked_user_id', table_name='membership_cards')
    op.drop_index('ix_membership_cards_holder_email', table_name='membership_cards')
    op.drop_index('ix_membership_cards_state', table_name='membership_cards')
    op.drop_index('ix_membership_cards_membership_id', table_name='membership_cards')
    op.drop_table('membership_cards')

    op.drop_index('ix_memberships_valid_until', table_name='memberships')
    op.drop_index('ix_memberships_state', table_name='memberships')
    op.drop_table('memberships')
