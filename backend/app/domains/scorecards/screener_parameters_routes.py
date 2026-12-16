"""Read and publish run-scoped parameter CSVs through the authenticated console."""
import asyncio
import json
from datetime import datetime, timezone
from hashlib import sha256
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog
from app.domains.mails import scorecard_wakeup
from app.domains.mails.completion_events import add_completion_event
from app.domains.mails.service import get_mail_preferences_from_session, update_mail_preferences_sync
from app.domains.runs.router import AUTO_REBALANCE_ACTIVE_STATUSES
from app.domains.runs.workflow_events import record
from app.infrastructure.database.session import get_async_db

from . import screener_parameters as parameters, storage
from .csv_import_format import MAX_ROWS, read_csv
from .csv_imports import CsvFile, Portfolio, decode_upload
from .router import workflow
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


def present(base, revision):
    return {"sequence": base.manifest["sequence"], "base_revision_id": base.id, "revision_id": revision.id,
            **parameters.dataset(revision.manifest)}


async def find_request(db, revision):
    base_id = revision.data.get("parameters_base_revision_id") or revision.id
    return await storage.by_key(db, "parameters_request", str(base_id),
                                workflow_id=revision.row.workflow_id, revision_id=base_id)


def handoff_status(revision, request):
    csv = revision.manifest.get("run_parameters", {}).get("csv")
    result = {"revision_id": revision.id, "uploaded": bool(csv)}
    if request:
        result["requested_at"] = request.row.created_at.replace(tzinfo=timezone.utc).isoformat()
    if csv and csv.get("uploaded_at"):
        result["uploaded_at"] = csv["uploaded_at"]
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
               Workflow.portfolio == portfolio, Workflow.status.in_(AUTO_REBALANCE_ACTIVE_STATUSES))
        .order_by(Workflow.sequence))).all()
    waiting = []
    for sequence, revision_id in requests:
        base = await storage.lookup(db, user.id, portfolio, "revision", revision_id)
        if base and not (await latest_for_source(db, base)).manifest["run_parameters"].get("csv"):
            if portfolio == "indmoney_us" and base.manifest.get("us_og_rule_capture"):
                from .us_run_parameters import queued

                if await queued(db, user.id, base):
                    continue
            waiting.append({"sequence": sequence, "base_revision_id": revision_id})
    return waiting


@router.post("/request")
async def request_run(portfolio: Portfolio, revision_id: Sequence, response: Response,
                      db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    revision = await storage.lookup(db, user.id, portfolio, "revision", revision_id)
    if revision is None:
        raise HTTPException(404, "This Stage 2 revision is unavailable.")
    sequence = revision.manifest["sequence"]
    parent = await workflow(db, user.id, portfolio, sequence)
    base = await base_revision(db, user.id, portfolio, sequence)
    if base.id != revision_id or parent.status not in AUTO_REBALANCE_ACTIVE_STATUSES:
        raise HTTPException(409, "This run is no longer waiting for that Stage 2 revision.")
    if not base.manifest.get("run_parameters", {}).get("eligible"):
        raise HTTPException(422, "This run has no merged parameter rows.")
    enriched = await latest_for_source(db, base)
    request = await find_request(db, base)
    if enriched.manifest["run_parameters"].get("csv"):
        return handoff_status(enriched, request)
    if request is None:
        request = await storage.append(db, parent.id, "parameters_request", str(base.id), {}, revision_id=base.id)
        if portfolio == "indmoney_us" and base.manifest.get("us_og_rule_capture"):
            from .screener_runs import PENDING
            from .us_run_parameters import RESOURCE

            db.add(ActivityLog(user_id=user.id, resource_id=parent.id, resource_type=RESOURCE, action=PENDING,
                details=json.dumps(dict(status="queued", market="us", workflow_id=parent.id,
                                        us_parameter_revision=base.id))))
        elif scorecard_wakeup.recipient(user) and await db.run_sync(
            lambda session: get_mail_preferences_from_session(session, user.id)[scorecard_wakeup.PREFERENCE]
        ):
            add_completion_event(db.sync_session, user_id=user.id, resource_id=parent.id,
                                 payload={"kind": scorecard_wakeup.KIND, "base_revision_id": base.id})
            record(db, parent.id, "parameters.wakeup_queued", "parameters",
                   request_id=request.id, revision_id=base.id)
    result = handoff_status(base, request)
    await db.commit()
    return result


@router.get("")
async def read_run(portfolio: Portfolio, response: Response, sequence: Sequence | None = None,
                   db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    base = await base_revision(db, user.id, portfolio, sequence)
    return present(base, await latest_for_source(db, base))


@router.get("/ready")
async def readiness(portfolio: Portfolio, revision_id: Sequence, response: Response,
                    db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    base = await storage.lookup(db, user.id, portfolio, "revision", revision_id)
    if not base:
        raise HTTPException(404, "This Stage 2 revision is unavailable.")
    selected = await latest_for_source(db, base)
    return handoff_status(selected, await find_request(db, base))


@router.post("", status_code=201)
async def publish_run(portfolio: Portfolio, sequence: Sequence, body: Capture, response: Response,
                      db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    filename, raw = decode_upload(body)
    parent = await workflow(db, user.id, portfolio, sequence)
    base = await base_revision(db, user.id, portfolio, sequence)
    if body.base_revision_id != base.id:
        raise HTTPException(409, "The merged Stage 2 inputs changed. Reload this run before publishing.")
    if body.waiting_run_only and (parent.status not in AUTO_REBALANCE_ACTIVE_STATUSES or not await storage.by_key(
        db, "parameters_request", str(base.id), workflow_id=parent.id, revision_id=base.id,
    )):
        raise HTTPException(409, "This run is no longer waiting for a parameter CSV.")
    try:
        headers, records, _ = await asyncio.to_thread(read_csv, raw, max_bytes=MAX_RUN_CSV_BYTES,
                                                       max_rows=max(MAX_ROWS, len(base.manifest["stocks"])))
        as_of, rows = await asyncio.to_thread(parameters.upload_rows, base.manifest, headers, records)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    revision = await save_capture(db, base, filename, raw, as_of, rows, waiting_only=body.waiting_run_only)
    result = present(base, revision)
    await db.commit()
    return result


async def save_capture(db, base, filename, raw, as_of, rows, *, waiting_only=False, source="Run parameters CSV"):
    """Publish a validated capture while the caller holds the workflow lock."""
    content_hash = sha256(raw).hexdigest()
    latest = await latest_for_source(db, base)
    previous = latest.manifest.get("run_parameters", {}).get("csv")
    if previous:
        if previous["content_sha256"] == content_hash:
            return latest
        if waiting_only:
            raise HTTPException(409, "A parameter CSV was already published for this run.")
        if previous["data_as_of"] >= as_of:
            raise HTTPException(409, "This run already has a CSV with the same or a later capture time.")

    now = datetime.now(timezone.utc)
    cutoff = max(datetime.fromisoformat(base.manifest["as_of"]), datetime.fromisoformat(as_of)).isoformat()
    if base.manifest["market"] == "india":
        from .india_run_technicals import backfill

        rows = await backfill(db, base.manifest, rows, as_of)
    manifest = {**base.manifest, "as_of": cutoff, "run_parameters": {
        "sources": parameters.selected_sources(base.manifest), "eligible": len(rows), "rows": rows,
        "csv": {"filename": filename, "source": source, "records": len(rows),
                "data_as_of": as_of, "uploaded_at": now.isoformat(), "content_sha256": content_hash},
    }}
    return await storage.append(db, base.row.workflow_id, "revision", f"parameters-{base.id}-{content_hash}", {
        "manifest": manifest, "digest": digest(manifest), "parameters_base_revision_id": base.id,
    })
