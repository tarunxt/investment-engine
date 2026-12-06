"""Record isolated Swing Playbooks settings and point-in-time analysis runs."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "swing_playbooks_001"
down_revision = "portfolio_market_session_001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "swing_playbooks_settings",
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("settings", postgresql.JSONB(), nullable=False),
    )
    op.create_table(
        "swing_playbooks_runs",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("stage", sa.String(24), nullable=False),
        sa.Column("cutoff", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("settings", postgresql.JSONB(), nullable=False),
        sa.Column("inputs", postgresql.JSONB()),
        sa.Column("result", postgresql.JSONB()),
        sa.Column("summary", postgresql.JSONB()),
        sa.Column("error", sa.String(240)),
        sa.CheckConstraint("status IN ('queued', 'running', 'completed', 'failed')", name="swing_playbooks_valid_status"),
    )
    op.create_index("ix_swing_playbooks_runs_owner_created", "swing_playbooks_runs", ["owner_id", "created_at", "id"])


def downgrade() -> None:
    op.drop_table("swing_playbooks_runs")
    op.drop_table("swing_playbooks_settings")
