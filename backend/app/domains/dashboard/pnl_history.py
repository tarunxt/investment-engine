"""Daywise holdings P&L for completed local-market sessions."""

from datetime import UTC, date, datetime, time, timedelta
from math import fsum

from dateutil.relativedelta import relativedelta
from redis.exceptions import RedisError
from sqlalchemy import select

from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from app.domains.zerodha.portfolio import kite_holdings_totals
from app.domains.zerodha.upstox_quote_guard import redis_client

from .market_sessions import INDIA, NEW_YORK, indmoney_capture_session, kite_capture_session
from .models import DashboardUsSessionEstimate
from .pnl_benchmarks import CATALOG, DEFAULT_INDICES, current_holidays, history_closes, plot_benchmarks
from .pnl_estimates import utc
from .pnl_schemas import IndexOption, PnlBenchmark, PnlDay, PnlHistory, Range
from .portfolio_performance import number


def range_start(end: date, period: Range) -> date:
    if period in {"7d", "30d"}:
        return end - timedelta(days=int(period[:-1]) - 1)
    months = {"3mo": 3, "6mo": 6, "1y": 12}[period]
    return end - relativedelta(months=months) + timedelta(days=1)


def broker_days(market, rows, closes):
    result = {}
    for row in rows:
        captured = utc(row.captured_at)
        day = row.market_session_date
        if day is None:
            day = kite_capture_session(captured) if market == "india" else indmoney_capture_session(captured)
        if day not in closes or closes[day] > captured or day in result:
            continue
        if market == "india":
            pnl = kite_holdings_totals(row.holdings, row.holdings_count)["day_change_value"]
        else:
            if (row.parse_status == "unparsed" or row.reported_holdings_count not in (None, row.holdings_count)
                    or row.current_value is None):
                continue
            pnl = row.day_return_value
        if (pnl := number(pnl)) is not None:
            result[day] = pnl
    return result


async def load_broker_days(db, owner, market, closes, now):
    if not closes:
        return {}, []
    model = ZerodhaPortfolioSnapshot if market == "india" else IndMoneyUsPortfolioSnapshot
    zone = INDIA if market == "india" else NEW_YORK
    earliest = datetime.combine(min(closes), time(), zone)
    fields = (model.id, model.captured_at, model.market_session_date, model.holdings_count)
    if market == "india":
        fields += (model.holdings,)
    else:
        fields += (model.day_return_value, model.current_value, model.parse_status, model.reported_holdings_count)
    query = select(*fields).where(model.user_id == owner).order_by(model.captured_at.desc(), model.id.desc())
    rows = (await db.execute(query.where(model.captured_at.between(earliest, now)))).all()
    actual = broker_days(market, rows, closes)
    if market == "us" and actual.keys() != closes.keys():
        before = (await db.execute(query.where(model.captured_at < earliest).limit(1))).first()
        if before:
            rows.append(before)
    return actual, rows


async def load_estimated_days(db, owner, closes, snapshots, now):
    if not closes or not snapshots:
        return {}
    model, snapshot = DashboardUsSessionEstimate, IndMoneyUsPortfolioSnapshot
    estimates = (await db.execute(select(model.session, model.snapshot_id, model.pnl)
        .join(snapshot, snapshot.id == model.snapshot_id)
        .where(snapshot.user_id == owner, model.session.between(min(closes), max(closes)), model.observed_at <= now))).all()
    saved = {(row.session, row.snapshot_id): row.pnl for row in estimates}
    result = {}
    for day, close in closes.items():
        selected = next((row for row in snapshots if utc(row.captured_at) <= close), None)
        if selected is not None and (pnl := number(saved.get((day, selected.id)))) is not None:
            result[day] = pnl
    return result


def pnl_days(days, broker, estimated):
    points, observed = [], []
    for day in days:
        pnl = broker.get(day, estimated.get(day))
        if pnl is None:
            points.append(PnlDay(day=day))
        else:
            observed.append(pnl)
            points.append(PnlDay(day=day, pnl=pnl, cumulative=round(fsum(observed), 2),
                                 source="broker" if day in broker else "estimate"))
    return points, round(fsum(observed), 2) if observed else None


def period_sessions(market, period, now, holidays=()):
    closes = history_closes(market, now, holidays)
    end = max(closes, default=now.astimezone(INDIA if market == "india" else NEW_YORK).date())
    start = range_start(end, period)
    previous = max((day for day in closes if day < start), default=None)
    return start, end, previous, {day: close for day, close in closes.items() if day >= start}


async def load_history(db, owner, market, period, indices):
    now = datetime.now(UTC)
    indices = DEFAULT_INDICES[market] if indices is None else indices
    start, end, previous, closes = period_sessions(market, period, now)
    comparisons = [PnlBenchmark(key=key, status="unavailable", points={}) for key in indices]
    try:
        async with redis_client() as cache:
            holidays = await current_holidays(cache, market, now)
            if holidays:
                start, end, previous, closes = period_sessions(market, period, now, holidays)
            ready = max(history_closes(market, now, holidays, delayed=True), default=None)
            comparisons = await plot_benchmarks(cache, market, indices, sorted(closes), previous, ready)
    except (RedisError, OSError, RuntimeError):
        # Broker history remains readable during a cache or queue outage.
        pass
    broker, snapshots = await load_broker_days(db, owner, market, closes, now)
    estimated = await load_estimated_days(db, owner, closes, snapshots, now) if market == "us" else {}
    days, total = pnl_days(sorted(closes), broker, estimated)
    return PnlHistory(
        start=start, end=end, days=days, total=total, broker_sessions=len(broker),
        estimated_sessions=len(estimated.keys() - broker.keys()), benchmarks=comparisons,
        options=[IndexOption(key=key, name=name, symbol=index.symbol.lstrip("^"))
                 for key, (name, index) in CATALOG[market].items()],
    )
