"""Rank saved holdings and compare each portfolio with its local market session."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
import math

from sqlalchemy import select

from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from app.domains.zerodha.portfolio import kite_holding_values, kite_holdings_totals

from .benchmarks import INDICES, MARKET_ZONES, SESSION_LIMIT, read_index_history, session_closes
from .company_names import read_india_company_names
from .schemas import DashboardMover, DashboardMovers, DashboardPerformanceResponse, DashboardSessionPerformance, Market

MORNING_OPEN = {"india": time(9, 15), "us": time(9, 30)}
MAX_QUOTE_AGE = timedelta(minutes=20).total_seconds()


def number(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def pct_from_delta(value, delta):
    if value is None or delta is None or value <= 0 or value - delta <= 0:
        return None
    return number(100 * delta / (value - delta))


@dataclass(frozen=True)
class HoldingMove:
    symbol: str
    name: str
    isin: str
    exchange: str
    change: float | None
    exposure: float

    @property
    def priority(self):
        return (self.change is not None, self.exposure, self.exchange == "NSE")


def rank_movers(rows: list[dict], market: Market):
    india = market == "india"
    distinct = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_symbol = str(row.get("tradingsymbol" if india else "symbol") or "").strip().upper()
        prefix, sep, ticker = raw_symbol.partition(":")
        symbol = ticker if sep else prefix
        if not symbol:
            continue
        quantity = number(row.get("quantity"))
        exposure = number(row.get("market_value" if india else "current_value")) or 0
        unsettled = number(row.get("t1_quantity")) if india else None
        if india:
            kite_value = kite_holding_values(row)["market_value"]
            if kite_value is not None:
                exposure = kite_value
        if quantity is not None and quantity <= 0 and not (unsettled and unsettled > 0):
            continue
        if quantity is None and exposure <= 0 and not (unsettled and unsettled > 0):
            continue
        exchange = str(row.get("exchange") or (prefix if sep else "")).upper()
        isin = str(row.get("isin") or "").upper() if india else ""
        change = number(row.get("day_change_percentage" if india else "market_change_percent"))
        if change is None and india:
            last, close = number(row.get("last_price")), number(row.get("close_price"))
            if last is not None and last > 0 and close is not None and close > 0:
                change = number(100 * (last / close - 1))
        name = str(row.get("company_name") or "").strip() or symbol
        move = HoldingMove(symbol, name, isin, exchange, change, exposure)
        key = (isin or (exchange, symbol)) if india else symbol
        if key not in distinct or move.priority > distinct[key].priority:
            distinct[key] = move

    gainers = sorted(
        (row for row in distinct.values() if row.change is not None and row.change > 0),
        key=lambda row: (-row.change, row.symbol, row.exchange),
    )[:5]
    losers = sorted(
        (row for row in distinct.values() if row.change is not None and row.change < 0),
        key=lambda row: (row.change, row.symbol, row.exchange),
    )[:5]
    return gainers, losers, sum(row.change is None for row in distinct.values())


async def saved_movers(snapshot, market: Market):
    if snapshot is None:
        return None
    rows = snapshot.holdings or []
    gainers, losers, missing = rank_movers(rows, market)
    names = await read_india_company_names({row.isin for row in gainers + losers if row.isin}) if market == "india" else {}

    def display(row):
        return DashboardMover(
            symbol=row.symbol, name=names.get(row.isin, row.name), exchange=row.exchange, change_pct=row.change,
        )

    return DashboardMovers(
        captured_at=snapshot.captured_at,
        gainers=[display(row) for row in gainers],
        losers=[display(row) for row in losers],
        missing_changes=missing,
        partial_holdings=len(rows) != snapshot.holdings_count or (
            market == "us" and (
                snapshot.parse_status != "parsed" or snapshot.reported_holdings_count not in (None, len(rows))
            )
        ),
    )


def portfolio_returns(rows, market: Market, closes: dict[date, datetime]):
    result = {}
    for stamp, count, value, delta, reported_pct in rows:
        stamp = stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)
        local = stamp.astimezone(MARKET_ZONES[market])
        day = local.date()
        if day not in closes or day in result or local.time() < MORNING_OPEN[market]:
            continue
        value, delta, reported_pct = number(value), number(delta), number(reported_pct)
        if count <= 0 and (market == "india" or not value or value <= 0):
            continue
        pct = pct_from_delta(value, delta)
        if market == "us" and reported_pct is not None:
            # Older pasted snapshots can contain a percentage with a lost sign.
            if delta is None or delta * reported_pct >= 0:
                pct = reported_pct
        if pct is not None:
            result[day] = (stamp, pct)
    return result


def build_sessions(market, closes, portfolio, history):
    sessions = []
    for day in sorted(closes, reverse=True)[:SESSION_LIMIT]:
        stamp, pct = portfolio.get(day, (None, None))
        intraday = stamp is not None and stamp < closes[day]
        quotes = {}
        for index in INDICES[market]:
            if intraday:
                captured = stamp.timestamp()
                bars = history.intraday.get(index.key, {}).get(day, [])
                quote = next((change for end, change in reversed(bars)
                              if 0 <= captured - end <= MAX_QUOTE_AGE), None)
            else:
                quote = history.returns.get(index.key, {}).get(day)
            if quote is not None:
                quotes[index.key] = quote
        sessions.append(DashboardSessionPerformance(
            day=day, basis="intraday" if intraday else "close",
            portfolio_pct=pct, portfolio_captured_at=stamp, benchmarks=quotes,
        ))
    return sessions


async def load_saved_data(db, owner: int, market: Market, now: datetime):
    india = market == "india"
    model = ZerodhaPortfolioSnapshot if india else IndMoneyUsPortfolioSnapshot
    owned = model.user_id == owner
    before_now = model.captured_at <= now
    newest_first = (model.captured_at.desc(), model.id.desc())
    columns = (model.captured_at, model.holdings, model.holdings_count)
    if not india:
        columns += (model.parse_status, model.reported_holdings_count)
    snapshot = (await db.execute(
        select(*columns).where(owned, before_now).order_by(*newest_first).limit(1)
    )).first()

    values = (model.holdings,) if india else (model.current_value, model.day_return_value, model.day_return_percent)
    query = (
        select(model.captured_at, model.holdings_count, *values)
        .where(owned, before_now, model.captured_at >= now - timedelta(days=65))
        .order_by(*newest_first)
        .limit(240)
    )
    rows = (await db.execute(query)).all()
    if not india:
        return snapshot, rows
    observations = []
    for stamp, count, holdings in rows:
        kite = kite_holdings_totals(holdings, count)
        observations.append((stamp, count, kite["market_value"], kite["day_change_value"], None))
    return snapshot, observations


async def load_performance(db, owner: int, market: Market) -> DashboardPerformanceResponse:
    now = datetime.now(UTC)
    (snapshot, rows), (history, status) = await asyncio.gather(
        load_saved_data(db, owner, market, now), read_index_history(market),
    )
    closes = history.sessions.copy()
    last_known = max(closes, default=date.min)
    closes.update({
        day: end for day, end in session_closes(market, now, include_open=True).items() if day > last_known
    })
    portfolio = portfolio_returns(rows, market, closes)
    return DashboardPerformanceResponse(
        market=market, movers=await saved_movers(snapshot, market),
        sessions=build_sessions(market, closes, portfolio, history), benchmark_status=status,
    )
