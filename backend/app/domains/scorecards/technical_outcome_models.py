"""Resumable, independent labels for immutable Technical attempts."""

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base


class TechnicalOutcomeBatch(Base):
    __tablename__ = "technical_outcome_batches"
    __table_args__ = (Index("ix_technical_outcomes_due", "status", "next_check_at", "lease_until"),)

    attempt_id: Mapped[int] = mapped_column(ForeignKey("auto_rebalance_workflow_stages.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    next_check_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[str | None] = mapped_column(String(32))
    cursor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    observations: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
