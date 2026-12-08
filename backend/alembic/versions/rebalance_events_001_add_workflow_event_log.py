"""Persist the ordered rebalance workflow event log."""

import sqlalchemy as sa
from alembic import op

revision = "rebalance_events_001"
down_revision = "swing_playbooks_001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "auto_rebalance_workflow_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("workflow_id", sa.Integer(), sa.ForeignKey("auto_rebalance_workflows.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.String(48), nullable=False),
        sa.Column("stage", sa.String(48)),
        sa.Column("observation_id", sa.String(36)),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.UniqueConstraint("workflow_id", "observation_id", name="uq_auto_rebalance_event_observation"),
    )
    op.create_index("ix_auto_rebalance_events_workflow_time", "auto_rebalance_workflow_events", ["workflow_id", "recorded_at", "id"])


def downgrade() -> None:
    op.drop_table("auto_rebalance_workflow_events")
