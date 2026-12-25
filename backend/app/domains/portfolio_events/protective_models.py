"""Independent technical review ledger. No broker order or paid-job dependency."""
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base


class ProtectivePosition(Base):
    __tablename__ = "protective_positions"
    __table_args__ = (
        UniqueConstraint("user_id", "market", "listing", "identity", "lifecycle", name="uq_protective_lifecycle"),
        Index("ix_protective_owner_market", "user_id", "market"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    market: Mapped[str] = mapped_column(String(5), nullable=False)
    listing: Mapped[str] = mapped_column(String(100), nullable=False)
    identity: Mapped[str] = mapped_column(String(255), nullable=False)
    lifecycle: Mapped[str] = mapped_column(String(100), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    denomination: Mapped[str] = mapped_column(String(100), nullable=False)
    capture_key: Mapped[str] = mapped_column(String(64), nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    membership_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    breach_latched: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_trade_key: Mapped[str | None] = mapped_column(String(128))
    last_price: Mapped[str | None] = mapped_column(String(64))
    last_distance: Mapped[str | None] = mapped_column(String(64))
    last_valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="Evidence Pending")
    check_reason: Mapped[str | None] = mapped_column(String(300))


class ProtectiveLevelRevision(Base):
    __tablename__ = "protective_level_revisions"
    __table_args__ = (UniqueConstraint("position_id", "revision", name="uq_protective_level_revision"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    position_id: Mapped[str] = mapped_column(ForeignKey("protective_positions.id", ondelete="CASCADE"), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    prior_id: Mapped[str | None] = mapped_column(String(36))
    level: Mapped[str] = mapped_column(String(64), nullable=False)
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    policy_revision: Mapped[str] = mapped_column(String(128), nullable=False)
    evidence: Mapped[dict] = mapped_column(JSON, nullable=False)


class ProtectiveEvent(Base):
    __tablename__ = "protective_events"
    __table_args__ = (Index("ix_protective_event_position_time", "position_id", "created_at"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    position_id: Mapped[str] = mapped_column(ForeignKey("protective_positions.id", ondelete="CASCADE"), nullable=False)
    level_id: Mapped[str] = mapped_column(ForeignKey("protective_level_revisions.id"), nullable=False)
    track: Mapped[str] = mapped_column(String(12), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    trigger_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    trigger: Mapped[dict] = mapped_column(JSON, nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_reason: Mapped[str | None] = mapped_column(String(300))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProtectiveEventUpdate(Base):
    __tablename__ = "protective_event_updates"
    __table_args__ = (UniqueConstraint("event_id", "source_key", "kind", name="uq_protective_event_update"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_id: Mapped[str] = mapped_column(ForeignKey("protective_events.id", ondelete="CASCADE"), nullable=False)
    source_key: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    evidence: Mapped[dict] = mapped_column(JSON, nullable=False)


class ProtectiveMail(Base):
    __tablename__ = "protective_mail_outbox"
    __table_args__ = (Index("ix_protective_mail_due", "state", "next_attempt_at"),)
    event_id: Mapped[str] = mapped_column(ForeignKey("protective_events.id", ondelete="CASCADE"), primary_key=True)
    message_id: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    claim: Mapped[str | None] = mapped_column(String(36))
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_code: Mapped[str | None] = mapped_column(String(80))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProtectiveMailTest(Base):
    """Single expressly authorized, time-bounded test, NOT an incident."""
    __tablename__ = "protective_mail_test_receipts"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    message_id: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    enqueued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    claim: Mapped[str | None] = mapped_column(String(36))
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_code: Mapped[str | None] = mapped_column(String(80))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    history: Mapped[list] = mapped_column(JSON, nullable=False)
