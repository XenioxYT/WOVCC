"""Add event lifecycle and optional Event structured-data fields.

Revision ID: 008_event_lifecycle_metadata
Revises: 007_pending_reg_address
Create Date: 2026-08-26
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '008_event_lifecycle_metadata'
down_revision: Union[str, None] = '007_pending_reg_address'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


EVENT_STATUS_CHECK = (
    "event_status IN ('scheduled', 'cancelled', 'postponed', "
    "'rescheduled', 'moved_online')"
)
ATTENDANCE_MODE_CHECK = "attendance_mode IN ('offline', 'online', 'mixed')"


def upgrade() -> None:
    op.add_column(
        'events',
        sa.Column('event_status', sa.String(length=32), nullable=True),
    )
    op.add_column(
        'events',
        sa.Column('status_note', sa.String(length=500), nullable=True),
    )
    op.add_column(
        'events',
        sa.Column('end_date', sa.DateTime(), nullable=True),
    )
    op.add_column(
        'events',
        sa.Column('end_time', sa.String(length=50), nullable=True),
    )
    op.add_column(
        'events',
        sa.Column('performer_name', sa.String(length=255), nullable=True),
    )
    op.add_column(
        'events',
        sa.Column('offer_price', sa.Numeric(precision=10, scale=2), nullable=True),
    )
    op.add_column(
        'events',
        sa.Column('offer_currency', sa.String(length=3), nullable=True),
    )
    op.add_column(
        'events',
        sa.Column('offer_url', sa.String(length=500), nullable=True),
    )
    op.add_column(
        'events',
        sa.Column('attendance_mode', sa.String(length=24), nullable=True),
    )
    op.add_column(
        'events',
        sa.Column('virtual_location_url', sa.String(length=500), nullable=True),
    )

    op.execute(
        sa.text(
            "UPDATE events SET event_status = 'scheduled' "
            "WHERE event_status IS NULL"
        )
    )
    op.execute(
        sa.text(
            "UPDATE events SET attendance_mode = 'offline' "
            "WHERE attendance_mode IS NULL"
        )
    )

    op.alter_column(
        'events',
        'event_status',
        existing_type=sa.String(length=32),
        nullable=False,
        server_default='scheduled',
    )
    op.alter_column(
        'events',
        'attendance_mode',
        existing_type=sa.String(length=24),
        nullable=False,
        server_default='offline',
    )

    op.create_check_constraint(
        'ck_events_event_status',
        'events',
        EVENT_STATUS_CHECK,
    )
    op.create_check_constraint(
        'ck_events_attendance_mode',
        'events',
        ATTENDANCE_MODE_CHECK,
    )
    op.create_check_constraint(
        'ck_events_offer_price_non_negative',
        'events',
        'offer_price IS NULL OR offer_price >= 0',
    )


def downgrade() -> None:
    op.drop_constraint('ck_events_offer_price_non_negative', 'events', type_='check')
    op.drop_constraint('ck_events_attendance_mode', 'events', type_='check')
    op.drop_constraint('ck_events_event_status', 'events', type_='check')
    op.drop_column('events', 'virtual_location_url')
    op.drop_column('events', 'attendance_mode')
    op.drop_column('events', 'offer_url')
    op.drop_column('events', 'offer_currency')
    op.drop_column('events', 'offer_price')
    op.drop_column('events', 'performer_name')
    op.drop_column('events', 'end_time')
    op.drop_column('events', 'end_date')
    op.drop_column('events', 'status_note')
    op.drop_column('events', 'event_status')
