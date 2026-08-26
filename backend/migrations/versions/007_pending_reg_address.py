"""Add main member address fields to pending_registrations

Revision ID: 007_pending_reg_address
Revises: 006_spouse_card_address
Create Date: 2026-02-17
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '007_pending_reg_address'
down_revision: Union[str, None] = '006_spouse_card_address'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('pending_registrations', sa.Column('phone', sa.String(length=50), nullable=True))
    op.add_column('pending_registrations', sa.Column('address_line1', sa.String(length=255), nullable=True))
    op.add_column('pending_registrations', sa.Column('address_line2', sa.String(length=255), nullable=True))
    op.add_column('pending_registrations', sa.Column('city', sa.String(length=100), nullable=True))
    op.add_column('pending_registrations', sa.Column('postal_code', sa.String(length=50), nullable=True))
    op.add_column('pending_registrations', sa.Column('country', sa.String(length=2), nullable=True))


def downgrade() -> None:
    op.drop_column('pending_registrations', 'country')
    op.drop_column('pending_registrations', 'postal_code')
    op.drop_column('pending_registrations', 'city')
    op.drop_column('pending_registrations', 'address_line2')
    op.drop_column('pending_registrations', 'address_line1')
    op.drop_column('pending_registrations', 'phone')
