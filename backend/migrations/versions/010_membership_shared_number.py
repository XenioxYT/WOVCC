"""One shared membership number per membership.

Every physical card on a membership prints the same number. Previously each
card had its own (unique) number; members now enter the single membership
number once and every card on that membership is linked to their account.

Revision ID: 010_membership_shared_number
Revises: 009_membership_cards
Create Date: 2026-08-26
"""
from alembic import op
import sqlalchemy as sa


revision = '010_membership_shared_number'
down_revision = '009_membership_cards'
branch_labels = None
depends_on = None


def upgrade():
    # Canonical shared number lives on the membership.
    op.add_column('memberships', sa.Column('membership_number', sa.String(length=64), nullable=True))

    # Backfill from existing primary-card numbers (numbers were globally unique
    # under the old per-card model, so this cannot create duplicates).
    op.execute("""
        UPDATE memberships m
        SET membership_number = (
            SELECT c.card_number FROM membership_cards c
            WHERE c.membership_id = m.id
              AND c.card_role = 'primary'
              AND c.card_number IS NOT NULL
            ORDER BY c.id
            LIMIT 1
        )
        WHERE m.membership_number IS NULL
          AND EXISTS (
            SELECT 1 FROM membership_cards c
            WHERE c.membership_id = m.id
              AND c.card_role = 'primary'
              AND c.card_number IS NOT NULL
          )
    """)

    # Mirror the shared number onto every card that does not have one yet, so a
    # spouse/additional card prints the same number as the primary card.
    op.execute("""
        UPDATE membership_cards c
        SET card_number = m.membership_number
        FROM memberships m
        WHERE c.membership_id = m.id
          AND m.membership_number IS NOT NULL
          AND c.card_number IS NULL
    """)

    # Cards now share one number across a membership; the old per-card
    # uniqueness would reject the second card of the same membership.
    op.drop_constraint('uq_membership_cards_card_number', 'membership_cards', type_='unique')

    op.create_unique_constraint(
        'uq_memberships_membership_number',
        'memberships',
        ['membership_number'],
    )
    op.create_index('ix_memberships_membership_number', 'memberships', ['membership_number'])


def downgrade():
    op.drop_index('ix_memberships_membership_number', table_name='memberships')
    op.drop_constraint('uq_memberships_membership_number', 'memberships', type_='unique')

    # Recreate the old per-card uniqueness. Only valid if shared numbers were
    # resolved first; comment the surrogate rows to NULL if a downgrade is ever
    # needed after cards began sharing numbers.
    op.create_unique_constraint('uq_membership_cards_card_number', 'membership_cards', ['card_number'])

    op.drop_column('memberships', 'membership_number')