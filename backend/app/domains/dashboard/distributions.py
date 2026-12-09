"""Owner-scoped full broker snapshots for interactive portfolio allocations."""

import asyncio
import json
import logging
import math
from datetime import timedelta, timezone, datetime
from zoneinfo import ZoneInfo

from redis.exceptions import RedisError
from sqlalchemy import column, func, select, true
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.exc import SQLAlchemyError

from app.domains.auth.models import ActivityLog
from app.domains.dashboard.models import DashboardPortfolioDailySnapshot
from app.domains.indmoney_us.alpaca_quotes import read_verified_listings
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.jobs.rebalance_actions import normalize_action
from app.domains.runs.models import FinalActionableHistory, Run
from app.domains.runs.final_us_positions import resolve_listing
from app.domains.scorecards import storage
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from app.domains.zerodha.portfolio import kite_holding_values, kite_holdings_totals
from app.domains.zerodha.upstox_quote_guard import redis_client
from .distribution_cache import remembered
from .schemas import Market

MODELS = {"india": ZerodhaPortfolioSnapshot, "us": IndMoneyUsPortfolioSnapshot}
log = logging.getLogger(__name__)


def finite(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def holdings(snapshot, market, owner):
    india = market == "india"
    registry = [] if india else read_verified_listings(owner)["listings"]
    result = []
    for raw in snapshot.holdings or []:
        raw = raw if isinstance(raw, dict) else {}
        symbol = str(raw.get("tradingsymbol" if india else "symbol") or "").upper()
        venue, sep, ticker = symbol.partition(":")
        symbol = ticker if sep else venue
        if india:
            venue = str(raw.get("exchange") or (venue if sep else "")).strip().upper()
        else:
            venue = venue if sep else "US"
            (venue, _), _, _ = resolve_listing((venue, symbol), registry)
        listing = f"{venue or market.upper()}:{symbol}"
        if india:
            kite = kite_holding_values(raw)
            cost, value = kite["invested_value"], kite["market_value"]
        else:
            quantity, avg = finite(raw.get("quantity")), finite(raw.get("average_price"))
            cost = finite(raw.get("invested_value"))
            if cost is None and quantity is not None and avg is not None:
                cost = round(quantity * avg, 2)
            value = finite(raw.get("current_value"))
        result.append(
            dict(
                listing=listing,
                symbol=symbol,
                isin=raw.get("isin"),
                name=raw.get("company_name") or symbol,
                cost=cost,
                value=value,
            )
        )
    return result


def merge_signal(result, listing, observation):
    current = result.get(listing)
    if current is None:
        result[listing] = observation
        return
    newer, older = sorted((current, observation), key=lambda r: datetime.fromisoformat(r["as_of"]), reverse=True)
    if not newer["action"]:
        candidates = [v for v in (newer.get("previous_tag"), older if older["action"] else older.get("previous_tag")) if v]
        if candidates:
            tag = max(candidates, key=lambda r: datetime.fromisoformat(r["as_of"]))
            newer["previous_tag"] = {key:tag[key] for key in ("action", "as_of", "revision", "source")}
    result[listing] = newer


async def published_actions(db, owner, market, listings):
    if not listings:
        return {}
    stage, workflow = storage.Stage, storage.Workflow
    rows = (
        func.json_array_elements(stage.summary_json["result"]["rows"])
        .table_valued(column("value", JSON))
        .lateral("items")
    )
    fields = rows.c.value
    key = fields["listing"].astext
    action = fields["action"].astext
    # PostgreSQL compares the actual bind positions for DISTINCT ON and ORDER BY.
    tagged = action.is_not(None)
    query = (
        select(
            key.label("listing"),
            fields["final"].astext,
            action,
            fields["status"].astext,
            stage.created_at,
            stage.id,
        )
        .select_from(stage)
        .join(workflow)
        .join(rows, true())
        .where(
            workflow.user_id == owner,
            workflow.portfolio == ("india" if market == "india" else "indmoney_us"),
            storage.of_kind("final"),
            stage.status.in_(("completed","partial","unassessed")),
            key.in_(listings),
        )
        .distinct(key, tagged)
        .order_by(key, tagged, stage.created_at.desc(), stage.id.desc())
    )
    result = {}
    for listing, score, action, status, stamp, record_id in (
        await db.execute(query)
    ).all():
        merge_signal(result, listing, dict(
            action=normalize_action(action),
            source="OGS Final",
            score=finite(float(score)) if score is not None else None,
            status=status,
            as_of=stamp.replace(tzinfo=timezone.utc).isoformat() if stamp.tzinfo is None else stamp.isoformat(),
            revision=record_id,
        ))
    # Older India and US workflows save their final actions in a separate ledger.
    # Resolve market-only records only when exactly one held listing matches.
    by_symbol = {}
    for listing in set(listings):
        by_symbol.setdefault(listing.partition(":")[2], []).append(listing)
    h = FinalActionableHistory
    venue = h.formula_inputs_json["stockExchange"].as_string()
    query = (
        select(h.stock_symbol, venue, h.score, h.action, h.covered_at, h.rebalance_run_id)
        .join(Run, Run.id == h.rebalance_run_id)
        .where(h.user_id == owner, Run.user_id == owner, h.market == market,
               h.stock_symbol.in_(by_symbol), h.coverage_status == "suggested",
               h.action.is_not(None), Run.status.in_(("completed","partial")))
        .distinct(h.stock_symbol, venue)
        .order_by(h.stock_symbol, venue, h.covered_at.desc(), h.id.desc())
    )
    for symbol, exchange, score, action, stamp, run_id in (await db.execute(query)).all():
        matches = by_symbol[symbol]
        if exchange:
            matches = [k for k in matches if k.split(":")[0] == exchange.upper()]
        tag = normalize_action(action)
        if not tag or len(matches) != 1:
            continue
        key = matches[0]
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        merge_signal(result, key, dict(action=tag, score=finite(score), source="Final actionable history",
                     status="Published", as_of=stamp.isoformat(), revision=run_id))
    return result


async def bottom_fishing_actions(db, owner):
    from app.domains.bottom_fishing.store import REVIEW, STAGE_OUTPUT

    # Stage-only runs and full reviews publish the same frozen Final Basket.
    state_json = func.cast(ActivityLog.details, JSON)["state"]
    query = (
        select(ActivityLog.id, ActivityLog.details)
        .where(ActivityLog.user_id == owner,
               ActivityLog.action.in_((REVIEW, STAGE_OUTPUT + "actionables")),
               state_json["status"].astext.in_(("completed", "partial")))
        .order_by(ActivityLog.id.desc()).limit(1)
    )
    receipt = (await db.execute(query)).first()
    if not receipt:
        return {}
    revision, details = receipt
    output = json.loads(details)
    state = output["state"]
    stamp = output.get("finished_at") or state.get("at")
    signals = {}
    for row in state.get("rows", []):
        symbol = row.get("symbol")
        if not symbol or not stamp:
            continue
        listing = symbol if ":" in symbol else "NSE:" + symbol
        reason = row.get("reason")
        signals[listing] = dict(action=reason, score=finite(row.get("score")),
                                source="BFS Final Basket", status=state["status"],
                                as_of=stamp, revision=revision)
    return signals


async def market_history(db, model, owner, india):
    columns = (model.holdings, model.holdings_count) if india else (model.invested_value, model.current_value)
    cash = model.available_margin if india else model.wallet_balance
    day = model.snapshot_date
    query = (
        select(day, model.captured_at, *columns, cash)
        .where(model.user_id == owner)
        .distinct(day)
        .order_by(day.desc(), model.captured_at.desc(), model.id.desc())
        .limit(90)
    )
    history = []
    for day, at, first, second, cash in (await db.execute(query)).all():
        if india:
            kite = kite_holdings_totals(first, second)
            cost, value = kite["invested_value"], kite["market_value"]
        else:
            cost, value = first, second
        history.append(dict(day=day.isoformat(), at=at.isoformat(), cost=cost, value=value, cash=cash))
    return history


def cache_key(owner, market, snapshot_id, captured_at):
    return f"distributions:v6:{owner}:{market}:{snapshot_id}:{captured_at}"


async def evidence(owner, market, snapshot_id, captured_at, rows, *, saved_only=False):
    from .tasks import collect_distribution_evidence

    key = cache_key(owner, market, snapshot_id, captured_at)
    try:
        async with redis_client() as cache:
            raw = await cache.get(key)
            if raw:
                data = json.loads(raw)
                return data["facts"], data["state"], data["updated_at"]
            zone = ZoneInfo("Asia/Kolkata" if market == "india" else "America/New_York")
            facts = await remembered(cache, owner, market, rows, datetime.now(zone).date())
            if saved_only:
                state = "pending" if await cache.exists(key + ":queued") else "unavailable"
                return facts, state, None
            if await cache.set(key + ":queued", "1", ex=240, nx=True):
                try:
                    await asyncio.to_thread(
                        collect_distribution_evidence.apply_async,
                        args=(owner, market, snapshot_id, captured_at),
                        queue="ai",
                        expires=210,
                    )
                except Exception:
                    await cache.delete(key + ":queued")
                    log.exception("Could not queue dashboard classification")
                    return facts, "unavailable", None
            return facts, "pending", None
    except (RedisError, OSError, ValueError, RuntimeError):
        log.warning("Dashboard classification cache unavailable")
        return {}, "unavailable", None


async def load_distribution(db, owner, market, *, saved_only: bool = False):
    model = MODELS[market]
    snap = await db.scalar(
        select(model)
        .where(model.user_id == owner)
        .order_by(model.captured_at.desc(), model.id.desc())
        .limit(1)
    )
    if snap is None:
        return {"market": market, "snapshot": None}
    india = market == "india"
    rows = holdings(snap, market, owner)
    history = await market_history(db, model, owner, india)
    cash_row = next((r for r in history if r["cash"] is not None), None)
    cash = snap.available_margin if india else snap.wallet_balance
    cash_at = snap.captured_at.isoformat() if cash is not None else None
    if cash is None and cash_row:
        cash, cash_at = cash_row["cash"], cash_row["at"]
    fx = DashboardPortfolioDailySnapshot
    fx_query = (
        select(fx.snapshot_date, fx.usd_inr_rate)
        .where(
            fx.user_id == owner,
            fx.snapshot_date >= snap.snapshot_date - timedelta(days=180),
        )
        .order_by(fx.snapshot_date.desc())
        .limit(180)
    )
    fx_history = (
        {
            d.isoformat(): rate
            for d, rate in (await db.execute(fx_query)).all()
            if rate and rate > 0
        }
        if not india
        else {}
    )
    complete = len(rows) == snap.holdings_count and (
        india
        or snap.reported_holdings_count in (None, len(rows))
        and snap.parse_status == "parsed"
    )
    facts, state, updated_at = (
        await evidence(owner, market, snap.id, snap.captured_at.isoformat(), rows, saved_only=saved_only)
        if rows
        else ({}, "ready", None)
    )

    def action_key(row):
        return facts.get(row["listing"], {}).get("listing") or row["listing"]

    actions = {}
    action_state = "ready"
    if rows:
        try:
            async with db.begin_nested():
                actions = await published_actions(db, owner, market, [action_key(r) for r in rows])
        except SQLAlchemyError:
            log.exception("Dashboard action history unavailable")
            action_state = "unavailable"
    bfs = {}
    bfs_state = "ready"
    if rows and india:
        try:
            async with db.begin_nested():
                bfs = await bottom_fishing_actions(db, owner)
        except SQLAlchemyError:
            log.exception("Dashboard BFS basket unavailable")
            bfs_state = "unavailable"
    for row in rows:
        if india:
            row["bfs_signal"] = bfs.get(row["listing"])
        row["facts"] = facts.get(row["listing"], {})
        row["signal"] = actions.get(action_key(row))
    kite = kite_holdings_totals(snap.holdings, snap.holdings_count) if india else None
    return dict(
        market=market,
        snapshot=snap.id,
        at=snap.captured_at.isoformat(),
        rows=rows,
        cash=cash,
        cash_at=cash_at,
        complete=complete,
        evidence_state=state,
        action_state=action_state,
        bfs_state=bfs_state,
        enriched_at=updated_at,
        history=history,
        fx_history=fx_history,
        reported_cost=kite["invested_value"] if kite is not None else snap.invested_value,
        reported_value=kite["market_value"] if kite is not None else snap.current_value,
    )
