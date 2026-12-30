"""Read and publish run-scoped parameter CSVs through the authenticated console."""
import asyncio
from datetime import datetime, timezone
from hashlib import sha256
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from app.domains.auth.dependencies import get_current_user
from app.domains.mails import scorecard_wakeup
from app.domains.mails.completion_events import add_completion_event
from app.domains.mails.service import get_mail_preferences_from_session, update_mail_preferences_sync
from app.domains.runs.router import AUTO_REBALANCE_ACTIVE_STATUSES
from app.domains.runs.workflow_events import record
from app.infrastructure.database.session import get_async_db

from . import partial_parameter_handoff, run_parameter_work, screener_parameters as parameters, storage
from .csv_import_format import MAX_ROWS, read_csv
from .csv_imports import CsvFile, Portfolio, decode_upload
from .csv_scorecard_themes import CsvCardId
from .router import workflow
from .run_parameter_coverage import assess
from .storage import Stage, Workflow
from .universe import digest

router = APIRouter(prefix="/runs/scorecards/{portfolio}/screener-parameters", tags=["screener-parameters"])
Sequence = Annotated[int, Query(gt=0)]
MAX_RUN_CSV_BYTES = 8 * 1024 * 1024


class Capture(CsvFile):
    base_revision_id: int = Field(gt=0)
    waiting_run_only: bool = False
    content: str = Field(min_length=1, max_length=4 * ((MAX_RUN_CSV_BYTES + 2) // 3))


class TriggerPreference(BaseModel):
    enabled: bool


class ParameterPlan(BaseModel):
    cards: list[CsvCardId] = Field(default_factory=list, max_length=4)
    board_version: int | None = Field(default=None, ge=0)
    resume_saved: bool = False


@router.get("/gpt-trigger")
async def read_trigger(portfolio: Portfolio, response: Response, db=Depends(get_async_db),
                       user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    available = bool(scorecard_wakeup.recipient(user))
    enabled = available and await db.run_sync(
        lambda session: get_mail_preferences_from_session(session, user.id)[scorecard_wakeup.PREFERENCE]
    )
    return {"available": available, "enabled": enabled}


@router.put("/gpt-trigger")
async def update_trigger(portfolio: Portfolio, preference: TriggerPreference,
                         user=Depends(get_current_user)):
    if not scorecard_wakeup.recipient(user):
        raise HTTPException(403, "This account has no configured GPT trigger inbox.")
    await run_in_threadpool(update_mail_preferences_sync, user.id,
                            {scorecard_wakeup.PREFERENCE: preference.enabled})
    return {"available": True, "enabled": preference.enabled}


def baselines():
    return (
        storage.of_kind("revision"), Stage.summary_json["parameters_base_revision_id"].as_integer().is_(None),
    )


async def base_revision(db, owner, portfolio, sequence=None):
    query = select(Stage).join(Workflow).where(
        *baselines(),
        Workflow.user_id == owner, Workflow.portfolio == portfolio)
    if sequence is not None:
        query = query.where(Workflow.sequence == sequence)
    row = await db.scalar(query.order_by(Workflow.sequence.desc(), Stage.id.desc()).limit(1))
    if row is None:
        raise HTTPException(404, "No merged Stage 2 inputs are available for this run.")
    return storage.Document(row)


async def latest_for_source(db, original):
    """Resolve the latest enrichment of this exact baseline before Stage 3 starts."""
    if original.data.get("parameters_base_revision_id") is not None:
        return original
    row = await db.scalar(select(Stage).where(Stage.workflow_id == original.row.workflow_id,
        storage.of_kind("revision"), Stage.summary_json["parameters_base_revision_id"].as_integer() == original.id)
        .order_by(Stage.id.desc()).limit(1))
    return storage.Document(row) if row else original


def present(base, revision, request=None):
    manifest = revision.manifest
    status = handoff_status(revision, request)
    staged = (request.data.get("capture") or {}) if request and not status["uploaded"] else {}
    if staged:
        manifest = {**manifest, "run_parameters": {**manifest["run_parameters"],
                    "rows": request.data.get("collected") or staged["rows"],
                    "csv": {key: value for key, value in staged.items() if key != "rows"}}}
    return {"sequence": base.manifest["sequence"], "base_revision_id": base.id, "revision_id": revision.id,
            **parameters.dataset(manifest), **({"input_readiness": status} if "input_state" in status else {}),
            **({"analysis_only": True, "stage2_coverage": manifest["stage2_coverage"]}
               if manifest.get("analysis_only") else {})}


async def latest_workflow(db, parent):
    """Reject an older run even if a detached browser still reports it active."""
    newest = await db.scalar(select(Workflow.id).where(
        Workflow.user_id == parent.user_id, Workflow.portfolio == parent.portfolio
    ).order_by(Workflow.sequence.desc()).limit(1))
    return newest == parent.id


async def find_request(db, revision):
    base_id = revision.data.get("parameters_base_revision_id") or revision.id
    return await storage.by_key(db, "parameters_request", str(base_id),
                                workflow_id=revision.row.workflow_id, revision_id=base_id)


def handoff_status(revision, request):
    manifest = revision.manifest
    params = manifest.get("run_parameters", {})
    csv = params.get("csv")
    data = request.data if request else {}
    ready = bool(csv) and data.get("repair_revision") != revision.id
    result = {
        "revision_id": revision.id,
        "base_revision_id": revision.data.get("parameters_base_revision_id") or revision.id,
        "holdings_as_of": manifest.get("snapshot_at"),
        "uploaded": ready,
    }
    if ready:
        result["listing_breakdown"] = parameters.listing_breakdown(manifest)
    if request:
        result["requested_at"] = request.row.created_at.replace(tzinfo=timezone.utc).isoformat()
    if csv and csv.get("uploaded_at"):
        result["uploaded_at"] = csv["uploaded_at"]
    if run_parameter_work.managed(manifest):
        coverage = params.get("input_coverage") if ready else data.get("input_coverage")
        if coverage is None:
            capture = data.get("capture") or {}
            coverage = assess(manifest, capture.get("rows", params.get("rows", {})))
        state = ("partial" if coverage["unavailable"] else "ready") if ready else "recovering" if request else "waiting"
        result.update(input_state=state, coverage=coverage)
        if data.get("qualified_partial"):
            result["rule_recovery"] = {"planned": len(data.get("rule_preferences", {})),
                                       "saved": len(data.get("rule_receipts", {})), "legacy": False}
        if rule_plan := data.get("rule_plan"):
            result["rule_recovery"] = {"planned": len(rule_plan["cards"]), "saved": len(data.get("rule_receipts", {})),
                                       "legacy": bool(data.get("resume_saved"))}
        if data.get("dispatch_error"):
            result["dispatch_error"] = data["dispatch_error"]
    return result


@router.get("/pending")
async def pending_runs(portfolio: Portfolio, response: Response, db=Depends(get_async_db),
                       user=Depends(get_current_user)):
    """Expose account-owned waits to a worker using another browser session."""
    response.headers["Cache-Control"] = "private, no-store"
    latest = (select(Stage.workflow_id, func.max(Stage.id).label("id")).where(*baselines())
              .group_by(Stage.workflow_id).subquery())
    requested = Stage.summary_json["revision_id"].as_integer()
    requests = (await db.execute(select(Workflow.sequence, requested).select_from(Workflow)
        .join(Stage, Stage.workflow_id == Workflow.id)
        .join(latest, (latest.c.workflow_id == Workflow.id) & (latest.c.id == requested))
        .where(storage.of_kind("parameters_request"), Workflow.user_id == user.id,
               Workflow.portfolio == portfolio, Workflow.status.in_(set(AUTO_REBALANCE_ACTIVE_STATUSES) | partial_parameter_handoff.TERMINAL))
        .order_by(Workflow.sequence))).all()
    waiting = []
    for sequence, revision_id in requests:
        base = await storage.lookup(db, user.id, portfolio, "revision", revision_id)
        if base and not (await latest_for_source(db, base)).manifest["run_parameters"].get("csv"):
            request = await find_request(db, base)
            if request and request.data.get("capture"):
                continue
            parent = await db.get(Workflow, base.row.workflow_id)
            if base.manifest.get("analysis_only"):
                if (request and request.data.get("qualified_partial") is True
                        and request.data.get("manifest_sha256") == base.digest
                        and await partial_parameter_handoff.current(db, parent, base)):
                    waiting.append({"sequence": sequence, "base_revision_id": revision_id})
                continue
            if parent.status not in AUTO_REBALANCE_ACTIVE_STATUSES or not await latest_workflow(db, parent):
                continue
            if portfolio == "indmoney_us" and base.manifest.get("us_og_rule_capture"):
                continue   # The US workflow has a native parameter collector.
            waiting.append({"sequence": sequence, "base_revision_id": revision_id})
    return waiting


@router.post("/request")
async def request_run(portfolio: Portfolio, revision_id: Sequence, response: Response,
                      db=Depends(get_async_db), user=Depends(get_current_user), plan: ParameterPlan | None = None):
    response.headers["Cache-Control"] = "private, no-store"
    revision = await storage.lookup(db, user.id, portfolio, "revision", revision_id)
    if revision is None:
        raise HTTPException(404, "This Stage 2 revision is unavailable.")
    sequence = revision.manifest["sequence"]
    from app.domains.bottom_fishing.store import lock

    await lock(db, user.id)
    parent = await workflow(db, user.id, portfolio, sequence)
    base = await base_revision(db, user.id, portfolio, sequence)
    if revision.manifest.get("analysis_only"):
        if base.id not in (revision_id, revision.data.get("parameters_base_revision_id")):
            raise HTTPException(409, "This merge revision has been superseded.")
        request = await partial_parameter_handoff.request(db, user, parent, base)
        if not request:
            raise HTTPException(409, "No current qualified terminal partial merge.")
        result = handoff_status(await latest_for_source(db, base), request)
        await db.commit()
        return result
    if (base.id not in (revision_id, revision.data.get("parameters_base_revision_id"))
            or parent.status not in AUTO_REBALANCE_ACTIVE_STATUSES):
        raise HTTPException(409, "This run is no longer waiting for that Stage 2 revision.")
    if not base.manifest.get("run_parameters", {}).get("eligible"):
        raise HTTPException(422, "This run has no merged parameter rows.")
    if not await latest_workflow(db, parent):
        raise HTTPException(409, "This run has been superseded.")
    result = await ensure_normal_request(db, user, parent, base, plan)
    await db.commit()
    return result


async def ensure_normal_request(db, user, parent, base, plan=None):
    """Persist the request as part of the merge, or resume the exact same request.

    The merge calls this before commit; the existing authenticated request route
    uses the same path and can add its selected-card plan without a second wakeup.
    """
    from app.core.recovery import recovery_mode

    portfolio = parent.portfolio
    enriched = await latest_for_source(db, base)
    request = await find_request(db, base)
    managed = run_parameter_work.managed(base.manifest)
    accepted = enriched.manifest["run_parameters"].get("csv")
    if accepted and (not managed or not (plan and plan.cards)):
        return handoff_status(enriched, request)
    notify = request is None and not accepted and portfolio == "india"
    if request is None:
        request = await storage.append(db, parent.id, "parameters_request", str(base.id),
            {"manifest_sha256": base.digest, **({"strict_workflow_merge": True} if base.manifest.get("strict_workflow_merge") else {})}, revision_id=base.id)
        record(db, parent.id, "parameters.inputs_ready", "parameters", status="ready",
               base_revision_id=base.id, request_id=request.id, manifest_sha256=base.digest,
               listings=base.manifest["run_parameters"]["eligible"], analysis_only=False)
    new_plan = managed and plan and plan.cards and not request.data.get("rule_plan")
    if new_plan:
        from .board import read_board

        board = await read_board(db, user.id, portfolio)
        if plan.board_version != board["version"] or not set(plan.cards) <= set(board["enabled"]):
            raise HTTPException(409, "The rule scorecard selection changed. Refresh the workflow board.")
        details = {**request.data, "rule_plan": {
            "cards": list(dict.fromkeys(plan.cards)), "board_version": plan.board_version,
        }}
        if plan.resume_saved and accepted:
            details["resume_saved"] = True
            params = enriched.manifest["run_parameters"]
            previous_attempt = await db.scalar(select(Stage.id).where(Stage.workflow_id == parent.id,
                storage.of_kind("attempt", enriched.id)).limit(1))
            if not previous_attempt and not params.get("input_coverage") and assess(enriched.manifest, params["rows"])["unavailable"]:
                details["repair_revision"] = enriched.id
        request.row.summary_json = details
    if managed and not recovery_mode() and (not accepted or new_plan):
        await run_parameter_work.enqueue(db, user.id, base, immediate=bool(accepted))
    if notify and scorecard_wakeup.recipient(user) and await db.run_sync(
        lambda session: get_mail_preferences_from_session(session, user.id)[scorecard_wakeup.PREFERENCE]
    ):
        add_completion_event(db.sync_session, user_id=user.id, resource_id=parent.id,
                             payload={"kind": scorecard_wakeup.KIND, "base_revision_id": base.id})
        record(db, parent.id, "parameters.wakeup_queued", "parameters",
               request_id=request.id, revision_id=base.id)
    return handoff_status(enriched, request)


@router.get("")
async def read_run(portfolio: Portfolio, response: Response, sequence: Sequence | None = None,
                   db=Depends(get_async_db), user=Depends(get_current_user)):
    from . import og_saved_recovery

    response.headers["Cache-Control"] = "private, no-store"
    base = await base_revision(db, user.id, portfolio, sequence)
    source = await latest_for_source(db, base)
    receipt = await find_request(db, base)
    result = present(base, source, receipt)
    if partial_parameter_handoff.qualified(base.manifest):
        from .india_run_technicals import partial_indicator_stocks

        rows = source.manifest.get("run_parameters", {}).get("rows", {})
        missing = (partial_indicator_stocks(source.manifest, rows) if portfolio == "india"
                   else assess(source.manifest, rows)["unavailable"])
        if missing:
            parent = await db.get(Workflow, base.row.workflow_id)
            if await partial_parameter_handoff.saved_final(db, parent, base, source, receipt):
                result["saved_recovery"] = {"available": True}
    elif recovery := await og_saved_recovery.status(db, base, source):
        result["saved_recovery"] = recovery
    return result


@router.post("/recover-saved", status_code=202)
async def recover_saved_run(portfolio: Portfolio, sequence: Sequence, request: Request, response: Response,
                            db=Depends(get_async_db), user=Depends(get_current_user)):
    from app.domains.bottom_fishing.store import lock
    from . import og_saved_recovery

    response.headers["Cache-Control"] = "private, no-store"
    await lock(db, user.id)
    parent = await workflow(db, user.id, portfolio, sequence)
    base = await base_revision(db, user.id, portfolio, sequence)
    source = await latest_for_source(db, base)
    if partial_parameter_handoff.qualified(base.manifest):
        receipt = await find_request(db, base)
        revision, status = await partial_parameter_handoff.recover_saved(db, parent, base, source, receipt)
        result = present(base, revision, receipt)
        result["saved_recovery"] = status
        await db.commit()
        return result
    await og_saved_recovery.queue(db, parent, base, source)
    result = present(base, source, await find_request(db, base))
    result["saved_recovery"] = await og_saved_recovery.status(db, base, source)
    await db.commit()
    request.app.state.screener_wake.set()
    return result


@router.get("/ready")
async def readiness(portfolio: Portfolio, revision_id: Sequence, response: Response,
                    db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    base = await storage.lookup(db, user.id, portfolio, "revision", revision_id)
    if not base:
        raise HTTPException(404, "This Stage 2 revision is unavailable.")
    request = await find_request(db, base)
    if request and request.data.get("resume_saved") and base.data.get("parameters_base_revision_id"):
        base = await storage.lookup(db, user.id, portfolio, "revision", base.data["parameters_base_revision_id"])
        if not base:
            raise HTTPException(404, "The original merged input revision is unavailable.")
    selected = await latest_for_source(db, base)
    return handoff_status(selected, request)


@router.post("", status_code=201)
async def publish_run(portfolio: Portfolio, sequence: Sequence, body: Capture, response: Response,
                      db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    filename, raw = decode_upload(body)
    from app.domains.bottom_fishing.store import lock

    await lock(db, user.id)
    parent = await workflow(db, user.id, portfolio, sequence)
    base = await base_revision(db, user.id, portfolio, sequence)
    if body.base_revision_id != base.id:
        raise HTTPException(409, "The merged Stage 2 inputs changed. Reload this run before publishing.")
    request = await find_request(db, base)
    active = parent.status in AUTO_REBALANCE_ACTIVE_STATUSES
    partial = base.manifest.get("analysis_only") is True
    if not partial and request and not await latest_workflow(db, parent):
        raise HTTPException(409, "This run has been superseded.")
    if not partial and (body.waiting_run_only or (request and request.data.get("strict_workflow_merge"))) and (not active or not request):
        raise HTTPException(409, "This run is no longer waiting for a parameter CSV.")
    try:
        headers, records, _ = await asyncio.to_thread(read_csv, raw, max_bytes=MAX_RUN_CSV_BYTES,
                                                       max_rows=max(MAX_ROWS, len(base.manifest["stocks"])))
        as_of, rows = await asyncio.to_thread(parameters.upload_rows, base.manifest, headers, records)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    if not partial and base.manifest.get("strict_workflow_merge"):
        from .partial_parameter_handoff import validate_capture_time

        validate_capture_time(base, as_of)
    if partial:
        revision = await partial_parameter_handoff.publish(db, parent, base, request, filename, raw, as_of, rows)
    elif active and run_parameter_work.managed(base.manifest) and (request or base.manifest["run_parameters"].get("eligible")):
        if request is None:
            request = await storage.append(db, parent.id, "parameters_request", str(base.id), {}, revision_id=base.id)
        revision = await stage_capture(db, user.id, base, request, filename, raw, as_of, rows)
    else:
        revision = await save_capture(db, base, filename, raw, as_of, rows, waiting_only=body.waiting_run_only)
    result = present(base, revision, request)
    await db.commit()
    return result


async def stage_capture(db, owner, base, request, filename, raw, as_of, rows):
    content_hash = sha256(raw).hexdigest()
    latest = await latest_for_source(db, base)
    if latest.id != base.id:
        if latest.manifest["run_parameters"]["csv"]["content_sha256"] == content_hash:
            return latest
        raise HTTPException(409, "This workflow already has a frozen Stage 3 input revision.")
    previous = request.data.get("capture")
    if previous:
        if previous["content_sha256"] == content_hash:
            return latest
        if previous["data_as_of"] >= as_of:
            raise HTTPException(409, "This run already has a CSV with the same or a later capture time.")
    coverage = assess(base.manifest, rows)
    if coverage["unavailable"]:
        request.row.summary_json = {**request.data, "collected": {}, "input_coverage": coverage,
            "capture": {"filename": filename, "source": "Run parameters CSV", "rows": rows, "records": len(rows), "content_sha256": content_hash,
                        "data_as_of": as_of, "uploaded_at": datetime.now(timezone.utc).isoformat()}}
        record(db, base.row.workflow_id, "parameters.capture_saved", "parameters", revision_id=base.id,
               listings=len(rows), missing=len(coverage["unavailable"]))
    else:
        latest = await save_capture(db, base, filename, raw, as_of, rows, waiting_only=True, input_coverage=coverage)
        request.row.summary_json = {key: value for key, value in request.data.items()
                                    if key not in ("capture", "collected", "input_coverage")}
    if coverage["unavailable"] or request.data.get("rule_plan"):
        await run_parameter_work.enqueue(db, owner, base, immediate=True)
    return latest


async def save_capture(db, base, filename, raw, as_of, rows, *, waiting_only=False, source="Run parameters CSV",
                       content_hash=None, input_coverage=None, repair_revision=None, manifest_base=None):
    """Publish a validated capture while the caller holds the workflow lock."""
    content_hash = content_hash or sha256(raw).hexdigest()
    latest = await latest_for_source(db, base)
    previous = latest.manifest.get("run_parameters", {}).get("csv")
    if previous and repair_revision != latest.id:
        if previous["content_sha256"] == content_hash:
            return latest
        if waiting_only:
            raise HTTPException(409, "A parameter CSV was already published for this run.")
        if previous["data_as_of"] >= as_of:
            raise HTTPException(409, "This run already has a CSV with the same or a later capture time.")

    now = datetime.now(timezone.utc)
    source_manifest = manifest_base if manifest_base is not None else base.manifest
    cutoff = max(datetime.fromisoformat(source_manifest["as_of"]), datetime.fromisoformat(as_of)).isoformat()
    if base.manifest["market"] == "india" and input_coverage is None:
        from .india_run_technicals import backfill

        rows = await backfill(db, base.manifest, rows, as_of)
    manifest = {**source_manifest, "as_of": cutoff, "run_parameters": {
        "sources": parameters.selected_sources(source_manifest), "eligible": len(rows), "rows": rows,
        **({"input_coverage": input_coverage} if input_coverage is not None else {}),
        "csv": {"filename": filename, "source": source, "records": len(rows),
                "data_as_of": as_of, "uploaded_at": now.isoformat(), "content_sha256": content_hash,
                **({"recovered_from": repair_revision} if repair_revision else {})},
    }}
    if source_manifest.get("strategy", "og") == "og":
        from .protective_shadow import freeze_shadow

        manifest["stocks"] = await freeze_shadow(db, manifest)
        from .og_sizing_price import freeze_prices

        manifest["stocks"] = await freeze_prices(db, manifest)
    return await storage.append(db, base.row.workflow_id, "revision", f"parameters-{base.id}-{content_hash}", {
        "manifest": manifest, "digest": digest(manifest), "parameters_base_revision_id": base.id,
    })
