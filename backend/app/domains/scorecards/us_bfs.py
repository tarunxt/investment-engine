"""Standalone US Bottom Fishing paper runs, pinned to an owned screener receipt."""

import asyncio
import json
import logging
import os
import re
from time import perf_counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import JSON, cast, or_, select, type_coerce

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing import store
from app.domains.bottom_fishing.actionables import screen_review_only
from app.domains.bottom_fishing.strategy import COST
from app.domains.indmoney_us.repository import IndMoneyUsPortfolioSnapshotRepository
from app.domains.runs.final_us_positions import resolve_listing
from app.infrastructure.database.session import get_async_db

from . import bottom_metrics, bottom_rows, bottom_us, csv_evidence, csv_imports, screener_runs, storage
from .us_bottom_screener import VENUE_SET
from .universe import utc

router = APIRouter(prefix="/runs/scorecards/indmoney_us/bottom-fishing", tags=["scorecards"])
log = logging.getLogger(__name__)
KIND = "us-bottom-paper"
QUEUED, RUNNING, FINISHED = (f"{KIND}.{state}" for state in ("queued", "running", "finished"))
VERSION = 1


class Launch(BaseModel):
    screen_record: int | None = Field(default=None, gt=0)
    paper_cash_usd: Decimal = Field(default=Decimal("1000"), gt=0, le=1_000_000, decimal_places=2)
    max_position_usd: Decimal = Field(default=Decimal("100"), gt=0, le=100_000, decimal_places=2)


def now():
    return datetime.now(timezone.utc)


def receipt(record, *, details=False):
    if record is None:
        return None
    data = json.loads(record.details)
    fields = ("status", "requested_at", "finished_at", "as_of", "screen", "portfolio", "paper_cash_usd", "financial_evidence_version",
              "max_position_usd", "input_count", "assessment", "paper_state", "shadow_paper_state", "version", "error", "telemetry", "csv_import")
    result = {"id": record.id, **{key: data[key] for key in fields if key in data}}
    if details:
        result.update(rows=data["rows"], candidates=data["candidates"], paper_rows=data.get("paper_rows", []))
        if "shadow_paper_rows" in data:
            result["shadow_paper_rows"] = data["shadow_paper_rows"]
    return result


def screen_summary(record, sequence=None):
    if record is None:
        return None
    value = screener_runs.public_run(record)
    report = value.get("report") or {}
    return {"id": record.id, "sequence": sequence, "status": value["status"], "as_of": value.get("market_as_of"),
            "finished_at": value.get("finished_at") or utc(record.created_at).isoformat(),
            "matches": len(report.get("rows", [])), "unknown": report.get("unknown"), "stale": bool(report.get("stale")),
            "review_only": bool(report.get("stale") or screen_review_only(report)),
            "error": value.get("error"), "source": report.get("source")}


def screen_report(report):
    fields = ("rows", "edition", "last_verified", "query_coverage", "publication_service_level", "closing_edition",
              "complete", "error", "source")
    return {"rows": [], **{key: report[key] for key in fields if key in report}}


def screen_query(owner):
    Workflow = storage.Workflow
    return select(ActivityLog, Workflow.sequence).outerjoin(
        Workflow, (Workflow.id == ActivityLog.resource_id) & (Workflow.user_id == owner) &
        (Workflow.portfolio == "indmoney_us")
    ).where(ActivityLog.user_id == owner, ActivityLog.action == screener_runs.FINISHED, or_(
        (ActivityLog.resource_type == "us-bottom") & ActivityLog.resource_id.is_(None),
        (ActivityLog.resource_type == "bottom") & Workflow.id.is_not(None),
    ))


def candidates(report):
    result = {}
    for index, row in enumerate(report.get("rows", []), 1):
        exchange, symbol = row.get("exchange"), row.get("symbol")
        valid = exchange in VENUE_SET and isinstance(symbol, str) and re.fullmatch(r"[A-Z0-9.-]{1,24}", symbol)
        listing = f"{exchange}:{symbol}" if valid else f"unresolved:{index}"
        identity = row.get("identity") or {}
        stock = {"listing": listing, "name": row.get("name") or symbol or "Unknown listing", "origin": "Bottom Fishing Screener"}
        if valid and identity.get("instrument") == listing and identity.get("symbol") == symbol and all(
                isinstance(identity.get(key), str) and identity[key] for key in ("security_id", "listing_mic", "share_class")):
            _, stock["identity"], _ = resolve_listing((exchange, symbol), [identity])
        else:
            stock["unresolved"] = "Verified venue and share class missing from the screen receipt"
        prior = result.setdefault(listing, stock)
        if prior.get("identity") != stock.get("identity"):
            prior.pop("identity", None)
            prior["unresolved"] = "Conflicting issuer identity in the screen receipt"
    return list(result.values())


def decimal(value):
    try:
        value = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() else None


def paper_preview(rows, cash_usd, max_position_usd):
    capital = Decimal(str(cash_usd))
    cash, reserved_risk = capital, Decimal(0)
    cap, cost = Decimal(str(max_position_usd)), Decimal(str(COST))
    decisions = []
    for row in sorted(rows, key=lambda item: (-(item["score"] or 0), item["listing"])):
        evidence = row.get("evidence") or {}
        price = decimal(evidence.get("score_close"))
        stop, target = (decimal(evidence.get(key)) for key in ("stop", "target"))
        reason = (row.get("output") or {}).get("Reason") or "No entry signal"
        qty, total = 0, Decimal(0)
        if row.get("entry_state") == "qualified" and row["score"] is not None:
            if price is None or stop is None or target is None or not 0 < stop < price < target:
                reason = "Missing verified paper entry or risk levels"
            else:
                entry_cost = price * (1 + cost)
                risk = entry_cost - stop * (1 - cost)
                reward = target * (1 - cost) - entry_cost
                if reward < 2 * risk:
                    reason = "Net reward/risk below 2"
                else:
                    qty = max(0, int(min(cap / entry_cost, cash / entry_cost, capital * Decimal("0.005") / risk,
                                         (capital * Decimal("0.015") - reserved_risk) / risk)))
                    total = qty * entry_cost
                    cash -= total
                    reserved_risk += qty * risk
                    reason = "Paper buy preview" if qty else "Whole-share cash, position or risk limit"
        decisions.append({"listing": row["listing"], "score": row["score"], "decision": reason, "quantity": qty,
                          "entry_usd": float(price) if price is not None else None, "estimated_cost_usd": float(total),
                          "stop_usd": float(stop) if stop is not None else None,
                          "target_usd": float(target) if target is not None else None})
    return decisions, {"entries": sum(row["quantity"] > 0 for row in decisions), "remaining_cash_usd": float(cash),
                       "planned_risk_usd": float(reserved_risk)}


def shadow_paper_preview(rows, active, cash_usd, max_position_usd):
    """Size the unelected method against the same cash and limits, with no provider calls."""
    trial_rows = []
    compared = set()
    for row in rows:
        shadow = (row.get("evidence") or {}).get("financial_shadow")
        if not isinstance(shadow, dict) or shadow.get("version") != 2 or not isinstance(shadow.get("reason"), str):
            if row.get("setup_state") == "no_setup":
                trial_rows.append(row)
            else:
                trial_rows.append({**row, "score": None, "entry_state": "ineligible",
                                   "output": {"Reason": "Shadow score evidence unavailable"}})
            continue
        compared.add(row["listing"])
        score = bottom_metrics.number(shadow.get("score"))
        score = score if score is not None and score <= 100 else None
        trial_rows.append({**row, "score": score,
                          "entry_state": "qualified" if score is not None and shadow.get("reason_code") == "qualified" else "ineligible",
                          "output": {"Reason": shadow["reason"]}})
    if not compared:
        return {}
    paper, summary = paper_preview(trial_rows, cash_usd, max_position_usd)
    active_keys = {row["listing"] for row in active if row["quantity"] > 0}
    shadow_keys = {row["listing"] for row in paper if row["quantity"] > 0}
    return {"shadow_paper_rows": paper, "shadow_paper_state": {**summary, "version": 2,
            "compared_listings": len(compared), "entries_added": len(shadow_keys - active_keys),
            "entries_removed": len((active_keys & compared) - shadow_keys),
            "uncompared_active_entries": len(active_keys - compared)}}


def runs_query(owner=None):
    query = select(ActivityLog).where(ActivityLog.resource_type == KIND, ActivityLog.action.in_((QUEUED, RUNNING, FINISHED)))
    return query if owner is None else query.where(ActivityLog.user_id == owner)


@router.get("")
async def overview(db=Depends(get_async_db), user=Depends(get_current_user)):
    from .us_bottom_screener import read_current

    run = await db.scalar(runs_query(user.id).order_by(ActivityLog.id.desc()).limit(1))
    screen = await screener_runs.latest_run(db, user.id, "us-bottom")
    snapshot = await IndMoneyUsPortfolioSnapshotRepository(db).get_latest_by_user(user.id)
    closing = await read_current(db, now())
    return {"latest": receipt(run), "screen": screen_summary(screen), "portfolio": portfolio_receipt(snapshot),
            "closing": {"as_of": closing["market_as_of"], "status": closing["status"],
                        "report": screen_report(closing["report"])}}


def portfolio_receipt(snapshot):
    return {"id": snapshot.id, "captured_at": utc(snapshot.captured_at).isoformat(),
            "holdings_count": snapshot.holdings_count} if snapshot is not None else None


@router.get("/screens")
async def screens(before: int | None = Query(None, gt=0), db=Depends(get_async_db), user=Depends(get_current_user)):
    query = screen_query(user.id)
    if before is not None:
        query = query.where(ActivityLog.id < before)
    rows = (await db.execute(query.order_by(ActivityLog.id.desc()).limit(21))).all()
    return {"items": [screen_summary(row, sequence) for row, sequence in rows[:20]],
            "next_before": rows[19][0].id if len(rows) > 20 else None}


async def owned_screen(db, owner, record_id):
    found = (await db.execute(screen_query(owner).where(ActivityLog.id == record_id))).one_or_none()
    if found is None:
        raise HTTPException(404, "Saved US Bottom Fishing screen unavailable.")
    return found


@router.get("/screens/{record_id}")
async def screen_output(record_id: int, db=Depends(get_async_db), user=Depends(get_current_user)):
    record, sequence = await owned_screen(db, user.id, record_id)
    run = screener_runs.public_run(record)
    report = run.get("report") or {}
    related = await og_score_attempt(db, user.id, record, sequence) if sequence is not None else None
    return {"screen": screen_summary(record, sequence), "report": screen_report(report), "og_attempt": related}


async def og_score_attempt(db, owner, screen, sequence):
    stage = storage.Stage
    attempts = await db.scalars(select(stage).where(stage.workflow_id == screen.resource_id, storage.of_kind("attempt"),
        stage.summary_json["card"].as_string() == "bottom", stage.status.in_(("completed", "partial", "unassessed")))
        .order_by(stage.id.desc()).limit(15))
    for row in attempts:
        attempt = storage.Document(row)
        revision = await storage.lookup(db, owner, "indmoney_us", "revision", attempt.data["revision_id"], sequence=sequence)
        if revision and f"bottom:{screen.id}" in revision.manifest.get("screener_runs", {}):
            return attempt.id
    return None


@router.post("/screens", status_code=202)
async def start_screen(request: Request, db=Depends(get_async_db), user=Depends(get_current_user)):
    await store.lock(db, user.id)
    csv = await csv_imports.freeze_portfolio_csv(db, user.id, "us", "bfs")
    work = await screener_runs.save_or_queue_us_screen(db, user.id, csv_import=csv)
    output = screen_summary(work)
    await db.commit()
    if output["status"] in ("queued", "running"):
        request.app.state.screener_wake.set()
    return output


@router.get("/runs")
async def history(before: int | None = Query(None, gt=0), db=Depends(get_async_db), user=Depends(get_current_user)):
    query = runs_query(user.id)
    if before is not None:
        query = query.where(ActivityLog.id < before)
    records = (await db.scalars(query.order_by(ActivityLog.id.desc()).limit(21))).all()
    return {"items": [receipt(record) for record in records[:20]],
            "next_before": records[19].id if len(records) > 20 else None}


@router.get("/runs/{record_id}")
async def saved_output(record_id: int, db=Depends(get_async_db), user=Depends(get_current_user)):
    record = await db.scalar(runs_query(user.id).where(ActivityLog.id == record_id))
    if record is None:
        raise HTTPException(404, "Saved US paper run unavailable.")
    return receipt(record, details=True)


@router.post("/runs", status_code=202)
async def launch(body: Launch, request: Request, db=Depends(get_async_db), user=Depends(get_current_user)):
    started = perf_counter()
    await store.lock(db, user.id)
    csv = await csv_imports.current(db, user.id, "us", "bfs")
    screen_id = body.screen_record
    csv_fields = {}
    if screen_id is not None:
        source, sequence = await owned_screen(db, user.id, screen_id)
        csv = json.loads(source.details).get("csv_import", csv)
        screen = screen_summary(source, sequence)
        if screen["status"] not in {"completed", "partial"} or screen["review_only"] or not screen["as_of"]:
            raise HTTPException(409, "Choose a saved screen with verified matches from its stated market session.")
        try:
            cutoff = datetime.fromisoformat(screen["as_of"])
        except ValueError as exc:
            raise HTTPException(409, "The saved screen has an invalid market cutoff.") from exc
        if cutoff.tzinfo is None or cutoff > now():
            raise HTTPException(409, "The saved screen has an invalid market cutoff.")
        listings = candidates(screener_runs.public_run(source).get("report") or {})
    elif csv and csv["valid"]:
        from .us_market_sessions import completed_sessions

        _, cutoff = completed_sessions(now(), 1)
        screen = {"id": csv["id"], "type": "csv", "status": "completed", "as_of": cutoff.isoformat(),
                  "matches": csv["valid"], "source": csv["source"], "stale": False}
        listings = []
    else:
        raise HTTPException(409, "Choose a saved screen or run a CSV import on the US Bottom Fishing board first.")
    if csv:
        reference = f"csv:{csv['id']}"
        output = await csv_imports.output(db, user.id, "us", "bfs", csv["id"])
        by_key = {row["listing"]: row for row in listings}
        for row in output["rows"]:
            venue, symbol = row["exchange"], row["symbol"]
            _, identity, _ = resolve_listing((venue, symbol), [row["identity"]])
            key = f"{venue}:{symbol}"
            stock = by_key.setdefault(key, {"listing": key, "name": row["name"], "origin": "CSV Screener", "identity": identity})
            if stock.get("identity") == identity:
                csv_evidence.attach(stock, reference, row)
        listings = list(by_key.values())
        csv_fields = {"csv_import": csv, "csv_refs": {reference: {"csv": output["csv"]}}}
    if not listings and screen["status"] == "partial":
        raise HTTPException(409, "The partial screener has no verified matches to score.")
    cash, cap = float(body.paper_cash_usd), float(body.max_position_usd)
    financial_version = 2 if os.getenv("CREDX_BOTTOM_US_FINANCIAL_V2") == "1" else 1
    previous = []
    records = await db.scalars(runs_query(user.id).where(ActivityLog.resource_id == screen_id)
                               .order_by(ActivityLog.id.desc()).limit(20))
    for prior in records:
        data = json.loads(prior.details)
        if (data.get("version"), data.get("financial_evidence_version")) != (VERSION, financial_version):
            continue
        if (data.get("csv_import") or {}).get("id") != (csv or {}).get("id") or data["as_of"] != screen["as_of"]:
            continue
        if (data["paper_cash_usd"], data["max_position_usd"]) == (cash, cap) and (
                prior.action != FINISHED or data["status"] == "completed"):
            return receipt(prior)
        if not previous and prior.action == FINISHED:
            previous = [row for row in data["rows"] if row.get("setup_state") in ("scored", "no_setup")]
    snapshot = await IndMoneyUsPortfolioSnapshotRepository(db).get_latest_by_user(user.id)
    rows = bottom_rows.reconcile(listings, previous=previous, state="pending", code="evidence_pending",
                                 reason="Awaiting verified US market or issuer evidence")
    data = {"status": "queued", "version": VERSION, "requested_at": now().isoformat(), "as_of": screen["as_of"],
            "screen": screen, "portfolio": portfolio_receipt(snapshot), "candidates": listings, "rows": rows,
            "input_count": len(listings), "assessment": bottom_rows.counts(rows, len(listings)),
            "paper_cash_usd": cash, "max_position_usd": cap, "financial_evidence_version": financial_version,
            "first_table_ready_ms": bottom_metrics.elapsed_ms(started), **csv_fields}
    work = ActivityLog(user_id=user.id, resource_type=KIND, resource_id=screen_id, action=QUEUED,
                       details=json.dumps(data, allow_nan=False))
    db.add(work)
    await db.flush()
    output = receipt(work)
    await db.commit()
    request.app.state.us_bfs_wake.set()
    return output


async def claim(sessions):
    stamp = now()
    async with sessions() as db:
        value = (type_coerce(ActivityLog.details, JSON) if db.bind.dialect.name == "sqlite" else cast(ActivityLog.details, JSON))
        row = await db.scalar(runs_query().where(or_(ActivityLog.action == QUEUED,
            (ActivityLog.action == RUNNING) & (value["lease_until"].as_string() <= stamp.isoformat())))
            .order_by(ActivityLog.id).limit(1).with_for_update(skip_locked=True))
        if row is None:
            return None
        data = json.loads(row.details)
        data.update(status="running", token=uuid4().hex, claims=data.get("claims", 0) + 1,
                    lease_until=(stamp + timedelta(minutes=5)).isoformat(), worker_started_at=stamp.isoformat())
        row.action, row.details = RUNNING, json.dumps(data, allow_nan=False)
        job = row.id, row.user_id, data
        await db.commit()
        return job


async def calculate(owner, data):
    cutoff = datetime.fromisoformat(data["as_of"])
    saved = [row for row in data["rows"] if row["setup_state"] in ("scored", "no_setup")]
    reusable = {row["listing"] for row in saved}
    wanted = [stock for stock in data["candidates"] if stock["listing"] not in reusable and not stock.get("unresolved")]
    observations = []
    if wanted:
        rows, close = await bottom_us.evaluate_shared(wanted, cutoff, owner=owner, financial_shadow=True,
                                                     financial_evidence_version=data["financial_evidence_version"],
                                                     **({"csv_refs": data["csv_refs"]} if "csv_refs" in data else {}))
        if close and datetime.fromisoformat(close) == cutoff:
            observations = rows
    return bottom_rows.reconcile(data["candidates"], observations, previous=saved,
                                 reason="Missing score evidence at the pinned market close")


async def finish(sessions, record_id, owner, data):
    with bottom_metrics.capture() as meter:
        error = None
        try:
            if data["claims"] > 2:
                raise TimeoutError("Worker interrupted twice")
            async with asyncio.timeout(235):
                rows = await calculate(owner, data)
        except Exception as exc:
            log.exception("US Bottom Fishing paper run %s failed", record_id)
            error = f"US score evidence could not be prepared ({type(exc).__name__})."
            reusable = [row for row in data["rows"] if row["setup_state"] in ("scored", "no_setup")]
            rows = bottom_rows.reconcile(data["candidates"], previous=reusable, state="failed", reason=error, code="provider_failure")
        counts = bottom_rows.counts(rows, data["input_count"])
        paper, summary = paper_preview(rows, data["paper_cash_usd"], data["max_position_usd"])
        comparison = shadow_paper_preview(rows, paper, data["paper_cash_usd"], data["max_position_usd"])
        telemetry = meter.finish(first_table_ready_ms=data.get("first_table_ready_ms"))
    result = {**data, **comparison, "rows": rows, "paper_rows": paper, "paper_state": summary, "assessment": counts,
              "telemetry": telemetry,
              "finished_at": now().isoformat(), "status": "failed" if error else "partial" if counts["missing"] else "completed"}
    if error:
        result["error"] = error
    result.pop("lease_until")
    result.pop("token")
    async with sessions() as db:
        row = await db.get(ActivityLog, record_id, with_for_update=True)
        if row and row.action == RUNNING and json.loads(row.details).get("token") == data["token"]:
            row.action, row.details = FINISHED, json.dumps(result, allow_nan=False)
            await db.commit()


async def serve(sessions, wake):
    while True:
        try:
            wake.clear()
            if job := await claim(sessions):
                await finish(sessions, *job)
                continue
            await asyncio.wait_for(wake.wait(), timeout=15)
        except TimeoutError:
            pass
        except Exception:
            log.exception("US Bottom Fishing paper queue sweep failed")
            await asyncio.sleep(5)
