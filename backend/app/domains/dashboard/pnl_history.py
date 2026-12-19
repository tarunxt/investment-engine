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
from app.shared.portfolio_summary import daily_return_percent

from .market_sessions import INDIA, NEW_YORK, indmoney_capture_session, kite_capture_session
from .models import DashboardPnlBackfill, DashboardUsSessionEstimate
from .pnl_benchmarks import CATALOG, DEFAULT_INDICES, current_holidays, history_closes, plot_benchmarks
from .pnl_backfill_prices import exchange_pairs, missing_india_pairs, saved_closes
from .pnl_estimates import utc
from .pnl_replay import VALUE_HISTORY_VERSION, price_portfolio, snapshot_positions
from .pnl_schemas import IndexOption, PnlBenchmark, PnlDay, PnlHistory, Range
from .portfolio_performance import number


def range_start(end: date, period: Range) -> date:
    if period in {"7d", "30d"}:
        return end - timedelta(days=int(period[:-1]) - 1)
    months = {"3mo": 3, "6mo": 6, "1y": 12}[period]
    return end - relativedelta(months=months) + timedelta(days=1)


def broker_days(market, rows, closes):
    if market == "us":
        return {}  # INDmoney pasted returns do not identify the regular price session.
    result = {}
    for row in rows:
        captured = utc(row.captured_at)
        day = row.market_session_date
        if day is None:
            day = kite_capture_session(captured) if market == "india" else indmoney_capture_session(captured)
        if day not in closes or closes[day] > captured or day in result:
            continue
        if market == "india":
            totals = kite_holdings_totals(row.holdings, row.holdings_count)
            pnl = totals["day_change_value"]
            percent = daily_return_percent(totals["market_value"], pnl)
        else:
            if (row.parse_status == "unparsed" or row.reported_holdings_count not in (None, row.holdings_count)
                    or row.current_value is None):
                continue
            pnl = row.day_return_value
            percent = daily_return_percent(row.current_value, pnl, row.day_return_percent)
        if (pnl := number(pnl)) is not None:
            result[day] = pnl, percent
    return result


def broker_market_values(market, rows, closes):
    if market == "us":
        return {}  # Reconstruct regular-session values from holdings and verified closes.
    result = {}
    for row in rows:
        captured = utc(row.captured_at)
        day = row.market_session_date or (kite_capture_session(captured) if market == "india" else indmoney_capture_session(captured))
        if day not in closes or closes[day] > captured or day in result:
            continue
        if market == "india":
            value = kite_holdings_totals(row.holdings, row.holdings_count)["market_value"]
        elif row.parse_status != "unparsed" and row.reported_holdings_count in (None, row.holdings_count):
            value = row.current_value
        else:
            continue
        if (value := number(value)) is not None and value >= 0:
            result[day] = value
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
        fields += (model.holdings, model.day_return_value, model.day_return_percent, model.current_value, model.parse_status,
                   model.reported_holdings_count)
    query = select(*fields).where(model.user_id == owner).order_by(model.captured_at.desc(), model.id.desc())
    rows = (await db.execute(query.where(model.captured_at.between(earliest, now)))).all()
    actual = broker_days(market, rows, closes)
    if actual.keys() != closes.keys():
        before = (await db.execute(query.where(model.captured_at < earliest).limit(1))).first()
        if before:
            rows.append(before)
    return actual, rows


async def load_estimated_days(db, owner, closes, snapshots, now):
    if not closes or not snapshots:
        return {}
    model, snapshot = DashboardUsSessionEstimate, IndMoneyUsPortfolioSnapshot
    estimates = (await db.execute(select(model.session, model.snapshot_id, model.pnl, model.return_pct)
        .join(snapshot, snapshot.id == model.snapshot_id)
        .where(snapshot.user_id == owner, model.session.between(min(closes), max(closes)), model.observed_at <= now))).all()
    saved = {(row.session, row.snapshot_id): (row.pnl, row.return_pct) for row in estimates}
    result = {}
    for day, close in closes.items():
        selected = next((row for row in snapshots if utc(row.captured_at) <= close), None)
        if selected is not None and (mark := saved.get((day, selected.id))) is not None:
            result[day] = mark
    return result


def pnl_days(days, broker, estimated, reconstructed, values=None):
    points, observed = [], []
    growth, count = 1.0, 0
    values = values or {}
    for day in days:
        value, value_source = values.get(day, (None, None))
        mark = broker.get(day) or reconstructed.get(day) or estimated.get(day)
        if mark is None:
            points.append(PnlDay(day=day, market_value=value, value_source=value_source))
        else:
            pnl, percent = mark
            observed.append(pnl)
            cumulative_pct = None
            if percent is not None and percent >= -100 and number(growth * (1 + percent / 100)) is not None:
                growth *= 1 + percent / 100
                count += 1
                cumulative_pct = 100 * (growth - 1)
            source = "broker" if day in broker else "reconstructed" if day in reconstructed else "estimate"
            points.append(PnlDay(day=day, pnl=pnl, cumulative=round(fsum(observed), 2),
                                 source=source, return_pct=percent, cumulative_pct=cumulative_pct,
                                 market_value=value, value_source=value_source))
    return points, round(fsum(observed), 2) if observed else None, (100 * (growth - 1) if count else None), count


async def estimate_from_archive(db, market, missing, snapshots, prior, now):
    portfolios, equities = {}, {}
    for day, close in missing.items():
        if day not in prior:
            continue
        snapshot = next((row for row in snapshots if utc(row.captured_at) <= close), None)
        if snapshot is None:
            continue
        positions = snapshot_positions(market, snapshot)
        if not positions:
            continue
        portfolios[day] = {equity.listing: qty for equity, qty in positions}
        equities.update({equity.listing: equity for equity, _ in positions})
    if not portfolios:
        return {}
    prices = await saved_closes(db, market, equities, min(prior[day] for day in portfolios), max(portfolios), now)
    pairs = {}
    if market == "india":
        pairs = await exchange_pairs(db, missing_india_pairs(equities, portfolios, prior, prices), equities, now)
    marks = {}
    for day, positions in portfolios.items():
        if (value := price_portfolio(positions, prices, prior[day], day, official=pairs.get(day), include_value=True)) is not None:
            marks[day] = value["pnl"], value["return_pct"], value["market_value"]
    return marks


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
    holidays = ()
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
    backfill = await db.get(DashboardPnlBackfill, (owner, market))
    reconstructed = {}
    values = {day: (value, "broker") for day, value in broker_market_values(market, snapshots, closes).items()}
    stale = backfill is not None and backfill.result.get("value_history_version") != VALUE_HISTORY_VERSION
    if backfill and (not stale or backfill.result.get("value_history_version") == 2):
        for day in closes.keys() - values.keys():
            mark = backfill.marks.get(day.isoformat())
            if mark and (value := number(mark.get("market_value"))) is not None and value >= 0:
                values[day] = value, "reconstructed"
        for day in closes.keys() - broker.keys():
            mark = backfill.marks.get(day.isoformat())
            if mark and (pnl := number(mark.get("pnl"))) is not None:
                reconstructed[day] = pnl, number(mark.get("return_pct"))
        # As new market closes arrive, revalue the latest saved quantities from
        # the shared archive. This path makes no broker or market-data request.
        needed = {day: close for day, close in closes.items()
                  if day > backfill.end and (day not in values or (day not in broker and day not in estimated))}
        calendar = sorted(history_closes(market, now, holidays))
        prior = dict(zip(calendar[1:], calendar))
        archive = await estimate_from_archive(db, market, needed, snapshots, prior, now)
        for day, (pnl, pct, value) in archive.items():
            estimated.setdefault(day, (pnl, pct))
            values.setdefault(day, (value, "estimate"))
    days, total, percent, return_sessions = pnl_days(sorted(closes), broker, estimated, reconstructed, values)
    return PnlHistory(
        start=start, end=end, days=days, total=total, broker_sessions=len(broker),
        estimated_sessions=len((estimated.keys() | reconstructed.keys()) - broker.keys()), benchmarks=comparisons,
        total_return_pct=percent, return_sessions=return_sessions, backfilled_sessions=len(reconstructed),
        value_sessions=len(values),
        backfill_status="partial" if stale else backfill.status if backfill else None,
        backfill_message="Historical replay is being refreshed against the broker trade ledger." if stale else backfill.result.get("message") if backfill else None,
        backfill_start=backfill.start if backfill else None,
        backfill_end=backfill.end if backfill else None,
        options=[IndexOption(key=key, name=name, symbol=index.symbol.lstrip("^"))
                 for key, (name, index) in CATALOG[market].items()],
    )
