from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Index, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base


class PortfolioTrade(Base):
    __tablename__ = "portfolio_trades"
    __table_args__ = (
        Index("ix_portfolio_trades_owner_listing", "user_id", "market", "symbol"),
        Index("ix_portfolio_trades_owner_isin", "user_id", "market", "isin"),
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    market: Mapped[str] = mapped_column(String(5), primary_key=True)
    trade_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(64))
    exchange: Mapped[str] = mapped_column(String(12))
    isin: Mapped[str | None] = mapped_column(String(12))
    trade_date: Mapped[date] = mapped_column(Date)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[Decimal] = mapped_column(Numeric(28, 12))
    price: Mapped[Decimal] = mapped_column(Numeric(28, 12))
    broker_order_id: Mapped[str | None] = mapped_column(String(128))
