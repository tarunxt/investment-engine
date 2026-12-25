"""Private native ChatGPT request and publication receipts."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base


class NativeThreatRequest(Base):
    __tablename__ = "native_threat_requests"
    __table_args__ = (
        UniqueConstraint("user_id", "market", "request_key", name="uq_native_threat_request_scope"),
        Index("ix_native_threat_run", "user_id", "market", "workflow_id", "requested_at"),
        Index("ix_native_threat_capture", "user_id", "market", "capture_id", "requested_at"),
        Index("ix_native_threat_dispatch", "user_id", "status", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    market: Mapped[str] = mapped_column(String(5))
    trigger: Mapped[str] = mapped_column(String(10))
    request_key: Mapped[str] = mapped_column(String(96))
    workflow_id: Mapped[int | None]
    sequence: Mapped[int | None]
    revision_id: Mapped[int | None]
    capture_id: Mapped[int | None]
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    capture_digest: Mapped[str | None] = mapped_column(String(64))
    holdings_expected: Mapped[int | None]
    roster: Mapped[list] = mapped_column(JSON)
    roster_digest: Mapped[str] = mapped_column(String(64))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(16))
    detail: Mapped[str | None] = mapped_column(String(240))
    wake_attempts: Mapped[int] = mapped_column(default=0)
    wake_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    wake_status: Mapped[str | None] = mapped_column(String(16))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result_digest: Mapped[str | None] = mapped_column(String(64))
    result: Mapped[dict | None] = mapped_column(JSON)
