"""Owner-scoped full broker snapshots for interactive portfolio allocations."""

import asyncio
import json
import logging
import math
from datetime import timedelta, timezone, datetime, time
from time import monotonic
from uuid import uuid4
from zoneinfo import ZoneInfo

from redis.exceptions import RedisError
from sqlalchemy import column, func, select, true
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.orm import load_only

from app.domains.auth.models import ActivityLog
from app.domains.dashboard.models import DashboardPortfolioDailySnapshot
from app.domains.fx_rates.models import FxRate
from app.domains.fx_rates.service import USD_INR_BASE_CURRENCY, USD_INR_QUOTE_CURRENCY
from app.domains.indmoney_us.alpaca_quotes import read_verified_listings
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.jobs.rebalance_actions import normalize_action
from app.domains.runs.models import FinalActionableHistory, Run
from app.domains.runs.final_us_positions import resolve_listing
from app.domains.scorecards import storage
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from app.domains.zerodha.portfolio import kite_holding_values, kite_holdings_totals
from app.domains.zerodha.upstox_quote_guard import RELEASE, redis_client
from .distribution_cache import remembered
from .distribution_details import decode, details_due, details_fresh, details_key, registration_key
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


async def fx_history_for(db, owner, snapshot_date, market):
    if market == "india":
        return {}
    fx = DashboardPortfolioDailySnapshot
    zone = ZoneInfo("Asia/Kolkata")
    first = snapshot_date - timedelta(days=180)
    last = datetime.now(zone).date()
    query = (
        select(fx.snapshot_date, fx.usd_inr_rate)
        .where(fx.user_id == owner, fx.snapshot_date >= first, fx.snapshot_date <= last)
        .order_by(fx.snapshot_date.desc()).limit(180)
    )
    rates = {day.isoformat(): rate for day, rate in (await db.execute(query)).all()
             if finite(rate) is not None and rate > 0}
    # The daily portfolio job can be paused in recovery mode. Public verified
    # FX records are independent; use a same-calendar-day observation only.
    # Never use today's rate or carry a quote across missing historical dates.
    observations = (
        select(FxRate.source_as_of, FxRate.rate)
        .where(FxRate.base_currency == USD_INR_BASE_CURRENCY,
               FxRate.quote_currency == USD_INR_QUOTE_CURRENCY,
               FxRate.verified.is_(True),
               FxRate.source_as_of >= datetime.combine(first, time.min, zone),
               FxRate.source_as_of < datetime.combine(last + timedelta(days=1), time.min, zone),
               FxRate.source_as_of <= datetime.now(timezone.utc))
        .order_by(FxRate.source_as_of.desc(), FxRate.id.desc())
    )
    for at, rate in (await db.execute(observations)).all():
        day = (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).astimezone(zone).date()
        value = float(rate)
        if first <= day <= last and math.isfinite(value) and value > 0:
            rates.setdefault(day.isoformat(), value)
    return rates


async def dispatch_distribution(owner, market, snapshot_id, captured_at, token, *, details_only=False):
    """Queue after response; failure releases only this admission's lease."""
    from .tasks import collect_distribution_evidence
    key = cache_key(owner, market, snapshot_id, captured_at) + ":queued"
    try:
        await asyncio.to_thread(
            collect_distribution_evidence.apply_async,
            args=(owner, market, snapshot_id, captured_at),
            kwargs={"token": token, "details_only": details_only},
            queue="ai", expires=210, retry=False,
        )
    except Exception:
        log.exception("Dashboard distribution could not dispatch %s refresh", market)
        try:
            async with redis_client() as cache:
                await cache.eval(RELEASE, 1, key, token)
        except (RedisError, OSError, RuntimeError):
            log.warning("Dashboard distribution admission release failed")


async def read_distribution_cache(owner, market, snapshot_id, captured_at, rows, *,
                                  saved_only=False, background=None):
    """One snapshot-bound cached read, coalesced across tabs and requests."""
    key = cache_key(owner, market, snapshot_id, captured_at)
    facts, details, updated_at, state = {}, {}, None, "unavailable"
    token = None
    try:
        async with redis_client() as cache:
            raw, materialized = await cache.mget([key, details_key(key)])
            evidence_data = decode(raw)
            details = decode(materialized)
            if evidence_data:
                facts = evidence_data.get("facts", {})
                updated_at = evidence_data.get("updated_at")
                state = evidence_data.get("state", "unavailable")
            elif rows:
                zone = ZoneInfo("Asia/Kolkata" if market == "india" else "America/New_York")
                facts = await remembered(cache, owner, market, rows, datetime.now(zone).date())
            else:
                state = "ready"
            need_evidence = bool(rows) and not evidence_data
            need_details = not details_fresh(details)
            queued = bool(await cache.exists(key + ":queued")) if need_evidence or need_details else False
            if not saved_only:
                # Only accounts which actually use allocations get save-time warming.
                await cache.set(registration_key(owner, market), "1", ex=86400)
                if (need_evidence or details_due(details)) and not queued and background is not None:
                    candidate = uuid4().hex
                    if await cache.set(key + ":queued", candidate, ex=240, nx=True):
                        token = candidate
                        queued = True
                    else:
                        queued = True
            if need_evidence:
                state = "pending" if queued else "unavailable"
            details_state = "ready" if not need_details else "pending" if queued else "unavailable"
    except (RedisError, OSError, ValueError, TypeError, RuntimeError):
        log.warning("Dashboard %s distribution cache unavailable", market, exc_info=True)
        details_state = "unavailable"
    if token is not None:
        background.add_task(dispatch_distribution, owner, market, snapshot_id, captured_at, token)
    return facts, state, updated_at, details, details_state


async def load_distribution(db, owner, market, *, saved_only: bool = False, background=None):
    started = monotonic()
    model = MODELS[market]
    india = market == "india"
    fields = [model.id, model.captured_at, model.snapshot_date, model.holdings, model.holdings_count]
    fields.extend([model.available_margin] if india else
                  [model.wallet_balance, model.reported_holdings_count, model.parse_status,
                   model.invested_value, model.current_value])
    snap = await db.scalar(
        select(model).options(load_only(*fields))
        .where(model.user_id == owner)
        .order_by(model.captured_at.desc(), model.id.desc()).limit(1)
    )
    if snap is None:
        return {"market": market, "snapshot": None}
    rows = holdings(snap, market, owner)
    cash = snap.available_margin if india else snap.wallet_balance
    cash_at = snap.captured_at.isoformat() if cash is not None else None
    if cash is None:
        # Preserve the newest reported cash receipt without reading all 90 days
        # of holdings JSON. Cash is never inferred from an absent observation.
        cash_column = model.available_margin if india else model.wallet_balance
        latest_per_day = (select(model.snapshot_date, cash_column.label("cash"), model.captured_at.label("at"))
                          .where(model.user_id == owner).distinct(model.snapshot_date)
                          .order_by(model.snapshot_date.desc(), model.captured_at.desc(), model.id.desc()).limit(90).subquery())
        fallback = (await db.execute(select(latest_per_day.c.cash, latest_per_day.c.at)
                    .where(latest_per_day.c.cash.is_not(None))
                    .order_by(latest_per_day.c.snapshot_date.desc()).limit(1))).first()
        if fallback:
            cash, cash_at = fallback[0], fallback[1].isoformat()
    complete = len(rows) == snap.holdings_count and (
        india or snap.reported_holdings_count in (None, len(rows)) and snap.parse_status == "parsed"
    )
    try:
        async with asyncio.timeout(1):
            facts, state, updated_at, details, details_state = await read_distribution_cache(
                owner, market, snap.id, snap.captured_at.isoformat(), rows, saved_only=saved_only, background=background)
    except TimeoutError:
        log.warning("Dashboard %s cache read exceeded its 1s budget", market)
        facts, state, updated_at, details, details_state = {}, "unavailable", None, {}, "unavailable"
    actions, bfs = details.get("actions", {}), details.get("bfs", {})
    for row in rows:
        if india:
            row["bfs_signal"] = bfs.get(row["listing"])
        row["facts"] = facts.get(row["listing"], {})
        row["signal"] = actions.get(row["facts"].get("listing") or row["listing"])
    kite = kite_holdings_totals(snap.holdings, snap.holdings_count) if india else None
    log.info("Dashboard distribution %s fast read in %.0fms: evidence=%s details=%s", market,
             (monotonic() - started) * 1000, state, details_state)
    return dict(
        market=market, snapshot=snap.id, at=snap.captured_at.isoformat(),
        rows=rows, cash=cash, cash_at=cash_at, complete=complete,
        evidence_state=state, action_state=details.get("action_state", details_state),
        bfs_state=details.get("bfs_state", details_state),
        details_state=details_state, details_updated_at=details.get("updated_at"),
        history_state=details.get("history_state", details_state),
        enriched_at=updated_at, history=details.get("history", []), fx_history=details.get("fx_history", {}),
        reported_cost=kite["invested_value"] if kite is not None else snap.invested_value,
        reported_value=kite["market_value"] if kite is not None else snap.current_value,
    )


async def warm_saved_distribution(owner, market, snapshot_id, captured_at):
    """Post-commit precomputation for recent dashboard users; no provider calls."""
    key = cache_key(owner, market, snapshot_id, captured_at)
    try:
        async with asyncio.timeout(1):
            async with redis_client() as cache:
                if not await cache.exists(registration_key(owner, market)):
                    return
                if not details_due(decode(await cache.get(details_key(key)))):
                    return
                token = uuid4().hex
                if not await cache.set(key + ":queued", token, ex=240, nx=True):
                    return
        await dispatch_distribution(owner, market, snapshot_id, captured_at, token, details_only=True)
    except (RedisError, OSError, RuntimeError, TimeoutError):
        log.warning("Dashboard %s post-commit cache warming unavailable", market, exc_info=True)
