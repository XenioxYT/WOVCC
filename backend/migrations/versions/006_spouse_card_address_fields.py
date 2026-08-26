"""Add spouse card holder address and phone fields

Revision ID: 006_spouse_card_address
Revises: 005_spouse_card_fields
Create Date: 2026-02-17
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '006_spouse_card_address'
down_revision: Union[str, None] = '005_spouse_card_fields'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Add address/phone fields to users table
    op.add_column('users', sa.Column('spouse_card_phone', sa.String(length=50), nullable=True))
    op.add_column('users', sa.Column('spouse_card_address_line1', sa.String(length=255), nullable=True))
    op.add_column('users', sa.Column('spouse_card_address_line2', sa.String(length=255), nullable=True))
    op.add_column('users', sa.Column('spouse_card_city', sa.String(length=100), nullable=True))
    op.add_column('users', sa.Column('spouse_card_postal_code', sa.String(length=50), nullable=True))
    op.add_column('users', sa.Column('spouse_card_country', sa.String(length=2), nullable=True))
    # Add address/phone fields to pending_registrations table
    op.add_column('pending_registrations', sa.Column('spouse_card_phone', sa.String(length=50), nullable=True))
    op.add_column('pending_registrations', sa.Column('spouse_card_address_line1', sa.String(length=255), nullable=True))
    op.add_column('pending_registrations', sa.Column('spouse_card_address_line2', sa.String(length=255), nullable=True))
    op.add_column('pending_registrations', sa.Column('spouse_card_city', sa.String(length=100), nullable=True))
    op.add_column('pending_registrations', sa.Column('spouse_card_postal_code', sa.String(length=50), nullable=True))
    op.add_column('pending_registrations', sa.Column('spouse_card_country', sa.String(length=2), nullable=True))


def downgrade() -> None:
    for col in ['spouse_card_country', 'spouse_card_postal_code', 'spouse_card_city',
                'spouse_card_address_line2', 'spouse_card_address_line1', 'spouse_card_phone']:
        op.drop_column('pending_registrations', col)
        op.drop_column('users', col)
