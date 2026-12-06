from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base

SNAPSHOT_JSON = JSON().with_variant(JSONB, "postgresql")


class SwingPlaybooksSettings(Base):
    __tablename__ = "swing_playbooks_settings"

    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    settings: Mapped[dict] = mapped_column(SNAPSHOT_JSON, nullable=False)


class SwingPlaybooksRun(Base):
    __tablename__ = "swing_playbooks_runs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'completed', 'failed')", name="swing_playbooks_valid_status"),
        Index("ix_swing_playbooks_runs_owner_created", "owner_id", "created_at", "id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    stage: Mapped[str] = mapped_column(String(24), nullable=False)
    cutoff: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    settings: Mapped[dict] = mapped_column(SNAPSHOT_JSON, nullable=False)
    inputs: Mapped[dict | None] = mapped_column(SNAPSHOT_JSON)
    result: Mapped[dict | None] = mapped_column(SNAPSHOT_JSON)
    summary: Mapped[dict | None] = mapped_column(SNAPSHOT_JSON)
    error: Mapped[str | None] = mapped_column(String(240))
