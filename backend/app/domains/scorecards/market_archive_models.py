"""Durable public market evidence, independent of owner-scoped run packets."""
from datetime import date, datetime

from sqlalchemy import BigInteger, Date, DateTime, Float, Index, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base


class MarketInstrumentIdentity(Base):
    __tablename__ = "market_instrument_identities"
    __table_args__ = (Index("ix_market_instrument_identity_lookup", "listing", "observed_at"),)

    version: Mapped[str] = mapped_column(String(64), primary_key=True)
    listing: Mapped[str] = mapped_column(String(80))
    security_identity: Mapped[str] = mapped_column(String(512))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSON)


class MarketDailyBar(Base):
    __tablename__ = "market_daily_bars"
    __table_args__ = (
        Index("ix_market_daily_bars_lookup", "market", "listing", "security_identity", "session", "known_at"),
    )

    version: Mapped[str] = mapped_column(String(64), primary_key=True)
    market: Mapped[str] = mapped_column(String(10))
    listing: Mapped[str] = mapped_column(String(80))
    security_identity: Mapped[str] = mapped_column(String(512))
    session: Mapped[date] = mapped_column(Date)
    close_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    known_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(Text)
    basis: Mapped[str] = mapped_column(String(48))
    feed: Mapped[str] = mapped_column(String(48))
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    volume: Mapped[int | None] = mapped_column(BigInteger)


class MarketActionWindow(Base):
    __tablename__ = "market_action_windows"
    __table_args__ = (
        Index("ix_market_action_windows_lookup", "security_identity", "start_day", "end_day", "observed_at"),
    )

    version: Mapped[str] = mapped_column(String(64), primary_key=True)
    security_identity: Mapped[str] = mapped_column(String(512))
    start_day: Mapped[date] = mapped_column(Date)
    end_day: Mapped[date] = mapped_column(Date)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(Text)
    actions: Mapped[list] = mapped_column(JSON)
