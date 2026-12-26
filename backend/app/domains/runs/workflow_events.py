"""Durable workflow actions and provider attempts, joined by owned run identity."""

from collections import Counter
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import String, and_, cast, func, literal, or_, select, union_all

from app.domains.api_usage.models import ApiUsageAttemptEvent as ProviderEvent
from app.domains.jobs.models import Job
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow
from app.domains.runs.models import AutoRebalanceWorkflowEvent as Event
from app.domains.runs.models import Run, RunJob


def record(db, workflow_id: int, event_type: str, stage: str | None = None, *, observation_id=None, **details):
    """Append scalar facts and references within the transaction that owns the action."""
    db.add(Event(workflow_id=workflow_id, event_type=event_type, stage=stage, observation_id=observation_id,
                 recorded_at=datetime.now(timezone.utc),
                 details={name: value for name, value in details.items() if value is not None}))


class BrowserObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observation_id: UUID
    kind: Literal["retry", "basket", "actionables"]
    stage: Literal["screeners", "swing", "parameters", "scorecards", "merge", "actionables", "basket"]
    operation: Literal["screener_dispatch", "screener_results", "swing_dispatch", "parameters_request",
                       "parameters_readiness", "scorecard_dispatch", "scorecard_result"] | None = None
    status: Literal["waiting", "provisional", "ready", "failed", "identity_mismatch"] | None = None
    attempt: Annotated[int, Field(ge=1, le=100_000)] | None = None
    delay_ms: Annotated[int, Field(ge=0, le=60_000)] | None = None
    revision_id: Annotated[int, Field(gt=0)] | None = None
    final_id: Annotated[int, Field(gt=0)] | None = None
    listings: Annotated[int, Field(ge=0, le=100_000)] | None = None
    drafts: Annotated[int, Field(ge=0, le=100_000)] | None = None
    pending: Annotated[int, Field(ge=0, le=1000)] | None = None


async def save_observation(db, owner: int, portfolio: str, sequence: int, body: BrowserObservation):
    workflow_id = await db.scalar(select(Workflow.id).where(
        Workflow.user_id == owner, Workflow.portfolio == portfolio, Workflow.sequence == sequence,
    ).with_for_update())
    if workflow_id is None:
        raise HTTPException(404, "No saved workflow record for this run.")
    observation_id = str(body.observation_id)
    existing = await db.scalar(select(Event.id).where(
        Event.workflow_id == workflow_id, Event.observation_id == observation_id,
    ))
    if existing is None:
        record(db, workflow_id, "browser." + body.kind, body.stage, observation_id=observation_id,
               **body.model_dump(exclude={"observation_id", "kind", "stage"}, exclude_none=True))
    await db.commit()


def stage_facts(stage):
    summary = stage.summary_json or {}
    return {
        "status": stage.status, "run_id": stage.run_id, "job_id": stage.job_id,
        "started_at": stage.started_at.isoformat() if stage.started_at else None,
        "finished_at": stage.completed_at.isoformat() if stage.completed_at else None,
        "has_diagnostic": bool(stage.error_message),
        **{key: summary[key] for key in (
            "portfolio_stock_count", "snapshot_id", "recommended_stocks", "common_stocks",
            "total_llms", "completed_llms", "passed_llms", "partial_llms", "failed_llms",
        ) if type(summary.get(key)) is int},
    }


def record_artifact(db, row, kind: str):
    """Reference existing immutable inputs and outputs without duplicating their contents."""
    data = row.summary_json
    parent = data.get("revision_id")
    details = {"record_id": row.id, "revision_id": parent}
    if kind == "portfolio_snapshot":
        snapshot = data["snapshot"]
        record(db, row.workflow_id, "portfolio.snapshot_saved", "sync", **details,
               snapshot_id=snapshot["id"], snapshot_at=snapshot["captured_at"],
               holdings=snapshot["holdings_count"], available_margin_present=snapshot["available_margin"] is not None)
    elif kind == "revision":
        manifest = data.get("manifest") or {}
        csv = (manifest.get("run_parameters") or {}).get("csv")
        if csv:
            record(db, row.workflow_id, "parameters.accepted", "parameters", **details,
                   base_revision_id=data.get("parameters_base_revision_id"),
                   capture_at=csv.get("data_as_of"), rows=csv.get("records"),
                   content_sha256=csv.get("content_sha256"), manifest_sha256=data.get("digest"))
            return
        listings, unresolved, sources = (manifest.get(key) for key in ("stocks", "unresolved", "screener_runs"))
        record(db, row.workflow_id, "merge.saved", "merge", **details,
               strategy=manifest.get("strategy"), snapshot_id=manifest.get("snapshot_id"),
               snapshot_at=manifest.get("snapshot_at"), manifest_sha256=data.get("digest"),
               listings=len(listings) if isinstance(listings, list) else None,
               unresolved=len(unresolved) if isinstance(unresolved, list) else None,
               swing_job_ids=manifest.get("swing_job_ids"),
               screener_run_ids=list(sources) if isinstance(sources, dict) else None)
    elif kind == "final":
        result = data.get("result") or {}
        rows = [entry for entry in (result.get("rows") or ()) if isinstance(entry, dict)]
        pending = result.get("pending_cards", [])
        record(db, row.workflow_id, "actionables.saved", "actionables", **details,
               provisional=bool(pending), pending_cards=pending, attempts=result.get("attempts"),
               source_runs=result.get("source_runs"), effective_weights=result.get("available_weights"),
               formula_version=(result.get("policy") or {}).get("formula_version"),
               listings=len(rows), scored=sum(row.get("final") is not None for row in rows),
               eligible=sum(bool(row.get("trade_eligible")) for row in rows),
               coverage=dict(Counter(row.get("status") or "unavailable" for row in rows)),
               actions=dict(Counter(row.get("action") or "unavailable" for row in rows)))
    else:
        event_type, stage = {
            "attempt": ("scorecard.attempt_created", data.get("card")),
            "packet": ("evidence.saved", "scorecards"),
            "technical_work": ("recovery.created", "technical"),
            "pair_work": ("recovery.created", "pairwise"),
            "rebalance_observation": ("evidence.saved", "rebalance"),
            "parameters_request": ("parameters.requested", "parameters"),
            "fresh_scan_request": ("fresh_scan.requested", "csv"),
            "protective_shadow": ("protective.shadow_saved", "scorecards"),
        }[kind]
        record(db, row.workflow_id, event_type, stage, **details, requested_at=data.get("requested_at"))


def _key(row):
    return row.occurred_at.isoformat() + "|" + row.source + "|" + row.key


def _cursor(value):
    try:
        time, source, key = value.split("|")
        if source not in {"workflow", "provider"} or not key or len(key) > 36:
            raise ValueError
        return datetime.fromisoformat(time), source, key
    except ValueError as exc:
        raise HTTPException(422, "Invalid workflow event cursor.") from exc


def _provider_details(event):
    details = {name: getattr(event, name) for name in (
        "attempt_id", "job_id", "run_id", "sample_id", "job_attempt", "phase", "status",
        "parent_attempt_id", "retry_of_attempt_id", "duplicate_of_attempt_id",
        "requested_provider", "requested_model", "actual_provider", "actual_model",
        "http_status", "error_type", "latency_ms", "finish_reason", "instrumentation_scope",
        "prompt_hash", "evidence_hash", "schema_hash", "search_result_count",
        "tariff_estimated_cost_usd", "tariff_version",
    )}
    usage = event.reported_usage or {}
    details.update({key: usage[key] for key in ("input_tokens", "output_tokens", "cache_read_input_tokens")
                    if type(usage.get(key)) is int})
    return {key: value for key, value in details.items() if value is not None}


async def list_events(db, owner: int, portfolio: str, sequence: int, before: str | None, limit: int,
                      *, search: str | None = None, stage: str | None = None, source_filter: str | None = None):
    workflow_id = await db.scalar(select(Workflow.id).where(
        Workflow.user_id == owner, Workflow.portfolio == portfolio, Workflow.sequence == sequence,
    ))
    if workflow_id is None:
        raise HTTPException(404, "No saved workflow record for this run.")

    # A provider may begin before the browser links its job to the stage. Use
    # owned job or RunJob membership as stronger evidence than a time window.
    direct_jobs = select(Job.id).where(Job.user_id == owner, Job.auto_rebalance_portfolio == portfolio,
                                       Job.auto_rebalance_sequence == sequence)
    run_jobs = select(RunJob.job_id).join(Run, Run.id == RunJob.run_id).where(
        Run.user_id == owner, Run.auto_rebalance_portfolio == portfolio, Run.auto_rebalance_sequence == sequence,
    )
    workflow_query = select(Event.recorded_at.label("occurred_at"), literal("workflow").label("source"),
                            cast(Event.id, String).label("key")).where(Event.workflow_id == workflow_id)
    provider_query = select(func.coalesce(ProviderEvent.finished_at, ProviderEvent.started_at),
                            literal("provider"), ProviderEvent.event_id).where(
        ProviderEvent.user_id == owner, or_(ProviderEvent.workflow_id == str(workflow_id),
                                          ProviderEvent.job_id.in_(direct_jobs), ProviderEvent.job_id.in_(run_jobs)))
    if stage:
        workflow_query = workflow_query.where(Event.stage == stage)
        provider_query = provider_query.where(ProviderEvent.stage == stage)
    if search:
        needle = search.strip().lower()
        if needle:
            def contains(column):
                return func.lower(cast(column, String)).contains(needle, autoescape=True)
            workflow_query = workflow_query.where(or_(contains(Event.event_type), contains(Event.stage),
                                                       contains(Event.details)))
            provider_query = provider_query.where(or_(*(contains(getattr(ProviderEvent, name)) for name in (
                "event_id", "attempt_id", "job_id", "run_id", "event_kind", "stage", "phase", "status",
                "requested_provider", "actual_provider", "http_status", "error_type"))))
    if source_filter == "workflow":
        provider_query = provider_query.where(literal(False))
    elif source_filter == "provider":
        workflow_query = workflow_query.where(literal(False))
    keys = union_all(workflow_query, provider_query).subquery()
    time, source, key = keys.c.occurred_at, keys.c.source, keys.c.key
    query = select(keys)
    if before:
        last_time, last_source, last_key = _cursor(before)
        query = query.where(or_(time < last_time, and_(time == last_time,
            or_(source < last_source, and_(source == last_source, key < last_key)))))
    ordered = (await db.execute(query.order_by(time.desc(), source.desc(), key.desc()).limit(limit + 1))).all()
    page = ordered[:limit]
    workflow_keys = [int(row.key) for row in page if row.source == "workflow"]
    provider_keys = [row.key for row in page if row.source == "provider"]
    events = {str(row.id): row for row in await db.scalars(select(Event).where(
        Event.workflow_id == workflow_id, Event.id.in_(workflow_keys),
    ))} if workflow_keys else {}
    provider = {row.event_id: row for row in await db.scalars(select(ProviderEvent).where(
        ProviderEvent.user_id == owner, ProviderEvent.event_id.in_(provider_keys),
    ))} if provider_keys else {}
    items = []
    for row in page:
        item = {"id": row.key, "source": row.source,
                "occurred_at": row.occurred_at.replace(tzinfo=timezone.utc) if row.occurred_at.tzinfo is None else row.occurred_at}
        if row.source == "workflow" and (event := events.get(row.key)):
            items.append({**item, "type": event.event_type, "stage": event.stage, "details": event.details})
        elif row.source == "provider" and (event := provider.get(row.key)):
            items.append({**item, "type": "provider." + event.event_kind,
                          "stage": event.stage, "details": _provider_details(event)})
    return {"portfolio": portfolio, "sequence": sequence, "workflow_id": workflow_id, "items": items,
            "next_before": _key(page[-1]) if len(ordered) > limit else None}
