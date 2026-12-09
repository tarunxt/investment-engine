"""Store historical portfolio replay and its per-session return evidence."""

from alembic import op
import sqlalchemy as sa

revision = "dashboard_pnl_backfill_001"
down_revision = "dashboard_us_pnl_001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("dashboard_us_session_estimates", sa.Column("return_pct", sa.Float()))
    op.create_table(
        "dashboard_pnl_backfills",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("market", sa.String(5), primary_key=True),
        sa.Column("start", sa.Date(), nullable=False),
        sa.Column("end", sa.Date(), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("marks", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("dashboard_pnl_backfills")
    op.drop_column("dashboard_us_session_estimates", "return_pct")
