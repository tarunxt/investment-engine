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
from app.domains.runs.log_safety import partial_source_receipts, safe_details, severity
from app.domains.runs.log_archive import ENCODING, matches_search, unpack


def record(db, workflow_id: int, event_type: str, stage: str | None = None, *, observation_id=None, **details):
    """Append scalar facts and references within the transaction that owns the action."""
    db.add(Event(workflow_id=workflow_id, event_type=event_type, stage=stage, observation_id=observation_id,
                 recorded_at=datetime.now(timezone.utc),
                 details=safe_details(details, workflow_id=workflow_id, stage=stage, write=True)))


def record_listing_batches(db, workflow_id, event_type, stage, *, listings, **refs):
    """Bound each event without arbitrarily truncating the overall roster.
    
    Each batch points to the same immutable capture/recovery evidence. There is
    no provider fetch or new transaction; batch rows are added to the owning
    transaction and the underlying full result remains separately authoritative.
    """
    size = 12
    total = len(listings)
    batches = (total + size - 1) // size
    for offset in range(0, total, size):
        record(db, workflow_id, event_type, stage, **refs,
               batch_index=offset // size + 1, batch_count=batches,
               coverage_count=total, listing_coverage=listings[offset:offset + size])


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
        "record_id": stage.id,
        **({"error_code": "stage_diagnostic_present"} if stage.error_message else {}),
        **{key: summary[key] for key in (
            "portfolio_stock_count", "snapshot_id", "recommended_stocks", "common_stocks",
            "total_llms", "completed_llms", "passed_llms", "partial_llms", "failed_llms",
        ) if type(summary.get(key)) is int},
    }


# Exact deterministic reasons from final.calculate_final/rebalance_sizing.
# Never persist a raw payload or arbitrary exception/message in this receipt.
_SIZING_CODES = {
    "PARTIAL / ANALYSIS-ONLY — failed Stage 2 sources; no executable orders": "partial_analysis_only_no_orders",
    "Hold": "hold", "Subject to broker order checks": "broker_order_checks_pending",
    "Technical evidence incomplete or execution constrained": "technical_evidence_constrained",
    "Incomplete positive-weight scores": "incomplete_positive_weight_scores",
    "Position unavailable": "position_unavailable",
    "No position to sell": "no_position_to_sell",
    "Rebalance buy sizing unavailable": "rebalance_buy_sizing_unavailable",
    "Suggested quantity unavailable": "suggested_quantity_unavailable",
    "Reversal entry needs a qualified support setup and breakout": "reversal_setup_unqualified",
    "Incomplete scorecard evidence": "incomplete_scorecard_evidence",
    "Incomplete core scorecard evidence": "incomplete_core_scorecard_evidence",
    "Unknown market sizing policy": "unknown_market_sizing_policy",
    "Portfolio totals do not reconcile; refresh the complete INDmoney snapshot before trade sizing.": "us_snapshot_not_reconciled",
    "Existing US holding identities are not fully reconciled; review-only output.": "us_holding_identity_unresolved",
    "Verified decision-session price unavailable": "verified_price_unavailable",
    "Position currency differs from the verified decision-session price": "currency_mismatch",
    "Settled holdings unavailable": "settled_holdings_unavailable",
    "Full exit needs settled holdings at the market precision": "full_exit_unsettled",
    "Review settled holdings by broker venue before selling": "broker_venue_review_required",
    "Below the market quantity increment": "quantity_below_increment",
    "No eligible allocation action": "no_eligible_action",
    "Verified spendable cash unavailable": "verified_cash_unavailable",
    "Verified portfolio valuation unavailable": "verified_valuation_unavailable",
    "Issuer already assigned to a higher-ranked listing": "issuer_already_assigned",
    "Issuer exposure cap reached": "issuer_cap_reached",
    "Market order minimum exceeds issuer exposure headroom": "minimum_exceeds_issuer_headroom",
    "Positive allocation weight unavailable": "allocation_weight_unavailable",
    "Allocation below the market order minimum after cash and exposure limits": "allocation_below_minimum",
}


def actionable_listing_receipts(rows):
    """Only saved rule outcomes and provenance timestamps, never personal amounts."""
    import math

    result = []
    for row in rows:
        if not isinstance(row.get("listing"), str):
            continue
        reason = row.get("sizing_reason")
        code = _SIZING_CODES.get(reason) if isinstance(reason, str) else None
        if code is None and isinstance(reason, str):
            if reason.startswith("Missing Stage 3 inputs: "):
                code = "missing_stage3_inputs"
            elif reason.startswith("Technical alias already represented by "):
                code = "technical_alias_already_represented"
        value = row.get("suggested_units")
        allocation = ("zero" if value == 0 else "positive") if (
            type(value) in (int, float) and 0 <= value <= 10**15 and math.isfinite(value)) else "unavailable"
        plan = row.get("sizing_plan") or {}
        if not isinstance(plan, dict):
            plan = {}
        result.append({
            "listing": row["listing"], "status": row.get("status") if row.get("status") in ("Complete", "Provisional", "Unassessed") else None,
            "action": row.get("action") if row.get("action") in ("Hold", "Buy New", "Add more", "Trim", "Sell All") else None,
            "analysis_only": row.get("analysis_only") is True,
            "analysis_action": row.get("analysis_action") if row.get("analysis_only") is True and row.get("analysis_action") in ("Hold", "Buy New", "Add more", "Trim", "Sell All") else None,
            "allocation_state": allocation,
            "trade_eligible": row.get("trade_eligible") is True,
            "reason": (code or "sizing_reason_unclassified") if reason else "sizing_reason_unavailable",
            **({"sizing_reason": reason} if code in _SIZING_CODES.values() else {}),
            "sizing_version": plan.get("version"), "currency": plan.get("currency"),
            "price_as_of": plan.get("price_as_of"), "cash_as_of": plan.get("cash_as_of"),
        })
    return result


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
    elif kind == "fresh_scan_recovery":
        record(db, row.workflow_id, "fresh_scan.recovery_requested", data["scan"],
               **details, request_id=row.id, retry_of_request_id=data["retry_of_request_id"],
               requested_at=data["requested_at"])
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
        partial = manifest.get("analysis_only") is True
        coverage = manifest.get("stage2_coverage") or {} if partial else {}
        if not isinstance(coverage, dict):
            coverage = {}
        record(db, row.workflow_id, "merge.saved", "merge", **details,
               status="completed" if isinstance(listings, list) and listings else "blocked", analysis_only=partial,
               reason="partial_source_coverage" if partial else None,
               successful_sources=coverage.get("successful"), failed_sources=coverage.get("failed"),
               strategy=manifest.get("strategy"), snapshot_id=manifest.get("snapshot_id"),
               snapshot_at=manifest.get("snapshot_at"), manifest_sha256=data.get("digest"),
               listings=len(listings) if isinstance(listings, list) else None,
               unresolved=len(unresolved) if isinstance(unresolved, list) else None,
               swing_job_ids=manifest.get("swing_job_ids"),
               screener_run_ids=list(sources) if isinstance(sources, dict) else None)
        for receipt in partial_source_receipts(manifest):
            record(db, row.workflow_id, "merge.source_outcome", "merge", **details, **receipt)
    elif kind == "final":
        result = data.get("result") or {}
        rows = [entry for entry in (result.get("rows") or ()) if isinstance(entry, dict)]
        pending = result.get("pending_cards", [])
        partial = result.get("analysis_only") is True
        record(db, row.workflow_id, "actionables.saved", "actionables", **details,
               provisional=bool(pending) or partial, status="partial" if partial else None,
               analysis_only=partial, pending_cards=pending, attempts=result.get("attempts"),
               source_runs=result.get("source_runs"), effective_weights=result.get("available_weights"),
               formula_version=(result.get("policy") or {}).get("formula_version"),
               listings=len(rows), scored=sum(row.get("final") is not None for row in rows),
               eligible=sum(bool(row.get("trade_eligible")) for row in rows),
               ineligible=sum(not bool(row.get("trade_eligible")) for row in rows),
               unscored=sum(row.get("final") is None for row in rows),
               holds=sum(str(row.get("action") or "").lower() == "hold" for row in rows),
               coverage=dict(Counter(row.get("status") or "unavailable" for row in rows)),
               actions=dict(Counter(row.get("action") or "unavailable" for row in rows)))
        record_listing_batches(db, row.workflow_id, "actionables.listing_outcome", "actionables",
            record_id=row.id, revision_id=parent, listings=actionable_listing_receipts(rows))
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
                      *, search: str | None = None, stage: str | None = None, source_filter: str | None = None,
                      severity_filter: str | None = None, provider_filter: str | None = None,
                      error_code: str | None = None, retry_only: bool = False,
                      since: datetime | None = None, until: datetime | None = None):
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
    needle = ""
    if search:
        needle = search.strip().lower()
        if needle:
            def contains(column):
                return func.lower(cast(column, String)).contains(needle, autoescape=True)
            workflow_query = workflow_query.where(or_(contains(Event.event_type), contains(Event.stage),
                                                       and_(cast(Event.details["schema_version"].as_string(), String) == "2", contains(Event.details)),
                                                       Event.details["archive_encoding"].as_string() == ENCODING,
                                                       *(contains(Event.details[field].as_string()) for field in (
                                                           "record_id", "run_id", "job_id", "capture_id", "revision_id",
                                                           "status", "screener_id", "listing", "provider", "error_type"))))
            provider_query = provider_query.where(or_(*(contains(getattr(ProviderEvent, name)) for name in (
                "event_id", "attempt_id", "job_id", "run_id", "event_kind", "stage", "phase", "status",
                "requested_provider", "actual_provider", "http_status", "error_type"))))
    # Use the same classification for database filtering and rendered rows.
    workflow_status = Event.details["status"].as_string()
    workflow_error = or_(workflow_status.in_(("failed", "error")),
                         Event.details["error_type"].as_string().is_not(None),
                         Event.details["error_code"].as_string().is_not(None))
    workflow_warning = or_(workflow_status.in_(("partial", "waiting", "provisional", "identity_mismatch", "queued", "unverified", "superseded", "blocked", "interrupted", "cancelled")),
                           Event.event_type.contains("retry"))
    provider_error = or_(ProviderEvent.status.in_(("failed", "error")), ProviderEvent.error_type.is_not(None))
    provider_warning = or_(ProviderEvent.status.in_(("partial", "waiting", "provisional", "identity_mismatch", "queued", "unverified", "superseded", "blocked", "interrupted", "cancelled")),
                           ProviderEvent.event_kind.contains("retry"))
    from sqlalchemy import case
    if severity_filter:
        workflow_level = case((workflow_error, "error"), (workflow_warning, "warning"), else_="info")
        provider_level = case((provider_error, "error"), (provider_warning, "warning"), else_="info")
        workflow_query = workflow_query.where(workflow_level == severity_filter)
        provider_query = provider_query.where(provider_level == severity_filter)
    if provider_filter:
        name = provider_filter.strip().lower()
        if name:
            workflow_query = workflow_query.where(or_(*(func.lower(Event.details[key].as_string()) == name
                for key in ("provider", "requested_provider", "actual_provider"))))
            provider_query = provider_query.where(or_(func.lower(ProviderEvent.requested_provider) == name,
                                                       func.lower(ProviderEvent.actual_provider) == name))
    if error_code:
        code = error_code.strip().lower()
        if code:
            workflow_query = workflow_query.where(or_(func.lower(Event.details["error_type"].as_string()) == code,
                                                       func.lower(Event.details["error_code"].as_string()) == code,
                                                       cast(Event.details["http_status"].as_integer(), String) == code))
            provider_query = provider_query.where(or_(func.lower(ProviderEvent.error_type) == code,
                                                       cast(ProviderEvent.http_status, String) == code))
    if retry_only:
        workflow_query = workflow_query.where(or_(Event.event_type.contains("retry"),
                                                  Event.details["retry"].as_boolean().is_(True),
                                                  Event.details["attempt"].as_integer() > 1))
        provider_query = provider_query.where(or_(ProviderEvent.retry_of_attempt_id.is_not(None),
                                                  ProviderEvent.job_attempt > 1))
    def utc_time(value):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    since, until = utc_time(since), utc_time(until)
    if since is not None and until is not None and since > until:
        raise HTTPException(422, "Run log start must not be after end.")
    if since is not None:
        workflow_query = workflow_query.where(Event.recorded_at >= since)
        provider_query = provider_query.where(func.coalesce(ProviderEvent.finished_at, ProviderEvent.started_at) >= since)
    if until is not None:
        workflow_query = workflow_query.where(Event.recorded_at <= until)
        provider_query = provider_query.where(func.coalesce(ProviderEvent.finished_at, ProviderEvent.started_at) <= until)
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
    # Archived event details are matched after decompression. Read a bounded
    # candidate window and return the last scanned cursor even if no hits;
    # never silently drop a later matching row.
    scan_limit = max(limit, 100) if needle else limit
    ordered = (await db.execute(query.order_by(time.desc(), source.desc(), key.desc()).limit(scan_limit + 1))).all()
    page = ordered[:scan_limit]
    workflow_keys = [int(row.key) for row in page if row.source == "workflow"]
    provider_keys = [row.key for row in page if row.source == "provider"]
    events = {str(row.id): row for row in await db.scalars(select(Event).where(
        Event.workflow_id == workflow_id, Event.id.in_(workflow_keys),
    ))} if workflow_keys else {}
    provider = {row.event_id: row for row in await db.scalars(select(ProviderEvent).where(
        ProviderEvent.user_id == owner, ProviderEvent.event_id.in_(provider_keys),
    ))} if provider_keys else {}
    items = []
    last_scanned = None
    for row in page:
        if len(items) >= limit:
            break
        last_scanned = row
        item = {"id": row.key, "source": row.source,
                "occurred_at": row.occurred_at.replace(tzinfo=timezone.utc) if row.occurred_at.tzinfo is None else row.occurred_at}
        if row.source == "workflow" and (event := events.get(row.key)):
            try:
                if (needle and event.details.get("archive_encoding") == ENCODING
                        and not matches_search(event.details, event.event_type, event.stage, needle)):
                    continue
                details = safe_details(unpack(event.details))
            except (ValueError, OSError) as exc:
                raise HTTPException(500, "Archived workflow event failed integrity verification.") from exc
            items.append({**item, "type": event.event_type, "stage": event.stage,
                          "severity": severity(event.event_type, details), "details": details})
        elif row.source == "provider" and (event := provider.get(row.key)):
            details = safe_details(_provider_details(event))
            items.append({**item, "type": "provider." + event.event_kind,
                          "stage": event.stage, "severity": severity(event.event_kind, details), "details": details})
    return {"portfolio": portfolio, "sequence": sequence, "workflow_id": workflow_id, "items": items,
            "next_before": _key(last_scanned) if last_scanned is not None and (
                len(ordered) > scan_limit or last_scanned != page[-1]) else None}
