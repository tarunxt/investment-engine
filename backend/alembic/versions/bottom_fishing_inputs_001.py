"""Persist shared India Bottom Fishing close and issuer evidence."""

import sqlalchemy as sa
from alembic import op


revision = "bottom_fishing_inputs_001"
down_revision = "technical_outcome_labels_001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "bottom_fishing_session_inputs",
        sa.Column("session", sa.Date(), primary_key=True),
        sa.Column("kind", sa.String(24), primary_key=True),
        sa.Column("revision", sa.String(64), primary_key=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    op.create_index("ix_bfs_session_input_latest", "bottom_fishing_session_inputs",
                    ["session", "kind", "observed_at"])
    op.create_table(
        "bottom_fishing_issuer_inputs",
        sa.Column("isin", sa.String(12), primary_key=True),
        sa.Column("revision", sa.String(64), primary_key=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    op.create_index("ix_bfs_issuer_input_latest", "bottom_fishing_issuer_inputs", ["isin", "observed_at"])


def downgrade():
    op.drop_table("bottom_fishing_issuer_inputs")
    op.drop_table("bottom_fishing_session_inputs")
