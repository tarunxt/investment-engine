"""Record immutable forward outcomes and resumable outcome collection work."""
import sqlalchemy as sa
from alembic import op

revision = "technical_outcome_labels_001"
down_revision = "market_evidence_archive_001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "technical_outcome_batches",
        sa.Column("attempt_id", sa.Integer(), sa.ForeignKey("auto_rebalance_workflow_stages.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("next_check_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("lease_token", sa.String(32)),
        sa.Column("cursor", sa.Integer(), nullable=False),
        sa.Column("observations", sa.JSON(), nullable=False),
    )
    op.create_index("ix_technical_outcomes_due", "technical_outcome_batches", ["status", "next_check_at", "lease_until"])


def downgrade():
    op.drop_table("technical_outcome_batches")
