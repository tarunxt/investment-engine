"""One-time report replay using an authenticated portfolio's stored broker records."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
import logging

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.portfolio_trades.models import PortfolioTrade
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from app.infrastructure.database.session import AsyncSessionLocal, async_engine

from .market_sessions import INDIA, indmoney_capture_session, kite_capture_session
from .models import DashboardPnlBackfill
from .pnl_backfill_prices import closing_histories, india_closing_pairs
from .pnl_benchmarks import history_closes
from .pnl_estimates import utc
from .pnl_history import broker_days, broker_market_values
from .pnl_replay import VALUE_HISTORY_VERSION, closing_pair, price_portfolio, replay_positions, snapshot_positions

log = logging.getLogger(__name__)
ABANDONED_AFTER = timedelta(minutes=10)


async def request_backfill(db, owner, market, start, end, now, *, automatic=False):
    closes = history_closes(market, now)
    if not closes or not min(closes) < start <= end <= max(closes) or (end - start).days > 366:
        raise ValueError("Choose a window of completed sessions in the last year")
    model = DashboardPnlBackfill
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
    await db.execute(insert(model).values(
        user_id=owner, market=market, start=start, end=end, requested_at=now, status="queued", marks={}, result={"value_history_version": VALUE_HISTORY_VERSION},
    ).on_conflict_do_nothing(index_elements=[model.user_id, model.market]))
    row = await db.scalar(select(model).where(model.user_id == owner, model.market == market).with_for_update())
    if utc(row.requested_at) == now:
        return True, row.status
    if row.status in {"queued", "running"} and now - utc(row.requested_at) < ABANDONED_AFTER:
        return False, row.status
    covers = row.start <= start and row.end >= end
    current = row.result.get("value_history_version") == VALUE_HISTORY_VERSION
    if covers and current and row.status == "complete":
        return False, row.status
    # A partial pass that made progress may continue; no-progress attempts
    # retain the existing cooldown to avoid hammering public price sources.
    progressing = row.status == "partial" and row.result.get("reconstructed", 0) > 0
    if automatic and covers and current and not progressing and now - utc(row.requested_at) < timedelta(minutes=30):
        return False, row.status
    if not current and row.result.get("value_history_version") != 2:
        row.marks = {}
    row.start, row.end, row.requested_at, row.status = start, end, now, "queued"
    row.result = {"value_history_version": VALUE_HISTORY_VERSION}
    return True, row.status


async def load_inputs(db, owner, market, start, end, now):
    model = ZerodhaPortfolioSnapshot if market == "india" else IndMoneyUsPortfolioSnapshot
    closes = history_closes(market, now)
    targets = [day for day in sorted(closes) if start <= day <= end]
    if not targets:
        raise ValueError("There are no completed trading sessions in this window")
    # Retain a preceding anchor so a gap right after the last broker snapshot can be replayed forward.
    earliest = closes[targets[0]] - timedelta(days=21)
    snapshots = (await db.scalars(select(model).where(
        model.user_id == owner, model.captured_at.between(earliest, now),
    ).order_by(model.captured_at.desc(), model.id.desc()))).all()
    anchors, unsettled = {}, {}
    for snapshot in snapshots:
        captured = utc(snapshot.captured_at)
        session = snapshot.market_session_date
        if session is None:
            session = kite_capture_session(captured) if market == "india" else indmoney_capture_session(captured)
        if session not in closes or session > end or session in anchors or captured < closes[session]:
            continue
        if (positions := snapshot_positions(market, snapshot)) is not None:
            anchors[session] = positions
            if market == "india" and captured.astimezone(INDIA).date() == session:
                unsettled[session] = snapshot_positions(market, snapshot, sold=True) or []
    if not anchors:
        raise ValueError("A complete saved closing broker snapshot is required")

    first = min(min(anchors), targets[0])
    days = [day for day in sorted(closes) if first <= day <= end]
    trade = PortfolioTrade
    trades = (await db.scalars(select(trade).where(
        trade.user_id == owner, trade.market == market, trade.trade_date.between(first, end),
    ))).all()
    if not trades:
        raise ValueError("Import the complete broker trade report for the selected dates")
    positions, equities = replay_positions(market, days, anchors, trades, unsettled=unsettled)
    previous = dict(zip(sorted(closes)[1:], sorted(closes)))
    return targets, positions, equities, previous, broker_days(market, snapshots, closes), broker_market_values(market, snapshots, closes)


async def calculate_backfill(owner, market, start, end, now, saved):
    async with AsyncSessionLocal() as db:
        targets, positions, equities, previous, broker, broker_values = await load_inputs(db, owner, market, start, end, now)
    covered = {day for day in targets
               if (day in broker and day in broker_values)
               or (day.isoformat() in saved and saved[day.isoformat()].get("market_value") is not None)}
    gaps = [day for day in targets if day not in covered]
    portfolios = {day: positions[day] for day in gaps if day in positions and day in previous}
    required = defaultdict(set)
    for day, holdings in portfolios.items():
        for key in holdings:
            required[key].update((previous[day], day))
    prices = await closing_histories(market, equities, required, now)
    pairs = await india_closing_pairs(equities, portfolios, previous, prices, now) if market == "india" else {}
    result, missing = {}, set()
    for day, holdings in portfolios.items():
        official = pairs.get(day, {})
        if (mark := price_portfolio(holdings, prices, previous[day], day, official=official, include_value=True)) is not None:
            result[day.isoformat()] = mark
        else:
            missing.update(equities[key].symbol for key in holdings
                           if key not in official and not closing_pair(key, prices, previous[day], day))
    unreconciled = [day for day in gaps if day not in portfolios]
    stats = {"value_history_version": VALUE_HISTORY_VERSION, "sessions": len(targets), "reconstructed": len(result), "covered": len(covered) + len(result),
             "unreconciled": len(unreconciled), "unreconciled_dates": [str(day) for day in unreconciled]}
    notes = []
    if unreconciled:
        dates = ", ".join(str(day) for day in unreconciled[:5])
        if len(unreconciled) > 5:
            dates += f" and {len(unreconciled) - 5} more"
        notes.append(f"Holdings could not be reconciled for {len(unreconciled)} sessions ({dates}).")
    if missing:
        labels = ", ".join(sorted(missing)[:8]) + (f" and {len(missing) - 8} more" if len(missing) > 8 else "")
        notes.append(f"Some closing prices are missing for {labels}.")
    if notes:
        stats["message"] = " ".join(notes)
    return result, stats


async def run_backfill(owner, market, requested_at):
    model = DashboardPnlBackfill
    match = (model.user_id == owner, model.market == market, model.requested_at == requested_at)
    try:
        async with AsyncSessionLocal.begin() as db:
            row = (await db.execute(update(model).where(*match, model.status == "queued")
                .values(status="running").returning(model.start, model.end, model.marks))).first()
        if row is None:
            return
        try:
            marks, stats = await calculate_backfill(owner, market, row.start, row.end, datetime.now(UTC), row.marks)
            status = "complete" if stats["covered"] == stats["sessions"] else "partial"
            values = {"status": status, "marks": row.marks | marks, "result": stats}
            log.info("Dashboard %s portfolio replay finished (%s)", market, stats)
        except ValueError as exc:
            log.info("Dashboard %s portfolio replay could not proceed: %s", market, exc)
            values = {"status": "failed", "result": {"message": str(exc), "value_history_version": VALUE_HISTORY_VERSION}}
        except Exception:
            log.exception("Dashboard %s portfolio replay failed", market)
            values = {"status": "failed", "result": {"message": "Historical data was temporarily unavailable.", "value_history_version": VALUE_HISTORY_VERSION}}
        async with AsyncSessionLocal.begin() as db:
            await db.execute(update(model).where(*match).values(**values))
    finally:
        await async_engine.dispose()
