"""Separate time-bounded non-incident email test receipt."""
import sqlalchemy as sa
from alembic import op

revision = "protective_mail_test_001"
down_revision = "protective_runtime_001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("protective_mail_test_receipts",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("id", sa.String(36), unique=True, nullable=False),
        sa.Column("message_id", sa.String(120), unique=True, nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("enqueued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claim", sa.String(36)),
        sa.Column("claim_until", sa.DateTime(timezone=True)),
        sa.Column("last_code", sa.String(80)),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column("history", sa.JSON(), nullable=False))


def downgrade():
    op.drop_table("protective_mail_test_receipts")
