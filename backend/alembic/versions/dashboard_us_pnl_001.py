"""Retain US market-close estimates independently of the live quote cache."""

from alembic import op
import sqlalchemy as sa

revision = "dashboard_us_pnl_001"
down_revision = "rebalance_events_001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dashboard_us_session_estimates",
        sa.Column("snapshot_id", sa.Integer(), sa.ForeignKey("indmoney_us_portfolio_snapshots.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("session", sa.Date(), primary_key=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("pnl", sa.Float(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("dashboard_us_session_estimates")
