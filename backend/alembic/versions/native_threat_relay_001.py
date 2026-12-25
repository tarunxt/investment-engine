"""Add private request and publication receipts for the native Threat Analysis relay."""

import sqlalchemy as sa
from alembic import op

revision = "native_threat_relay_001"
down_revision = "protective_mail_test_001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "native_threat_requests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("market", sa.String(5), nullable=False),
        sa.Column("trigger", sa.String(10), nullable=False),
        sa.Column("request_key", sa.String(96), nullable=False),
        sa.Column("workflow_id", sa.Integer()),
        sa.Column("sequence", sa.Integer()),
        sa.Column("revision_id", sa.Integer()),
        sa.Column("capture_id", sa.Integer()),
        sa.Column("captured_at", sa.DateTime(timezone=True)),
        sa.Column("capture_digest", sa.String(64)),
        sa.Column("holdings_expected", sa.Integer()),
        sa.Column("roster", sa.JSON(), nullable=False),
        sa.Column("roster_digest", sa.String(64), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True)),
        sa.Column("lease", sa.String(36)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("detail", sa.String(240)),
        sa.Column("wake_attempts", sa.Integer(), nullable=False),
        sa.Column("wake_after", sa.DateTime(timezone=True)),
        sa.Column("wake_status", sa.String(16)),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("result_digest", sa.String(64)),
        sa.Column("result", sa.JSON()),
        sa.UniqueConstraint("user_id", "market", "request_key", name="uq_native_threat_request_scope"),
    )
    op.create_index("ix_native_threat_run", "native_threat_requests", ["user_id", "market", "workflow_id", "requested_at"])
    op.create_index("ix_native_threat_capture", "native_threat_requests", ["user_id", "market", "capture_id", "requested_at"])
    op.create_index("ix_native_threat_dispatch", "native_threat_requests", ["user_id", "status", "expires_at"])


def downgrade():
    op.drop_table("native_threat_requests")
