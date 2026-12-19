"""Rank saved holdings and compare each portfolio with its local market session."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
import math
from typing import NamedTuple

from sqlalchemy import select

from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from app.domains.zerodha.portfolio import kite_holding_values, kite_holdings_totals
from app.shared.portfolio_summary import daily_return_percent

from .benchmarks import INDICES, SESSION_LIMIT, read_index_history, session_closes
from .company_names import read_india_company_names
from .market_sessions import indmoney_capture_session, latest_started_session, session_open
from .schemas import DashboardMover, DashboardMovers, DashboardPerformanceResponse, DashboardSessionPerformance, Market
from .us_portfolio_estimate import estimate_us_portfolio

MAX_QUOTE_AGE = timedelta(minutes=20).total_seconds()


def number(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


class PortfolioObservation(NamedTuple):
    captured_at: datetime
    holdings_count: int
    market_session_date: date | None
    market_value: float | None
    day_pnl: float | None
    reported_percent: float | None


class PortfolioReturn(NamedTuple):
    captured_at: datetime
    percent: float
    day_pnl: float | None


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


async def holding_movers(rows, market: Market, captured_at, *, partial=False):
    gainers, losers, missing = rank_movers(rows, market)
    names = await read_india_company_names({row.isin for row in gainers + losers if row.isin}) if market == "india" else {}

    def display(row):
        return DashboardMover(
            symbol=row.symbol, name=names.get(row.isin, row.name), exchange=row.exchange, change_pct=row.change,
        )

    return DashboardMovers(
        captured_at=captured_at,
        gainers=[display(row) for row in gainers],
        losers=[display(row) for row in losers],
        missing_changes=missing,
        partial_holdings=partial,
    )


async def saved_movers(snapshot, market: Market):
    if snapshot is None:
        return None
    rows = snapshot.holdings or []
    partial = len(rows) != snapshot.holdings_count
    if market == "us":
        rows = [{**row, "market_change_percent": None} for row in rows if isinstance(row, dict)]
        partial = partial or snapshot.parse_status != "parsed" or snapshot.reported_holdings_count not in (None, len(rows))
    return await holding_movers(rows, market, snapshot.captured_at, partial=partial)


def portfolio_returns(
    rows: list[PortfolioObservation], market: Market, closes: dict[date, datetime]
) -> dict[date, PortfolioReturn]:
    result: dict[date, PortfolioReturn] = {}
    for stamp, count, day, value, delta, reported_pct in rows:
        stamp = stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)
        if day is None:
            day = (
                latest_started_session(market, stamp, closes) if market == "india"
                else indmoney_capture_session(stamp)
            )
        if day not in closes or day in result or session_open(market, day, closes[day]) > stamp:
            continue
        value, delta, reported_pct = number(value), number(delta), number(reported_pct)
        if count <= 0 and (market == "india" or not value or value <= 0):
            continue
        pct = daily_return_percent(value, delta, reported_pct if market == "us" else None)
        if pct is not None:
            result[day] = PortfolioReturn(stamp, pct, delta)
    return result


def build_sessions(market, closes, portfolio, history, *, us_estimate=None):
    sessions = []
    for index, day in enumerate(sorted(closes, reverse=True)[:SESSION_LIMIT]):
        estimate = us_estimate if index == 0 else None
        saved = portfolio.get(day)
        stamp = saved.captured_at if saved else None
        intraday = stamp is not None and stamp < closes[day]
        quotes = {}
        for benchmark in INDICES[market]:
            if intraday:
                captured = stamp.timestamp()
                bars = history.intraday.get(benchmark.key, {}).get(day, [])
                quote = next((change for end, change in reversed(bars)
                              if 0 <= captured - end <= MAX_QUOTE_AGE), None)
            else:
                quote = history.returns.get(benchmark.key, {}).get(day)
            if quote is not None:
                quotes[benchmark.key] = quote
        sessions.append(DashboardSessionPerformance(
            day=day, basis="intraday" if intraday else "close",
            portfolio_pct=saved.percent if saved else None,
            portfolio_day_pnl=saved.day_pnl if saved else None,
            portfolio_captured_at=stamp if estimate is None else None, benchmarks=quotes,
            us_estimate=estimate,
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
        columns += (model.parse_status, model.reported_holdings_count, model.raw_text, model.id)
    snapshot = (await db.execute(
        select(*columns).where(owned, before_now).order_by(*newest_first).limit(1)
    )).first()

    values = (model.holdings,) if india else (model.current_value, model.day_return_value, model.day_return_percent)
    query = (
        select(model.captured_at, model.holdings_count, model.market_session_date, *values)
        .where(owned, before_now, model.captured_at >= now - timedelta(days=65))
        .order_by(*newest_first)
        .limit(240)
    )
    rows = (await db.execute(query)).all()
    if not india:
        return snapshot, [PortfolioObservation(*row) for row in rows]
    observations = []
    for stamp, count, day, holdings in rows:
        kite = kite_holdings_totals(holdings, count)
        observations.append(PortfolioObservation(
            stamp, count, day, kite["market_value"], kite["day_change_value"], None
        ))
    return snapshot, observations


async def load_performance(db, owner: int, market: Market, *, saved_only: bool = False) -> DashboardPerformanceResponse:
    now = datetime.now(UTC)
    (snapshot, rows), (history, status) = await asyncio.gather(
        load_saved_data(db, owner, market, now), read_index_history(market, saved_only=saved_only),
    )
    closes = history.sessions.copy()
    last_known = max(closes, default=date.min)
    closes.update({
        day: end for day, end in session_closes(market, now, include_open=True).items() if day > last_known
    })
    closes = {day: end for day, end in closes.items() if session_open(market, day, end) <= now}
    # US pasted returns have no reliable price-session basis; only verified price pairs may supply them.
    portfolio = portfolio_returns(rows, market, closes) if market == "india" else {}
    estimate = None
    if market == "us" and closes and snapshot is not None:
        day = max(closes)
        marked = await estimate_us_portfolio(owner, snapshot, day, now) if now < closes[day] else None
        if marked is not None:
            broker = portfolio.get(day)
            prices_at = marked.estimate.first_price_at
            if marked.day_percent is not None and prices_at is not None and (
                broker is None or prices_at > broker.captured_at
            ):
                portfolio[day] = PortfolioReturn(prices_at, marked.day_percent, marked.day_pnl)
                estimate = marked.estimate
            elif broker is None:
                estimate = marked.estimate
    return DashboardPerformanceResponse(
        market=market, movers=await saved_movers(snapshot, market),
        sessions=build_sessions(market, closes, portfolio, history, us_estimate=estimate), benchmark_status=status,
    )
