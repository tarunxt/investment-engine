"""Immutable portfolio risk checks, keyed by owner, holdings capture and decision window."""

from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base


class PortfolioRiskSnapshot(Base):
    __tablename__ = "portfolio_risk_snapshots"
    __table_args__ = (
        UniqueConstraint("user_id", "market", "session_date", "slot", name="uq_portfolio_risk_slot"),
        Index("ix_portfolio_risk_capture", "user_id", "market", "capture_key", "captured_at", "cutoff"),
    )

    version: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    market: Mapped[str] = mapped_column(String(5), nullable=False)
    capture_key: Mapped[str] = mapped_column(String(24), nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cutoff: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    slot: Mapped[str] = mapped_column(String(8), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
