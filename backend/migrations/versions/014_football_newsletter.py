"""Add football_scraped_data table for football scores and Facebook match reports."""
from alembic import op
import sqlalchemy as sa

revision = '014_football_newsletter'
down_revision = '013_newsletter_batches_stats'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if not sa.inspect(bind).has_table('football_scraped_data'):
        op.create_table(
            'football_scraped_data',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('teams_data', sa.Text(), nullable=True),
            sa.Column('facebook_posts_data', sa.Text(), nullable=True),
            sa.Column('last_updated', sa.DateTime(), nullable=True),
            sa.Column('last_scrape_success', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('scrape_error_message', sa.Text(), nullable=True),
            sa.Column('refresh_requested_at', sa.DateTime(), nullable=True),
        )


def downgrade():
    bind = op.get_bind()
    if sa.inspect(bind).has_table('football_scraped_data'):
        op.drop_table('football_scraped_data')
