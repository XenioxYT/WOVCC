"""Add spouse card holder name and email fields

Revision ID: 005_spouse_card_fields
Revises: 042c678f0d72
Create Date: 2026-02-17
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '005_spouse_card_fields'
down_revision: Union[str, None] = '042c678f0d72'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('users', sa.Column('spouse_card_name', sa.String(length=255), nullable=True))
    op.add_column('users', sa.Column('spouse_card_email', sa.String(length=255), nullable=True))
    op.add_column('pending_registrations', sa.Column('spouse_card_name', sa.String(length=255), nullable=True))
    op.add_column('pending_registrations', sa.Column('spouse_card_email', sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column('pending_registrations', 'spouse_card_email')
    op.drop_column('pending_registrations', 'spouse_card_name')
    op.drop_column('users', 'spouse_card_email')
    op.drop_column('users', 'spouse_card_name')
