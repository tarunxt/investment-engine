"""Run the native Bottom Fishing scorecard against a strategy's frozen listing set."""
from datetime import datetime, timezone
import asyncio
import os
import logging
from collections import Counter
from time import perf_counter

import httpx
from fastapi import HTTPException
from sqlalchemy import select

from app.domains.bottom_fishing import market, store
from app.domains.bottom_fishing.cloud_score import finish_screen
from app.domains.bottom_fishing.review import ManualReviewQuoteGuard, candle_cutoff
from app.domains.zerodha.upstox_quote_guard import redis_client
from app.domains.zerodha.upstox_quotes import equity_analysis_configured_for, technical_instruments
from . import bottom_metrics, bottom_rows, bottom_work, storage
from .board import read_board


def score_rows(stocks, state):
    by_listing = {row["symbol"]: row for row in state.get("rows", ())}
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
        if not key.startswith("NSE:"):
            setup_state, reason, code = "unsupported", "No verified NSE listing for this setup", "unsupported_venue"
        elif evidence.get("identity_matches") is False:
            setup_state, reason, code = "unresolved", evidence.get("evidence_reason") or "Listing identity could not be verified", "identity_unresolved"
        else:
            setup_state = row.get("setup_state") or setup_state
            code = row.get("reason_code") or ("no_support_setup" if no_setup else "evidence_missing")
        rows.append({"listing": key, "score": score, "setup_state": setup_state, "reason_code": code,
                     "output": {"Reason": reason}, "points": row.get("points", {}),
                     "evidence": {**evidence, **{k: v for k, v in row.items() if k not in {"score", "points"}}}})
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


async def start(db, user, revision_id, launch, background, portfolio="india"):
    started = perf_counter()
    from .router import owned, workflow
    w = await workflow(db, user.id, portfolio, launch.sequence)
    if w.status == "cancelled":
        raise HTTPException(409, "This workflow was cancelled")
    revision = await owned(db, user.id, portfolio, "revision", revision_id, lock=True, card="bottom")
    if revision.row.workflow_id != w.id:
        raise HTTPException(409, "The Bottom Fishing input belongs to a different workflow")
    board = await read_board(db, user.id, portfolio, legacy_us=portfolio == "indmoney_us")
    if "bottom" not in board["enabled"] or board["version"] != launch.board_version:
        raise HTTPException(409, "Bottom Fishing is unavailable on this version of your scorecard board")
    if portfolio == "india" and not equity_analysis_configured_for(user.id, user.username):
        raise HTTPException(403, "Market data for Bottom Fishing is unavailable for this account")
    identity = f"bottom/workflow-{launch.sequence}"
    attempt = await storage.by_key(db, "attempt", identity, workflow_id=w.id, revision_id=revision_id)
    new_attempt = not attempt
    if new_attempt:
        if portfolio == "india":
            version, settings = await store.read_settings(db, user.id)
            settings["inputs"] = ["bottom"]
            settings["setup_method_version"] = 2 if os.getenv("CREDX_BOTTOM_INDIA_SETUP_V2") == "1" else 1
            settings["setup_shadow"] = settings["setup_method_version"] == 1
        else:
            from .market_policy import shared_us
            from app.domains.bottom_fishing.strategy import WEIGHTS
            financial_version = 2 if os.getenv("CREDX_BOTTOM_US_FINANCIAL_V2") == "1" else 1
            version, settings = (2, {"shared_scorecard": True, "weights": dict(WEIGHTS),
                                     "financial_evidence_version": financial_version,
                                     "financial_shadow": financial_version == 1}) if shared_us("bottom") else (1, {})
        attempt = await storage.append(db, w.id, "attempt", identity,
            {"card":"bottom", "settings":settings, "configuration_version":version, "work_version":1,
             "input_count": len(bottom_rows.inputs(revision.manifest))}, revision_id=revision_id)
    attempt_id = attempt.id
    # The revision lock serializes launch, and the attempt lock serializes a worker claim.
    if attempt.data.get("work_version") != 1 and not attempt.result_json:
        attempt.row.summary_json = {**attempt.data, "work_version": 1,
                                    "input_count": len(bottom_rows.inputs(revision.manifest))}
    await db.commit()
    ready_ms = round((perf_counter() - started) * 1000) if new_attempt else None
    await bottom_work.dispatch(db, user.id, portfolio, attempt_id, first_table_ready_ms=ready_ms)
    return {"id":attempt_id, "run_id":None}


async def evaluate(owner, stocks, cutoff, settings):
    from app.infrastructure.database.session import AsyncSessionLocal

    if cutoff.date() < datetime.now(market.INDIA).date():
        settings = {**settings, "facts_cutoff": cutoff.isoformat()}
    async with redis_client() as cache, httpx.AsyncClient(
            timeout=8, follow_redirects=False, event_hooks=bottom_metrics.http_hooks()) as client:
        stamp, calendar = candle_cutoff(cutoff, await market.calendar(client, cache, cutoff, sessions=AsyncSessionLocal))
        master = await technical_instruments(client)
        comparisons = [{"symbol": stock["listing"][4:], "exchange": "NSE",
                        **({"isin": stock["isin"]} if stock.get("isin") else {})}
                       for stock in stocks if stock["listing"].startswith("NSE:")]
        expected = {"NSE:" + row["symbol"]: row.get("isin") for row in comparisons}
        instruments = {key: "NSE_EQ|" + master[key]["isin"] for key in expected.keys() | {market.BENCH}
                       if master.get(key, {}).get("isin") and expected.get(key) in (None, master[key]["isin"])}
        guard = ManualReviewQuoteGuard(cache, os.getenv("UPSTOX_LTP_OWNER_USER_ID") or owner, "bottom-cloud", [])
        report = {"complete": True, "rows": comparisons}
        state = await finish_screen(client, cache, guard, instruments, settings, stamp, calendar, report, {})
    return state


async def previous_result(db, owner, portfolio, attempt):
    parent_id = attempt.data.get("recovered_from")
    parent = await storage.lookup(db, owner, portfolio, "attempt", parent_id) if parent_id else None
    return parent.result_json if parent and parent.result_json else {}


def payload(attempt, rows, *, status, **fields):
    expected = attempt.data.get("input_count", len(rows))
    counts = {**assessment(rows), **bottom_rows.counts(rows, expected)}
    return {"id": attempt.id, "revision_id": attempt.data["revision_id"], "card": "bottom",
            "jobs": 0, "completed": 0, "status": status, "input_count": expected,
            "rows": rows, "scored": counts["scored"], "assessment": counts, **fields}


async def pending_result(db, owner, portfolio, attempt):
    revision = await storage.lookup(db, owner, portfolio, "revision", attempt.data["revision_id"], card="bottom")
    stocks = bottom_rows.inputs(revision.manifest) if revision else []
    parent = await previous_result(db, owner, portfolio, attempt)
    cancelled = attempt.row.status == "cancelled"
    rows = bottom_rows.reconcile(stocks, attempt.data.get("checkpoint_rows", ()),
                                 previous=[r for r in parent.get("rows", ())
                                           if r.get("setup_state") in bottom_rows.TERMINAL],
                                 state="cancelled" if cancelled else "pending",
                                 reason="Assessment cancelled" if cancelled else "Waiting for verified evidence",
                                 code="cancelled" if cancelled else "queued")
    return payload(attempt, rows, status="cancelled" if cancelled else "processing",
                   as_of=revision.manifest.get("as_of") if revision else None)


async def read_result(db, owner, portfolio, attempt):
    result = attempt.result_json
    if not result:
        return await pending_result(db, owner, portfolio, attempt)
    if "input_count" in result:
        return result
    revision = await storage.lookup(db, owner, portfolio, "revision", attempt.data["revision_id"], card="bottom")
    if not revision:
        return result
    stocks = bottom_rows.inputs(revision.manifest)
    failed = attempt.row.status == "failed"
    rows = bottom_rows.reconcile(stocks, result.get("rows", ()), state="failed" if failed else "missing",
                                 reason=result.get("error") or "No assessment recorded in this historical attempt")
    return {**result, **payload(attempt, rows, status=result["status"])}


async def execute(owner, attempt_id, revision_id, lease, portfolio="india"):
    from app.infrastructure.database.session import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        attempt = await storage.lookup(db, owner, portfolio, "attempt", attempt_id, lock=True)
        revision = await storage.lookup(db, owner, portfolio, "revision", revision_id, card="bottom")
        if (not attempt or not revision or attempt.row.status == "cancelled" or attempt.result_json
                or attempt.data.get("lease") != lease or attempt.data.get("running_lease") == lease
                or attempt.data.get("card") != "bottom" or attempt.data.get("revision_id") != revision_id):
            return
        settings = attempt.data["settings"]
        cutoff = datetime.fromisoformat(revision.manifest["as_of"])
        previous = await previous_result(db, owner, portfolio, attempt)
        prior_rows = [*previous.get("rows", ()), *attempt.data.get("checkpoint_rows", ())]
        created_at = attempt.row.created_at
        first_table_ready_ms = attempt.data.get("first_table_ready_ms")
        stocks = bottom_rows.inputs(revision.manifest)
        csv_stocks = {stock["listing"]: stock for stock in stocks if stock.get("csv_inputs")}
        csv_refs = {key: ref for key, ref in revision.manifest.get("screener_runs", {}).items() if "csv" in ref}
        complete = {row["listing"] for row in prior_rows if row.get("setup_state") in bottom_rows.TERMINAL}
        needed = [s for s in stocks if not s.get("unresolved") and s["listing"] not in complete]
        attempt.row.summary_json = {**attempt.data, "running_lease": lease,
                                    "worker_started_at": datetime.now(timezone.utc).isoformat()}
        await db.commit()

    newly_checkpointed = {}

    async def checkpoint(observations):
        by_key = {row["listing"]: row for row in observations}
        durable = []
        for stock in needed:
            if raw := by_key.get(stock["listing"]):
                row = bottom_rows.present(stock, raw)
                if row["setup_state"] in bottom_rows.TERMINAL:
                    durable.append(row)
        if durable:
            try:
                async with AsyncSessionLocal() as db:
                    await bottom_work.save_checkpoint(db, owner, portfolio, attempt_id, revision_id, lease, durable)
            except Exception:
                logging.getLogger(__name__).exception("Bottom Fishing checkpoint write failed for attempt %s", attempt_id)
            newly_checkpointed.update({row["listing"]: row for row in durable})

    fields = {"methodology": {"settings": settings, "market": portfolio}, "cutoff": cutoff.isoformat()}
    if first_table_ready_ms is not None:
        fields["first_table_ready_ms"] = first_table_ready_ms
    queue_ms = (round(max(0, (datetime.now(timezone.utc) - created_at.replace(tzinfo=timezone.utc)).total_seconds()) * 1000)
                if created_at else None)
    if settings.get("shared_scorecard"):
        fields.update(bottom_version=2, shared_method_version=1)
    with bottom_metrics.capture() as telemetry, bottom_work.checkpointing(checkpoint):
        observed, as_of, failure = await evaluate_attempt(owner, portfolio, needed, cutoff, settings, previous, fields,
                                                          **({"csv_facts": {"csv_stocks": csv_stocks, "csv_refs": csv_refs}} if csv_refs else {}))
    fields["telemetry"] = telemetry.finish(first_table_ready_ms=first_table_ready_ms)
    if queue_ms is not None:
        fields["telemetry"]["queue_ms"] = queue_ms
    if failure:
        status = "failed"
        fields["error"] = failure
        rows = bottom_rows.reconcile(stocks, list(newly_checkpointed.values()),
                                     previous=[row for row in prior_rows if row.get("setup_state") in bottom_rows.TERMINAL],
                                     state="failed", reason=failure, code="evidence_task_failed")
    else:
        rows = bottom_rows.reconcile(stocks, observed, previous=prior_rows)
        result = assessment(rows)
        status = result["status"] if stocks else "completed"
        if result["error"]:
            fields["error"] = result["error"]
        if as_of is not None:
            fields["as_of"] = as_of
    async with AsyncSessionLocal() as db:
        await save_result(db, owner, portfolio, attempt_id, revision_id, lease, status, rows, fields)


async def evaluate_attempt(owner, portfolio, needed, cutoff, settings, previous, fields, *, csv_facts=None):
    try:
        async with asyncio.timeout(240):
            observed, as_of = [], previous.get("as_of")
            if portfolio == "india" and needed:
                effective = {**settings, "csv_facts": csv_facts} if csv_facts else settings
                state = await evaluate(owner, needed, cutoff.astimezone(market.INDIA), effective)
                observed, as_of = score_rows(needed, state), state["market_as_of"]
                old_native = (previous.get("native_output") or {}).get("state", {}).get("rows", ())
                native = {row["symbol"]: row for row in old_native}
                native.update({row["symbol"]: row for row in state.get("rows", ())})
                fields["native_output"] = {"mode": "OG Strategy", "settings": settings,
                    "state": {**{k: state[k] for k in ("scored_at", "market_as_of", "score_status", "setup_shadow") if k in state},
                              "rows": list(native.values())}}
            elif needed:
                from . import bottom_us
                if settings.get("shared_scorecard"):
                    observed, as_of = await bottom_us.evaluate_shared(needed, cutoff, owner=owner,
                        weights=settings.get("weights"), financial_evidence_version=settings.get("financial_evidence_version", 1),
                        financial_shadow=settings.get("financial_shadow", False),
                        **({"csv_refs": csv_facts["csv_refs"]} if csv_facts else {}))
                else:
                    observed, as_of = await bottom_us.evaluate(needed, cutoff)
        await bottom_work.publish_progress(observed)
        return observed, as_of, None
    except Exception as exc:
        logging.getLogger(__name__).exception("Bottom Fishing scorecard evidence collection failed")
        return [], None, f"Bottom Fishing market evidence could not be prepared ({type(exc).__name__})."


async def save_result(db, owner, portfolio, attempt_id, revision_id, lease, status, rows, fields):
    original = await storage.lookup(db, owner, portfolio, "attempt", attempt_id)
    if not original:
        return
    workflow = await db.scalar(select(storage.Workflow).where(
        storage.Workflow.id == original.row.workflow_id).with_for_update())
    if not workflow or workflow.status == "cancelled":
        return
    db.expire(original.row)
    attempt = await storage.lookup(db, owner, portfolio, "attempt", attempt_id, lock=True)
    if (not attempt or attempt.row.status == "cancelled" or attempt.data.get("revision_id") != revision_id
            or attempt.data.get("lease") != lease or attempt.result_json or not bottom_work.lease_active(attempt)):
        return
    attempt.row.status = status
    retained = {key: value for key, value in attempt.data.items() if key != "checkpoint_rows"}
    attempt.row.summary_json = {**retained, "result": payload(attempt, rows, status=status, **fields)}
    await bottom_work.queue_recovery(db, attempt, rows)
    await db.commit()
