"""Verified report ingestion and snapshot-time share reconciliation."""
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.domains.dashboard.models import DashboardPnlBackfill

from .imports import MARKET_TIME, parse_tradebook
from .indmoney_workbook import parse_indmoney_workbook
from .models import PortfolioTrade
from .repository import save_fills
from .schemas import ImportResult, Market, TradeImport


async def import_verified_trades(db: AsyncSession, user_id: int, market: Market, body: TradeImport) -> ImportResult:
    if body.xlsx is not None:
        if market != "us":
            raise ValueError("Use the Zerodha equity Tradebook CSV for India")
        fills, ignored = parse_indmoney_workbook(body.xlsx), 0
    else:
        fills, ignored = parse_tradebook(body.csv or "", market)
    imported = await db.run_sync(save_fills, user_id, market, fills)
    if imported:
        await db.execute(update(DashboardPnlBackfill).where(
            DashboardPnlBackfill.user_id == user_id,
            DashboardPnlBackfill.market == market,
        ).values(status="partial", requested_at=datetime.now(UTC), result={
            "value_history_version": 0,
            "message": "Broker trade history changed; historical marks need replay.",
        }))
    return ImportResult(imported=imported, duplicates=len(fills) - imported, ignored=ignored)


def us_snapshot_trade_coverage(db: Session, user_id: int, holdings: list[dict], captured_at: datetime) -> tuple[int, list[str]]:
    """Reconcile the execution ledger as of the snapshot, not today's position."""
    cutoff = captured_at if captured_at.tzinfo else captured_at.replace(tzinfo=UTC)
    market_day = cutoff.astimezone(MARKET_TIME["us"]).date()
    quantities = {str(row["symbol"]).upper(): Decimal(str(row["quantity"]))
                  for row in holdings if row.get("quantity", 0) > 0}
    net = defaultdict(Decimal)
    for trade in db.scalars(select(PortfolioTrade).where(
        PortfolioTrade.user_id == user_id, PortfolioTrade.market == "us",
        PortfolioTrade.symbol.in_(quantities), PortfolioTrade.trade_date <= market_day,
    )):
        if trade.executed_at:
            at = trade.executed_at if trade.executed_at.tzinfo else trade.executed_at.replace(tzinfo=UTC)
            if at > cutoff:
                continue
        net[trade.symbol] += trade.quantity if trade.side == "BUY" else -trade.quantity
    # INDmoney's holdings screen rounds to eight decimal places.
    gaps = sorted(symbol for symbol, qty in quantities.items()
                  if abs(net[symbol] - qty) > Decimal("0.00000001"))
    return len(quantities), gaps
