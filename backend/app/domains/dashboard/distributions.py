"""Owner-scoped full broker snapshots for interactive portfolio allocations."""

import asyncio
import json
import logging
import math
from datetime import timedelta
from typing import Literal

from redis.exceptions import RedisError
from sqlalchemy import column, func, select, true
from sqlalchemy.dialects.postgresql import JSON

from app.domains.dashboard.models import DashboardPortfolioDailySnapshot
from app.domains.indmoney_us.alpaca_quotes import read_verified_listings
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.runs.final_us_positions import resolve_listing
from app.domains.scorecards import storage
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from app.domains.zerodha.upstox_quote_guard import redis_client

Market = Literal["india", "us"]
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
        venue = raw.get("exchange") if india else venue if sep else "US"
        if not india:
            (venue, _), _, _ = resolve_listing((venue, symbol), registry)
        listing = f"{venue or market.upper()}:{symbol}"
        quantity, avg = finite(raw.get("quantity")), finite(raw.get("average_price"))
        cost = finite(raw.get("invested_value"))
        if cost is None and quantity is not None and avg is not None:
            cost = round(quantity * avg, 2)
        result.append(
            dict(
                listing=listing,
                symbol=symbol,
                isin=raw.get("isin"),
                name=raw.get("company_name") or symbol,
                cost=cost,
                value=finite(raw.get("market_value" if india else "current_value")),
            )
        )
    return result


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
    query = (
        select(
            key.label("listing"),
            fields["final"].astext,
            fields["action"].astext,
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
            stage.status == "completed",
            key.in_(listings),
        )
        .distinct(key)
        .order_by(key, stage.created_at.desc(), stage.id.desc())
    )
    result = {}
    for listing, score, action, status, stamp, record_id in (
        await db.execute(query)
    ).all():
        result[listing] = dict(
            action=action,
            score=finite(float(score)) if score is not None else None,
            status=status,
            as_of=stamp.isoformat(),
            revision=record_id,
        )
    return result


async def market_history(db, model, owner, india):
    cost = model.holdings_invested_value if india else model.invested_value
    value = model.holdings_market_value if india else model.current_value
    cash = model.available_margin if india else model.wallet_balance
    day = model.snapshot_date
    query = (
        select(day, model.captured_at, cost, value, cash)
        .where(model.user_id == owner)
        .distinct(day)
        .order_by(day.desc(), model.captured_at.desc(), model.id.desc())
        .limit(90)
    )
    return [
        dict(
            day=r[0].isoformat(), at=r[1].isoformat(), cost=r[2], value=r[3], cash=r[4]
        )
        for r in (await db.execute(query)).all()
    ]


def cache_key(owner, market, snapshot_id, captured_at):
    return f"distributions:v2:{owner}:{market}:{snapshot_id}:{captured_at}"


async def evidence(owner, market, snapshot_id, captured_at):
    from .tasks import collect_distribution_evidence

    key = cache_key(owner, market, snapshot_id, captured_at)
    try:
        async with redis_client() as cache:
            raw = await cache.get(key)
            if raw:
                data = json.loads(raw)
                return data["facts"], data["state"], data["updated_at"]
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
                    return {}, "unavailable", None
            return {}, "pending", None
    except (RedisError, OSError, ValueError, RuntimeError):
        log.warning("Dashboard classification cache unavailable")
        return {}, "unavailable", None


async def load_distribution(db, owner, market):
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
        await evidence(owner, market, snap.id, snap.captured_at.isoformat())
        if rows
        else ({}, "ready", None)
    )

    def action_key(row):
        return facts.get(row["listing"], {}).get("listing") or row["listing"]

    actions = await published_actions(db, owner, market, [action_key(r) for r in rows])
    for row in rows:
        row["facts"] = facts.get(row["listing"], {})
        row["signal"] = actions.get(action_key(row))
    return dict(
        market=market,
        snapshot=snap.id,
        at=snap.captured_at.isoformat(),
        rows=rows,
        cash=cash,
        cash_at=cash_at,
        complete=complete,
        evidence_state=state,
        enriched_at=updated_at,
        history=history,
        fx_history=fx_history,
        reported_cost=snap.holdings_invested_value if india else snap.invested_value,
        reported_value=snap.holdings_market_value if india else snap.current_value,
    )
