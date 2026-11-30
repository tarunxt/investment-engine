"""Run the native Bottom Fishing scorecard against a strategy's frozen listing set."""
from datetime import datetime
import os
import logging
from collections import Counter
import time
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.domains.bottom_fishing import market, store
from app.domains.bottom_fishing.cloud_score import finish_screen
from app.domains.bottom_fishing.review import ManualReviewQuoteGuard, candle_cutoff
from app.domains.zerodha.upstox_quote_guard import redis_client
from app.domains.zerodha.upstox_quotes import configured_for, technical_instruments
from . import storage
from .board import read_board


def score_rows(stocks, state):
    by_listing = {row["symbol"]: row for row in state["rows"]}
    discovery = state.get("original_results", {})
    candidates = {"NSE:" + item["symbol"]: item for item in discovery.get("rows", []) if item.get("exchange") == "NSE"}
    from app.domains.bottom_fishing.discovery import undecided
    rows = []
    for stock in stocks:
        key = stock["listing"]
        row = by_listing.get(key, {})
        score = row.get("score")
        evidence = candidates.get(key, {})
        no_setup = (evidence.get("identity_matches") is True and "low" in evidence
                    and evidence.get("qualified") is False and not undecided(evidence, discovery.get("minimum", 5)))
        setup_state = "scored" if score is not None else "no_setup" if no_setup else "missing"
        reason = row.get("reason") or ("No qualifying support setup" if no_setup else "Missing verified support evidence")
        rows.append({"listing": key, "score": score, "coverage": "Complete" if score is not None or no_setup else "Unassessed",
                     "setup_state": setup_state, "output": {"Listing": key, "Score /100": score, "Reason": reason}, "points": row.get("points", {})})
    return rows


def assessment(rows):
    """A verified rejection is assessed, without inventing an eight-factor score."""
    scored = sum(row.get("score") is not None for row in rows)
    rejected = sum(row.get("score") is None and row.get("setup_state") == "no_setup" for row in rows)
    missing = len(rows) - scored - rejected
    reasons = Counter(row.get("output", {}).get("Reason") or "Missing verified support evidence"
                      for row in rows if row.get("score") is None and row.get("setup_state") != "no_setup")
    return {"scored": scored, "no_setup": rejected, "assessed": scored + rejected, "missing": missing,
            "status": "completed" if rows and not missing else "partial" if scored + rejected else "unassessed",
            "error": "; ".join(f"{reason} ({count} listings)" for reason, count in sorted(reasons.items()))}


async def start(db, user, revision_id, launch, background):
    from .router import owned, workflow
    w = await workflow(db, user.id, "india", launch.sequence)
    revision = await owned(db, user.id, "india", "revision", revision_id, lock=True, card="bottom")
    board = await read_board(db, user.id)
    if "bottom" not in board["enabled"] or board["version"] != launch.board_version:
        raise HTTPException(409, "Bottom Fishing is unavailable on this version of your scorecard board")
    if not configured_for(user.id, user.username):
        raise HTTPException(403, "Market data for Bottom Fishing is unavailable for this account")
    identity = f"bottom/workflow-{launch.sequence}"
    attempt = await storage.by_key(db, "attempt", identity, workflow_id=w.id, revision_id=revision_id)
    if not attempt:
        version, saved = await store.latest(db, user.id, store.CONFIG, {})
        settings = store.Settings.model_validate(saved).model_dump()
        settings["inputs"] = ["bottom"]
        attempt = await storage.append(db, w.id, "attempt", identity,
            {"card":"bottom", "settings":settings, "configuration_version":version}, revision_id=revision_id)
    if not attempt.result_json and attempt.data.get("lease_until",0) <= time.time():
        lease = uuid4().hex
        attempt.row.summary_json = {**attempt.data, "lease":lease, "lease_until":time.time()+300}
        background.add_task(execute, user.id, attempt.id, revision_id, lease)
    response = {"id":attempt.id, "run_id":None}
    await db.commit()
    return response


async def evaluate(owner, stocks, cutoff, settings):
    async with redis_client() as cache, httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
        stamp, calendar = candle_cutoff(cutoff, await market.calendar(client, cache, cutoff))
        master = await technical_instruments(client)
        requested = {s["listing"] for s in stocks} | {market.BENCH}
        instruments = {k:"NSE_EQ|" + master[k]["isin"] for k in requested
                       if k.startswith("NSE:") and master.get(k, {}).get("isin")}
        guard = ManualReviewQuoteGuard(cache, os.getenv("UPSTOX_LTP_OWNER_USER_ID") or owner, "bottom-cloud", [])
        report = {"complete": True, "rows": [{"symbol": s["listing"][4:], "exchange":"NSE"}
                                             for s in stocks if s["listing"] in instruments]}
        state = await finish_screen(client, cache, guard, instruments, settings, stamp, calendar, report, {})
    return state


async def execute(owner, attempt_id, revision_id, lease):
    import asyncio
    from app.infrastructure.database.session import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        attempt = await storage.lookup(db,owner,"india","attempt",attempt_id)
        revision = await storage.lookup(db,owner,"india","revision",revision_id,card="bottom")
        if not attempt or not revision or attempt.data.get("lease") != lease:
            return
        settings = attempt.data["settings"]
        stocks = revision.manifest["stocks"]
        cutoff = datetime.fromisoformat(revision.manifest["as_of"]).astimezone(market.INDIA)
    try:
        async with asyncio.timeout(240):
            state = await evaluate(owner, stocks, cutoff, settings)
        rows = score_rows(stocks, state)
        scored = sum(row["score"] is not None for row in rows)
        counts = assessment(rows)
        status = counts["status"]
        native = {"mode":"OG Strategy", "settings":settings,
                  "state":{k:state[k] for k in ("rows","scored_at","market_as_of","score_status") if k in state}}
        result = {"native_output":native, "rows":rows, "scored":scored, "as_of":state["market_as_of"]}
        result["assessment"] = counts
        if counts["error"]:
            result["error"] = counts["error"]

    except Exception as exc:
        logging.getLogger(__name__).exception("Bottom Fishing scorecard %s failed", attempt_id)
        status = "failed"
        result = {"rows":[], "scored":0, "error":f"Bottom Fishing market evidence could not be prepared ({type(exc).__name__})."}
    async with AsyncSessionLocal() as db:
        attempt = await storage.lookup(db,owner,"india","attempt",attempt_id,lock=True)
        if not attempt or attempt.data.get("lease") != lease or attempt.result_json:
            return
        attempt.row.status = status
        attempt.row.summary_json = {**attempt.data, "result":{**result, "id":attempt_id, "revision_id":revision_id,
            "card":"bottom", "jobs":0, "completed":0, "status":status}}
        await db.commit()
