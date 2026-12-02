"""Add indexed and versioned public market evidence archives."""
import sqlalchemy as sa
from alembic import op

revision = "market_evidence_archive_001"
down_revision = "jobs_admission_dispatch_001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "market_instrument_identities",
        sa.Column("version", sa.String(64), primary_key=True),
        sa.Column("listing", sa.String(80), nullable=False),
        sa.Column("security_identity", sa.String(512), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.Text, nullable=False),
        sa.Column("details", sa.JSON, nullable=False),
    )
    op.create_index("ix_market_instrument_identity_lookup", "market_instrument_identities",
                    ["listing", "observed_at"])
    op.create_table(
        "market_daily_bars",
        sa.Column("version", sa.String(64), primary_key=True),
        sa.Column("market", sa.String(10), nullable=False),
        sa.Column("listing", sa.String(80), nullable=False),
        sa.Column("security_identity", sa.String(512), nullable=False),
        sa.Column("session", sa.Date, nullable=False),
        sa.Column("close_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("known_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("source", sa.Text, nullable=False),
        sa.Column("basis", sa.String(48), nullable=False),
        sa.Column("feed", sa.String(48), nullable=False),
        sa.Column("open", sa.Float, nullable=False),
        sa.Column("high", sa.Float, nullable=False),
        sa.Column("low", sa.Float, nullable=False),
        sa.Column("close", sa.Float, nullable=False),
        sa.Column("volume", sa.BigInteger),
    )
    op.create_index("ix_market_daily_bars_lookup", "market_daily_bars",
                    ["market", "listing", "security_identity", "session", "known_at"])
    op.create_table(
        "market_action_windows",
        sa.Column("version", sa.String(64), primary_key=True),
        sa.Column("security_identity", sa.String(512), nullable=False),
        sa.Column("start_day", sa.Date, nullable=False),
        sa.Column("end_day", sa.Date, nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.Text, nullable=False),
        sa.Column("actions", sa.JSON, nullable=False),
    )
    op.create_index("ix_market_action_windows_lookup", "market_action_windows",
                    ["security_identity", "start_day", "end_day", "observed_at"])


def downgrade():
    op.drop_table("market_action_windows")
    op.drop_table("market_daily_bars")
    op.drop_table("market_instrument_identities")
