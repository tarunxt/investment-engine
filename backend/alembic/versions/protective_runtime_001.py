"""Independent owner-scoped protective level, incident and email ledger."""
import sqlalchemy as sa
from alembic import op

revision = "protective_runtime_001"
down_revision = "browser_session_refresh_001"
branch_labels = None
depends_on = None


def stamp(name, nullable=True):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def text(name, n, nullable=False):
    return sa.Column(name, sa.String(n), nullable=nullable)


def upgrade():
    op.create_table("protective_positions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        text("market", 5), text("listing", 100), text("identity", 255),
        text("lifecycle", 100), text("currency", 3), text("denomination", 100),
        text("capture_key", 64), stamp("captured_at", False), stamp("membership_until", False),
        stamp("closed_at"), sa.Column("breach_latched", sa.Boolean(), nullable=False), sa.Column("active_revision", sa.Integer(), nullable=False),
        stamp("last_checked_at"), stamp("last_observed_at"), text("last_trade_key", 128, True),
        text("last_price", 64, True), text("last_distance", 64, True), stamp("last_valid_until"),
        text("status", 40), text("check_reason", 300, True),
        sa.UniqueConstraint("user_id", "market", "listing", "identity", "lifecycle", name="uq_protective_lifecycle"))
    op.create_index("ix_protective_owner_market", "protective_positions", ["user_id", "market"])
    op.create_table("protective_level_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("position_id", sa.String(36), sa.ForeignKey("protective_positions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False), text("prior_id", 36, True), text("level", 64),
        stamp("effective_at", False), text("policy_revision", 128), sa.Column("evidence", sa.JSON(), nullable=False),
        sa.UniqueConstraint("position_id", "revision", name="uq_protective_level_revision"))
    op.create_table("protective_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("position_id", sa.String(36), sa.ForeignKey("protective_positions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("level_id", sa.String(36), sa.ForeignKey("protective_level_revisions.id"), nullable=False),
        text("track", 12), stamp("created_at", False), stamp("trigger_at", False),
        sa.Column("trigger", sa.JSON(), nullable=False), text("state", 24),
        stamp("acknowledged_at"), stamp("resolved_at"), text("resolution_reason", 300, True),
        stamp("updated_at", False))
    op.create_index("ix_protective_event_position_time", "protective_events", ["position_id", "created_at"])
    op.create_table("protective_event_updates",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("event_id", sa.String(36), sa.ForeignKey("protective_events.id", ondelete="CASCADE"), nullable=False),
        text("source_key", 128), text("kind", 32), stamp("created_at", False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.UniqueConstraint("event_id", "source_key", "kind", name="uq_protective_event_update"))
    op.create_table("protective_mail_outbox",
        sa.Column("event_id", sa.String(36), sa.ForeignKey("protective_events.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("message_id", sa.String(120), unique=True, nullable=False),
        text("state", 24), sa.Column("attempts", sa.Integer(), nullable=False), stamp("next_attempt_at", False),
        text("claim", 36, True), stamp("claim_until"), text("last_code", 80, True), stamp("accepted_at"))
    op.create_index("ix_protective_mail_due", "protective_mail_outbox", ["state", "next_attempt_at"])


def downgrade():
    # Application rollback should retain these tables. Downgrade only a disposable
    # DB or an explicitly backed-up, empty ledger; do not erase real incidents.
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM protective_positions LIMIT 1")).first():
        raise RuntimeError("Protective evidence exists; retain schema during application rollback")
    for name in ("protective_mail_outbox", "protective_event_updates", "protective_events",
                 "protective_level_revisions", "protective_positions"):
        op.drop_table(name)
