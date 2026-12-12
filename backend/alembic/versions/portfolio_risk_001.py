"""Persist advisory portfolio risk checks by owner and decision cutoff."""

from alembic import op
import sqlalchemy as sa

revision = "portfolio_risk_001"
down_revision = "dashboard_pnl_backfill_001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portfolio_risk_snapshots",
        sa.Column("version", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("market", sa.String(5), nullable=False),
        sa.Column("capture_key", sa.String(24), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cutoff", sa.DateTime(timezone=True), nullable=False),
        sa.Column("session_date", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("slot", sa.String(8), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("user_id", "market", "session_date", "slot", name="uq_portfolio_risk_slot"),
    )
    op.create_index("ix_portfolio_risk_capture", "portfolio_risk_snapshots",
                    ["user_id", "market", "capture_key", "captured_at", "cutoff"])


def downgrade():
    op.drop_index("ix_portfolio_risk_capture", table_name="portfolio_risk_snapshots")
    op.drop_table("portfolio_risk_snapshots")
