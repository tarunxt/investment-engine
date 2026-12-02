"""Durable, public inputs to the India closing screener."""

from datetime import date, datetime

from sqlalchemy import Date, DateTime, Index, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base


class BottomFishingSessionInput(Base):
    __tablename__ = "bottom_fishing_session_inputs"
    __table_args__ = (Index("ix_bfs_session_input_latest", "session", "kind", "observed_at"),)

    session: Mapped[date] = mapped_column(Date, primary_key=True)
    kind: Mapped[str] = mapped_column(String(24), primary_key=True)
    revision: Mapped[str] = mapped_column(String(64), primary_key=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict] = mapped_column(JSON)


class BottomFishingIssuerInput(Base):
    __tablename__ = "bottom_fishing_issuer_inputs"
    __table_args__ = (Index("ix_bfs_issuer_input_latest", "isin", "observed_at"),)

    isin: Mapped[str] = mapped_column(String(12), primary_key=True)
    revision: Mapped[str] = mapped_column(String(64), primary_key=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict] = mapped_column(JSON)
