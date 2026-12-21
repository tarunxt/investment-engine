"""Persist the preparation time for acknowledged browser session renewal."""

import sqlalchemy as sa
from alembic import op

revision = "browser_session_refresh_001"
down_revision = "portfolio_risk_001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("auth_refresh_intents", sa.Column("browser_prepared_at", sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column("auth_refresh_intents", "browser_prepared_at")
