"""Drop the physical-card apparatus; keep spouse-card data.

Owner decision (2026-08-26): the card-number machinery (membership_cards and
the shared membership_number column) is removed. The spouse/additional-card
entitlement is preserved: any membership that had an additional card row gets
users.has_spouse_card = TRUE before the rows are dropped.

Revision ID: 011_drop_membership_cards
Revises: 010_membership_shared_number
Create Date: 2026-08-26
"""
from alembic import op
import sqlalchemy as sa


revision = '011_drop_membership_cards'
down_revision = '010_membership_shared_number'
branch_labels = None
depends_on = None


def upgrade():
    # Preserve the spouse/additional-card entitlement before dropping rows.
    op.execute("""
        UPDATE users u
        SET has_spouse_card = TRUE
        WHERE EXISTS (
            SELECT 1
            FROM memberships m
            JOIN membership_cards c ON c.membership_id = m.id
            WHERE m.owner_user_id = u.id
              AND c.card_role = 'additional'
        )
    """)

    # The shared membership number column and its unique constraint/index.
    op.drop_index('ix_memberships_membership_number', table_name='memberships')
    op.drop_constraint('uq_memberships_membership_number', 'memberships', type_='unique')
    op.drop_column('memberships', 'membership_number')

    # The physical-card rows themselves (numbers, roles, states, holder info).
    op.drop_table('membership_cards')


def downgrade():
    # Recreate the canonical table shape from migration 009. Card rows cannot
    # be restored from data that was dropped; use a backup for that.
    op.add_column('memberships', sa.Column('membership_number', sa.String(length=64), nullable=True))
    op.create_unique_constraint('uq_memberships_membership_number', 'memberships', ['membership_number'])
    op.create_index('ix_memberships_membership_number', 'memberships', ['membership_number'])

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
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['linked_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['membership_id'], ['memberships.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_membership_cards_membership_id', 'membership_cards', ['membership_id'])
    op.create_index('ix_membership_cards_holder_email', 'membership_cards', ['holder_email'])
    op.create_index('ix_membership_cards_linked_user_id', 'membership_cards', ['linked_user_id'])
    op.create_index('ix_membership_cards_state', 'membership_cards', ['state'])