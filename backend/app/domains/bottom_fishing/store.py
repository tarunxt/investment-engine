"""Account-owned settings and immutable paper-cycle snapshots in the existing audit ledger."""
import csv
import json
import logging
from datetime import datetime
from time import perf_counter
from zoneinfo import ZoneInfo
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, func
from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog, User
from app.domains.auth.sidebar_visibility import OWNER_EMAIL
from app.infrastructure.database.session import get_async_db
from .actionables import saved_summary
from .strategy import WEIGHTS
from . import closing_export, columns, query_coverage
from .discovery import Discovery
from .query import FIELDS, compile_query

MANUAL = "bottom_fishing.manual.v1"
REVIEW = "bottom_fishing.review.v1"
CONFIG = "bottom_fishing.settings.v1"
SCREEN_FIELDS = ("screen_query", "latest_results", "discovery")
DEFAULT_SCREEN_QUERY = "Current price > 0"
CYCLE = "bottom_fishing.paper.v1"
LIVE = "bottom_fishing.cloud_screen.v1"
router = APIRouter(prefix="/runs/scorecards/india/bottom-fishing", tags=["scorecards"])
log = logging.getLogger(__name__)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inputs: list[Literal["bottom"]] = Field(default_factory=lambda:["bottom"], max_length=1)
    capital: int = Field(default=100000, ge=1, le=100000000)
    screen_query: str = Field(default="", max_length=4000)
    latest_results: bool = False
    discovery: Discovery = Field(default_factory=Discovery)
    weights: dict[str,int] = Field(default_factory=lambda:dict(WEIGHTS))

    @model_validator(mode="after")
    def check(self):
        if self.screen_query or self.latest_results:
            compile_query(self.screen_query)
        if set(self.weights)!=set(WEIGHTS) or sum(self.weights.values())!=100 or min(self.weights.values())<0:
            raise ValueError("Eight nonnegative factor weights must total 100")
        if len(set(self.inputs))!=len(self.inputs):
            raise ValueError("Duplicate source")
        return self


class CapturedCompany(BaseModel):
    symbol: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9&._-]+$")
    name: str = Field(min_length=1, max_length=160)


class CapturedResults(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    latest: bool
    total: int = Field(ge=1, le=5000)
    rows: list[CapturedCompany] = Field(min_length=1, max_length=5000)


Stage = Literal["sync", "screen", "score", "actionables"]
STAGES = ("sync", "screen", "score", "actionables")
STAGE_OUTPUT = "bottom_fishing.stage."


class RunInputs(BaseModel):
    stages: list[Stage] | None = Field(default=None, min_length=1, max_length=4)
    capture: CapturedResults | None = None
    version: int | None = Field(default=None, ge=0)


class Change(Settings):
    version: int = Field(ge=0)


async def latest(db, owner, action, default, *, before=None):
    query = select(ActivityLog.id, ActivityLog.details).where(ActivityLog.user_id == owner, ActivityLog.action == action)
    if before is not None:
        query = query.where(ActivityLog.created_at <= before)
    row = (await db.execute(query.order_by(ActivityLog.id.desc()).limit(1))).first()
    return (row.id,json.loads(row.details)) if row else (0,default)


async def latest_dashboard_receipts(db, owner, actions):
    # Rank IDs only so older, potentially large receipts need not be decoded or transferred.
    ranked = select(ActivityLog.id, func.row_number().over(
        partition_by=ActivityLog.action, order_by=ActivityLog.id.desc(),
    ).label("position")).where(ActivityLog.user_id == owner, ActivityLog.action.in_(actions)).subquery()
    records = await db.execute(select(ActivityLog.action, ActivityLog.id, ActivityLog.details).join(
        ranked, (ActivityLog.id == ranked.c.id) & (ranked.c.position == 1),
    ))
    return {action: (record_id, json.loads(raw)) for action, record_id, raw in records}


async def read_settings(db, owner, *, before=None):
    version, saved = await latest(db, owner, CONFIG, {}, before=before)
    if saved.get("screen_query", "").strip():
        return version, Settings.model_validate(saved).model_dump()

    # The owner supplies the public screener preset. Project only its screen
    # inputs, keeping score weights, paper capital and run data account-owned.
    query = (select(ActivityLog.id, ActivityLog.details)
        .join(User, User.id == ActivityLog.user_id)
        .where(User.email == OWNER_EMAIL, ActivityLog.action == CONFIG))
    if before is not None:
        query = query.where(ActivityLog.created_at <= before)
    preset = (await db.execute(query.order_by(ActivityLog.id.desc()).limit(1))).first()
    shared = Settings.model_validate(json.loads(preset.details)).model_dump() if preset else {}
    if shared.get("screen_query", "").strip():
        saved.update({name: shared[name] for name in SCREEN_FIELDS})
        version = max(version, preset.id)
    else:
        saved.update(screen_query=DEFAULT_SCREEN_QUERY, latest_results=False)
    return version, Settings.model_validate(saved).model_dump()


async def lock(db, owner):
    # PostgreSQL FOR NO KEY UPDATE still serializes screener writes while
    # allowing foreign-key checks on the owner from concurrent Swing runs.
    await db.scalar(select(User.id).where(User.id == owner).with_for_update(key_share=True))


def append(db, owner, action, data):
    row = ActivityLog(user_id=owner, action=action, resource_type="india", details=json.dumps(data,allow_nan=False))
    db.add(row)
    return row


def public_request(request_id, job):
    fields = ("stages", "status", "stage", "requested_at", "started_at", "finished_at", "error", "kite_sync", "last_run_at")
    return dict(id=request_id, **{key: job[key] for key in fields if key in job})


async def restore_kite_details(db, owner, review):
    kite = (review or {}).get("state", {}).get("kite_sync")
    if not kite or "holdings" in kite:
        return
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot as Snapshot
    captured = datetime.fromisoformat(kite["captured_at"])
    row = await db.scalar(select(Snapshot).where(
        Snapshot.user_id == owner, Snapshot.captured_at == captured))
    if row is not None:
        kite.update(holdings=row.holdings, holdings_market_value=row.holdings_market_value,
                    holdings_pnl=row.holdings_pnl, available_margin=row.available_margin)


async def restore_review_details(db, owner, review):
    if review is None:
        return
    state = review["state"]
    summary = saved_summary(state)
    if summary is not None:
        state["actionables"] = summary
    await restore_kite_details(db, owner, review)


async def snapshot(db, owner, *, include_review=True):
    version, settings = await read_settings(db, owner)
    stage_actions = {stage: STAGE_OUTPUT + stage for stage in STAGES}
    actions = [CYCLE, MANUAL, columns.PREF]
    if include_review:
        actions.extend([REVIEW, LIVE, *stage_actions.values()])
    receipts = await latest_dashboard_receipts(db, owner, actions)
    _, state = receipts.get(CYCLE, (0, {}))
    manual_id, manual = receipts.get(MANUAL, (0, {}))
    review_id, review = receipts.get(REVIEW, (0, None))
    stage_outputs = {}
    if include_review:
        for stage, action in stage_actions.items():
            key, saved = receipts.get(action, (0, None))
            if saved and key > review_id:
                stage_outputs[stage] = saved
    await restore_review_details(db, owner, review)
    column_version, names = receipts.get(columns.PREF, (0, columns.DEFAULT))
    live = None
    if include_review:
        _, saved_live = receipts.get(LIVE, (0, {}))
        if saved_live.get("version") == version:
            live = saved_live
        from redis.exceptions import RedisError
        from app.domains.zerodha.upstox_quote_guard import redis_client
        from .display_worker import overlay
        from .closing_edition import dashboard_edition
        if shared := await dashboard_edition(db, owner, version, settings):
            stage_outputs["screen"] = shared
        for output in (live, review, *stage_outputs.values()):
            state_out = (output or {}).get("state", {})
            report = state_out.get("original_results")
            stamp = state_out.get("market_as_of")
            if report:
                # Full evidence stays in the saved history. Keep dashboard polling small.
                pending = report.pop("pending_inputs", None)
                if pending:
                    report["pending_sample"] = {k: v["missing"] for k, v in list(pending.items())[:12]}
            if report and stamp and output.get("version") == version and report.get("source") == "Cred-X cloud":
                report["column_names"] = names
                if not report.get("closing_edition"):
                    try:
                        async with redis_client() as cache:
                            await overlay(cache, report, stamp)
                    except (RedisError, OSError):
                        log.exception("Screen display cache unavailable")
    session = ((stage_outputs.get("screen") or live or review or {}).get("state",{}).get("market_as_of") or "")[:10]
    _, imported = await latest(db,owner,columns.IMPORT+session,{}) if session else (0,{})
    return dict(stage_outputs=stage_outputs, columns=dict(version=column_version,names=names,session=session,imported=imported), live=live, review=review, version=version, settings=settings,
                query_fields=list(FIELDS), state=state, mode="paper", formula_version=1,
                manual=public_request(manual_id, manual) if manual_id else None)


@router.post("/run", status_code=202)
async def request_run(request: Request, db=Depends(get_async_db), user=Depends(get_current_user), body: RunInputs | None = None):
    from app.domains.zerodha.upstox_quotes import equity_analysis_configured_for
    selected = [stage for stage in STAGES if not body or body.stages is None or stage in body.stages]
    if any(stage in selected for stage in ("screen","score")) and not equity_analysis_configured_for(user.id,user.username):
        raise HTTPException(409,"Market data is unavailable for this account.")
    await lock(db,user.id)
    request_id, manual = await latest(db,user.id,MANUAL,{})
    version, settings = await read_settings(db, user.id)
    active = manual.get("status") in {"queued","running"}
    if active and selected != manual.get("stages", list(STAGES)):
        raise HTTPException(409, "A review with a different tile selection is already running.")
    if body and body.version is not None:
        if body.version != version:
            raise HTTPException(409,"Settings changed. Reload the query before running.")
        if active and manual.get("version") != version:
            raise HTTPException(409,"A review with earlier inputs is still running.")
    capture = body.capture if body else None
    if capture:
        if active:
            raise HTTPException(409, "A review is already running.")
        if (" ".join(capture.query.split()) != " ".join(settings.get("screen_query","").split())
                or capture.latest != bool(settings.get("latest_results"))
                or len(capture.rows) != capture.total
                or len({r.symbol for r in capture.rows}) != capture.total):
            raise HTTPException(422, "The pasted results must match the saved query, quarter option and full result count.")
    if not active:
        if "screen" in selected:
            from app.domains.scorecards.csv_imports import freeze_portfolio_csv

            if csv := await freeze_portfolio_csv(db, user.id, "india", "bfs"):
                settings["csv_import"] = csv
        manual = dict(status="queued", stages=selected, last_run_at=manual.get("last_run_at", {}), requested_at=datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(),
                      version=version, settings=settings)
        if capture:
            manual["original_results"] = dict(at=manual["requested_at"], source="Pasted Screener results",
                                               rows=[r.model_dump() for r in capture.rows], total=capture.total, complete=True)
        row = append(db,user.id,MANUAL,manual)
        await db.flush()
        request_id = row.id
    await db.commit()
    if manual["status"] == "queued":
        request.app.state.bottom_review_wake.set()
    return public_request(request_id, manual)


@router.get("")
async def read(db=Depends(get_async_db), user=Depends(get_current_user)):
    started = perf_counter()
    result = await snapshot(db, user.id)
    screen = result["stage_outputs"].get("screen", {}).get("state", {}).get("original_results", {})
    if screen.get("edition"):
        log.info("Bottom Fishing warm snapshot duration_ms=%.1f ready=%s", (perf_counter() - started) * 1000,
                 screen["edition"]["ready"])
    return result


async def closing_input(db, owner, settings, stamp, calendar):
    day = stamp.date().isoformat()
    if calendar.get(day) == stamp.isoformat():
        key, export = await latest(db, owner, closing_export.ledger_key(day), {})
        if closing_export.same_query(export, settings):
            return key, export
    return 0, None


async def screen_progress(db, owner, settings, stamp):
    from app.domains.scorecards.screener_runs import FINISHED

    candidates = []
    for action in (STAGE_OUTPUT + "screen", REVIEW, LIVE):
        _, output = await latest(db, owner, action, {})
        candidates.append(output.get("state"))
    workflow = await db.scalars(select(ActivityLog.details).where(
        ActivityLog.user_id == owner, ActivityLog.action == FINISHED, ActivityLog.resource_type == "bottom",
    ).order_by(ActivityLog.id.desc()).limit(4))
    for raw in workflow:
        run = json.loads(raw)
        if progress := run.get("screen_progress"):
            candidates.append(dict(market_as_of=run["market_as_of"], screen_query=progress["screen_query"],
                                   original_results={**run["report"], **progress["receipt"]}))
    matching = [(state, report) for state in candidates
                if (report := query_coverage.resumable_report(state, settings, stamp)) is not None]
    if matching:
        return max(matching, key=lambda pair: (-pair[1].get("unknown", float("inf")), pair[1].get("at", "")))[0]
    return None


@router.post("/screen/closing-export")
async def import_closing_export(body: closing_export.Import, db=Depends(get_async_db), user=Depends(get_current_user)):
    try:
        evidence = closing_export.parse(body)
    except (ValueError, csv.Error) as exc:
        raise HTTPException(422, str(exc)) from exc
    await lock(db, user.id)
    version, settings = await read_settings(db, user.id)
    if version != body.version or not closing_export.same_query(evidence, settings):
        raise HTTPException(409, "The source query and quarter setting must match the current saved screen.")
    _, live = await latest(db, user.id, LIVE, {})
    cutoff = (live.get("state") or {}).get("market_as_of", "")
    if not live.get("final_candle_attempt") or cutoff[:10] != evidence["session"]:
        from .closing_edition import closed_market_stamp
        close = await closed_market_stamp()
        if close is None or close.date().isoformat() != evidence["session"]:
            raise HTTPException(409, "Choose the trading date of the latest completed closing screen.")
    action = closing_export.ledger_key(evidence["session"])
    previous_id, previous = await latest(db, user.id, action, {})
    if evidence == previous:
        return dict(id=previous_id, total=evidence["total"])
    receipt = append(db, user.id, action, evidence)
    await db.flush()
    result = dict(id=receipt.id, total=evidence["total"])
    await db.commit()
    return result


@router.get("/columns")
async def column_catalog(db=Depends(get_async_db), user=Depends(get_current_user)):
    version, names = await latest(db,user.id,columns.PREF,columns.DEFAULT)
    return dict(catalog=columns.CATALOG, defaults=columns.DEFAULT, names=names, version=version)


@router.post("/columns")
async def save_columns(body:columns.Selection, db=Depends(get_async_db), user=Depends(get_current_user)):
    await lock(db,user.id)
    version,_ = await latest(db,user.id,columns.PREF,columns.DEFAULT)
    if version != body.version:
        raise HTTPException(409,"Columns changed in another tab. Reopen Manage columns.")
    saved=append(db,user.id,columns.PREF,body.names)
    await db.flush()
    revision=saved.id
    await db.commit()
    return dict(names=body.names,version=revision)


@router.post("/columns/import")
async def import_columns(body:columns.Export, db=Depends(get_async_db), user=Depends(get_current_user)):
    await lock(db,user.id)
    snap=await snapshot(db,user.id)
    day=body.session.isoformat()
    outputs=[o for o in (snap["live"],snap["review"]) if o and (o["state"].get("market_as_of") or "")[:10]==day]
    if not outputs or day!=snap["columns"]["session"]:
        raise HTTPException(409,"Select the same market session as the current results.")
    rows=[r for o in outputs for r in (o["state"].get("original_results") or {}).get("rows",[])]
    additions=columns.read_export(body.text,rows)
    merged=snap["columns"]["imported"]
    for key,values in additions.items():
        merged.setdefault(key,{}).update(values)
    append(db,user.id,columns.IMPORT+day,merged)
    await db.commit()
    return dict(companies=len(additions),cells=sum(len(v) for v in additions.values()))


@router.post("/inputs")
async def change(body:Change, db=Depends(get_async_db), user=Depends(get_current_user)):
    await lock(db,user.id)
    current = await snapshot(db,user.id)
    if body.version!=current["version"]:
        raise HTTPException(409,"Settings changed. Reload before saving.")
    updated = body.model_dump(exclude={"version"})
    for name in SCREEN_FIELDS:
        if name not in body.model_fields_set:
            updated[name] = current["settings"][name]
    try:
        Settings.model_validate(updated)
    except ValueError as exc:
        raise HTTPException(422,"Invalid screening query or reporting-period filter.") from exc
    append(db,user.id,CONFIG,updated)
    state = current["state"]
    if state.get("pending"):
        for row in state.get("rows",[]):
            if row.get("reason")=="Paper limit pending":
                row["reason"] = "Paper entry cancelled on settings change"
        state["pending"] = {}
        append(db,user.id,CYCLE,state)
    await db.commit()
    return await snapshot(db,user.id)


async def ready_requests(db, now):
    newest = select(func.max(ActivityLog.id)).where(ActivityLog.action == MANUAL).group_by(ActivityLog.user_id)
    rows = await db.execute(select(ActivityLog.user_id, ActivityLog.id, ActivityLog.details).where(ActivityLog.id.in_(newest)))
    for owner, request_id, details in rows:
        job = json.loads(details)
        if job["status"] == "queued" or (job["status"] == "running" and job["lease_until"] <= now.isoformat()):
            yield owner, request_id


@router.get("/history")
async def history(before: int | None = Query(default=None, gt=0), db=Depends(get_async_db), user=Depends(get_current_user), reviews_only: bool=False, include_cloud: bool=False, stage: Stage | None=None):
    actions = [REVIEW] if reviews_only else [CYCLE, REVIEW]
    if stage:
        actions.append(STAGE_OUTPUT + stage)
    if include_cloud:
        actions.append(LIVE)
    query = select(ActivityLog.id, ActivityLog.action, ActivityLog.details).where(
        ActivityLog.user_id == user.id, ActivityLog.action.in_(actions))
    if before is not None:
        query = query.where(ActivityLog.id < before)
    records = (await db.execute(query.order_by(ActivityLog.id.desc()).limit(21))).all()
    items = []
    for key, action, details in records[:20]:
        data = json.loads(details)
        state = data if action == CYCLE else data["state"]
        actionables = saved_summary(state) if action in (REVIEW, STAGE_OUTPUT+"actionables") else None
        items.append(dict(actionables_status=actionables["status"] if actionables else None, id=key, mode="Paper cycle" if action == CYCLE else data.get("mode","Manual review"),
                          at=data.get("finished_at") or (state.get("attempt") if state.get("status") == "failed" else None) or state.get("at"),
                          kite_captured_at=(state.get("kite_sync") or {}).get("captured_at"),
                          kite_holdings=(state.get("kite_sync") or {}).get("holdings_count"),
                          screen_status=state.get("screen_status"), score_status=state.get("score_status"),
                          status=state.get("status"), scored=sum(r.get("score") is not None for r in state.get("rows", [])),
                          candidates=len(state.get("setups", {})), entries=sum(bool(r.get("qty")) for r in state.get("rows", []))))
    return dict(items=items, next_before=items[-1]["id"] if len(records)>20 else None)


@router.get("/history/{record_id}")
async def history_record(record_id:int, db=Depends(get_async_db), user=Depends(get_current_user)):
    record = (await db.execute(select(ActivityLog.action, ActivityLog.details).where(
        ActivityLog.id == record_id, ActivityLog.user_id == user.id, ActivityLog.action.in_((CYCLE, REVIEW, LIVE, *(STAGE_OUTPUT + stage for stage in STAGES)))))).first()
    if not record:
        raise HTTPException(404, "Saved run unavailable")
    data = json.loads(record.details)
    if record.action == REVIEW:
        await restore_review_details(db, user.id, data)
    return data if record.action != CYCLE else dict(state=data, mode="Paper cycle")
