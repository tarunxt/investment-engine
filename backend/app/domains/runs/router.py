import redis.asyncio as aioredis
from redis.exceptions import WatchError
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from datetime import datetime, timezone
from copy import deepcopy
import json
import re

from app.core.config import settings
from app.domains.ai_providers.factory import ProviderFactory
from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog, User
from app.domains.jobs.models import Job
from app.domains.runs import spend_guard, workflow_events
from app.domains.runs.side_effect_policy import permits_side_effects, require_workflow_policy_schema
from app.domains.runs.models import (
    AutoRebalanceWorkflow,
    AutoRebalanceWorkflowStage,
    Run,
    RunJob,
)
from app.domains.runs.repository import PostgresRunRepository
from app.domains.runs.auto_rebalance_audit import (
    LLM_STAGES, evidence_only_final_attempts, evidence_only_stage_status, validate_execution,
)
from app.domains.runs.swing_reconciliation import reconcile_swing
from app.domains.runs.run_identity import analysis_run_identity
from app.domains.runs.schemas import (
    TechnicalHistoryOutput,
    AutoRebalanceCompletionEmailRequest,
    AutoRebalanceHistoryDetailResponse,
    AutoRebalanceHistoryItemResponse,
    AutoRebalanceHistoryListResponse,
    AutoRebalanceJobDetailResponse,
    AutoRebalanceRunReservationRequest,
    AutoRebalanceRunReservationResponse,
    AutoRebalanceRunDetailResponse,
    AutoRebalanceStageKey,
    AutoRebalanceStageResponse,
    AutoRebalanceStageUpdateRequest,
    FinalActionableHistoryBackfillResponse,
    FinalActionableHistoryBulkCreateRequest,
    FinalActionableHistoryBulkCreateResponse,
    FinalActionableHistoryListResponse,
    RunCreate,
    RunListItem,
    RunResponse,
)
from app.domains.runs.final_actionable_history import (
    final_actionable_history_backfill_key,
    list_stock_history,
    persist_history_items,
)
from app.domains.runs.use_cases.create_run import (
    CreateRunCommand,
    CreateRunUseCase,
    RunModelTarget,
)
from app.infrastructure.database.session import get_async_db
from app.infrastructure.locks.redis_lock import RedisLock
from app.infrastructure.messaging.task_registry import revoke_registered_job_task
from app.shared.exceptions import AppException
from app.shared.pagination import PagedQuery
from app.shared.types import JobStatus, UserId

router = APIRouter(prefix="/runs", tags=["runs"])
MAX_FULL_RUN_LIST_RESPONSE_BYTES = 1_000_000
AUTO_REBALANCE_LABEL_PREFIXES = {
    "india": "India Run",
    "indmoney_us": "IndMoney US Run",
}
AUTO_REBALANCE_STAGE_ORDER: tuple[AutoRebalanceStageKey, ...] = (
    "sync", "swing", "threats", "rebalance", "technical", "pairwise", "actionables",
)
AUTO_REBALANCE_ACTIVE_STATUSES = {"queued", "pending", "processing", "running"}
AUTO_REBALANCE_TERMINAL_STATUSES = {
    "completed",
    "partial",
    "failed",
    "skipped",
    "paused",
    "cancelled",
    "interrupted",
}



def _get_redis() -> aioredis.Redis:
    return aioredis.from_url(settings.redis_url, decode_responses=True)


def _format_auto_rebalance_label(portfolio: str, sequence: int) -> str:
    return f"{AUTO_REBALANCE_LABEL_PREFIXES[portfolio]} #{sequence}"


async def _get_max_auto_rebalance_sequence(db: AsyncSession, portfolio: str) -> int:
    run_max = (await db.execute(
        select(func.max(Run.auto_rebalance_sequence)).where(
            Run.auto_rebalance_portfolio == portfolio,
        )
    )).scalar_one_or_none() or 0
    job_max = (await db.execute(
        select(func.max(Job.auto_rebalance_sequence)).where(
            Job.auto_rebalance_portfolio == portfolio,
        )
    )).scalar_one_or_none() or 0
    workflow_max = (await db.execute(
        select(func.max(AutoRebalanceWorkflow.sequence)).where(
            AutoRebalanceWorkflow.portfolio == portfolio,
        )
    )).scalar_one_or_none() or 0
    return max(int(run_max), int(job_max), int(workflow_max))


def _coerce_auto_rebalance_sequence(value: object) -> int:
    try:
        sequence = int(value)
    except (TypeError, ValueError):
        return 0
    return sequence if sequence > 0 else 0


def _next_auto_rebalance_sequence(current_sequence: object, persisted_max_sequence: int) -> int:
    return max(
        _coerce_auto_rebalance_sequence(current_sequence),
        _coerce_auto_rebalance_sequence(persisted_max_sequence),
    ) + 1


async def _reserve_auto_rebalance_sequence(db: AsyncSession, redis: aioredis.Redis, portfolio: str) -> int:
    key = f"auto_rebalance_run_sequence:{portfolio}"
    persisted_max_sequence = await _get_max_auto_rebalance_sequence(db, portfolio)

    while True:
        async with redis.pipeline(transaction=True) as pipe:
            try:
                await pipe.watch(key)
                current_sequence = await pipe.get(key)
                next_sequence = _next_auto_rebalance_sequence(
                    current_sequence,
                    persisted_max_sequence,
                )
                pipe.multi()
                pipe.set(key, next_sequence)
                await pipe.execute()
                return next_sequence
            except WatchError:
                continue


def _provider_uses_model_side_search(provider_name: str) -> bool:
    access = ProviderFactory.get_provider_internet_access(provider_name)
    return access.get("mode") != "none"


def _serialize_run_list_item(run) -> RunListItem:
    return RunListItem(
        id=run.id,
        prompt_preview=run.prompt_preview,
        prompt_id=run.prompt_id,
        status=run.status,
        current_stage=run.current_stage,
        run_jobs=run.run_jobs,
        auto_export_enabled=run.auto_export_enabled,
        export_status=run.export_status,
        export_error=run.export_error,
        exported_at=run.exported_at,
        exported_sheet_url=run.exported_sheet_url,
        auto_rebalance_portfolio=run.auto_rebalance_portfolio,
        auto_rebalance_sequence=run.auto_rebalance_sequence,
        auto_rebalance_label=run.auto_rebalance_label,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def _full_run_list_size_bytes(items: list[RunResponse]) -> int:
    return len(
        json.dumps(
            [item.model_dump(mode="json") for item in items],
            separators=(",", ":"),
        ).encode()
    )


def _base_auto_rebalance_label(label: str | None, portfolio: str, sequence: int) -> str:
    fallback = _format_auto_rebalance_label(portfolio, sequence)
    return re.sub(
        r"\s+\((?:threats(?:\s*(?:&|and)\s*guardrails)?|swing|rebalance|technical)\s+scan\)\s*$",
        "",
        (label or fallback).strip(),
        flags=re.IGNORECASE,
    ) or fallback


def _infer_auto_rebalance_stage(label: str | None, prompt: str | None) -> AutoRebalanceStageKey:
    independent = re.match(r"\[INDEPENDENT_SCORECARD:(?:india|us):(rebalance|technical|threats|pairwise):\d+\]", prompt or "")
    if independent:
        return independent[1]
    text = f"{label or ''}\n{prompt or ''}".lower()
    if "[zerodha_threats]" in text or "[indmoney_us_threats]" in text or "threat" in (label or "").lower():
        return "threats"
    if "technical scan" in text or "## technical scan input bundle" in text:
        return "technical"
    if "rebalance scan" in text or "[rebalance_flow:" in text:
        return "rebalance"
    return "swing"


def _status_value(value: object) -> str:
    return getattr(value, "value", str(value or "queued")).lower()


def _is_terminal_auto_rebalance_status(status: str) -> bool:
    return status.lower() in AUTO_REBALANCE_TERMINAL_STATUSES


def _latest_timestamp(values: list[datetime | None]) -> datetime | None:
    timestamps = [value for value in values if value is not None]
    return max(timestamps, key=_timestamp_sort_key) if timestamps else None


def _earliest_timestamp(values: list[datetime | None]) -> datetime | None:
    timestamps = [value for value in values if value is not None]
    return min(timestamps, key=_timestamp_sort_key) if timestamps else None


def _timestamp_sort_key(value: datetime) -> float:
    """Compare legacy naive timestamps and new UTC-aware audit timestamps safely."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def _serialize_auto_rebalance_job(job: Job, provenance: dict | None = None) -> AutoRebalanceJobDetailResponse:
    from app.domains.jobs.schemas import JobResponse
    from app.domains.jobs.public_projection import public_value
    job = JobResponse.model_validate(job)
    return AutoRebalanceJobDetailResponse(
        id=job.id,
        provider=job.provider,
        model=job.model,
        status=_status_value(job.status),
        prompt=job.prompt,
        response=job.response,
        error_message=job.error_message,
        tokens_in=job.tokens_in,
        tokens_out=job.tokens_out,
        estimated_cost=job.estimated_cost,
        web_search_used=job.web_search_used,
        web_search_queries=job.web_search_queries,
        web_sources=job.web_sources,
        runtime_metadata_json=public_value(job.runtime_metadata_json),
        output_provenance=provenance,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


def _derive_stage_status(jobs: list[Job]) -> str:
    statuses = [_status_value(job.status) for job in jobs]
    if not statuses:
        return "queued"
    if any(status in AUTO_REBALANCE_ACTIVE_STATUSES for status in statuses):
        return "processing"
    succeeded = sum(status in {"completed", "partial"} for status in statuses)
    failed = sum(status == "failed" for status in statuses)
    if succeeded and failed:
        return "partial"
    if succeeded:
        return "completed"
    if failed:
        return "failed"
    return statuses[0]


def _stage_response(
    stage: AutoRebalanceStageKey,
    *,
    event: AutoRebalanceWorkflowStage | None,
    runs: list[Run],
    standalone_jobs: list[Job],
) -> AutoRebalanceStageResponse:
    jobs = [
        job
        for run in runs
        for link in run.run_jobs
        if (job := link.job) is not None
    ] + standalone_jobs
    from app.domains.jobs.schemas import JobResponse
    jobs = [JobResponse.model_validate(job) for job in jobs]
    failed_jobs = [job for job in jobs if _status_value(job.status) == "failed"]
    event_status = event.status.lower() if event else None
    status = event_status or _derive_stage_status(jobs)
    if event_status in AUTO_REBALANCE_ACTIVE_STATUSES and jobs:
        # A stale browser can leave an event at processing after its worker has
        # finished. The durable child job is authoritative in that case.
        derived_status = _derive_stage_status(jobs)
        if _is_terminal_auto_rebalance_status(derived_status):
            status = derived_status
    partial_count = sum(_status_value(job.status) == "partial" for job in jobs)
    summary = dict(event.summary_json or {}) if event else {}
    paid_recovery = []
    if stage == "swing":
        for job in jobs:
            recovery = (job.runtime_metadata_json or {}).get("paid_job_recovery")
            if recovery and recovery.get("state") != "published":
                paid_recovery.append({"job_id": job.id, **recovery})
        if paid_recovery:
            summary["paid_job_recovery"] = paid_recovery
    if stage == "actionables" and summary.get("prior_frozen_final"):
        summary["partial_notice"] = summary.get("run_status") if status == "partial" else None
    costed_jobs = [job.estimated_cost for job in jobs if job.estimated_cost is not None]
    if costed_jobs:
        summary["cost_usd"] = round(sum(costed_jobs), 12)
        summary["cost_incomplete"] = len(costed_jobs) < len(jobs)
    if partial_count:
        summary.update(
            completed_llms=sum(_status_value(job.status) in {"completed", "partial", "failed"} for job in jobs),
            passed_llms=sum(_status_value(job.status) == "completed" for job in jobs),
            partial_llms=partial_count, failed_llms=len(failed_jobs), total_llms=len(jobs),
        )
    if partial_count and event_status != "cancelled":
        from app.domains.jobs.partial_output import PARTIAL_NOTICE
        summary["partial_notice"] = PARTIAL_NOTICE
        if not any(_status_value(job.status) in {"pending", "processing", "scheduled"} for job in jobs):
            status = "partial"
            summary["run_status"] = "partial"
    completed_at = event.completed_at if event else None
    if stage == "swing" and status == "failed" and event and event.run_id is not None:
        # The workflow can record the failed receipt after parallel screeners settle.
        # Keep the linked Swing attempt's finish distinct from that workflow stop.
        linked = next((run for run in runs if run.id == event.run_id), None)
        if linked is not None and _status_value(linked.status) == "failed":
            completed_at = _earliest_timestamp([completed_at, linked.updated_at])
    return AutoRebalanceStageResponse(
        stage=stage,
        status=status,
        run_id=event.run_id if event and event.run_id else (runs[-1].id if runs else None),
        job_id=event.job_id if event and event.job_id else (standalone_jobs[-1].id if standalone_jobs else None),
        summary=summary,
        error_message=(
            None if partial_count and not failed_jobs else (
                "Swing paid-job persistence requires reconciliation; no automatic provider replay."
                if paid_recovery else event.error_message if event and event.error_message
                else (failed_jobs[-1].error_message if failed_jobs else None)
            )
        ),
        started_at=(
            event.started_at
            if event and event.started_at
            else _earliest_timestamp([*(run.created_at for run in runs), *(job.created_at for job in standalone_jobs)])
        ),
        completed_at=(
            completed_at or _latest_timestamp(
                [
                    *(run.updated_at for run in runs if _is_terminal_auto_rebalance_status(_status_value(run.status))),
                    *(job.updated_at for job in standalone_jobs if _is_terminal_auto_rebalance_status(_status_value(job.status))),
                ]
            )
        ),
        provider_count=len(jobs),
        completed_provider_count=sum(
            _status_value(job.status) in {"completed", "partial"} for job in jobs
        ),
        partial_provider_count=sum(_status_value(job.status) == "partial" for job in jobs),
        failed_provider_count=len(failed_jobs),
        estimated_cost=round(sum(job.estimated_cost or 0 for job in jobs), 8),
    )


async def _build_auto_rebalance_history(
    db: AsyncSession,
    *,
    user_id: int,
    portfolio: str,
    sequences: set[int] | None = None,
) -> list[tuple[AutoRebalanceHistoryItemResponse, list[Run], list[Job]]]:
    await require_workflow_policy_schema(db)
    workflow_query = (
        select(AutoRebalanceWorkflow)
        .where(
            AutoRebalanceWorkflow.user_id == user_id,
            AutoRebalanceWorkflow.portfolio == portfolio,
        )
        .options(selectinload(AutoRebalanceWorkflow.stages))
    )
    run_query = (
        select(Run)
        .where(
            Run.user_id == user_id,
            Run.auto_rebalance_portfolio == portfolio,
            Run.auto_rebalance_sequence.is_not(None),
        )
        .options(selectinload(Run.run_jobs).selectinload(RunJob.job))
    )
    job_query = select(Job).where(
        Job.user_id == user_id,
        Job.auto_rebalance_portfolio == portfolio,
        Job.auto_rebalance_sequence.is_not(None),
    )
    if sequences is not None:
        if not sequences:
            return []
        workflow_query = workflow_query.where(
            AutoRebalanceWorkflow.sequence.in_(sequences),
        )
        run_query = run_query.where(Run.auto_rebalance_sequence.in_(sequences))
        job_query = job_query.where(Job.auto_rebalance_sequence.in_(sequences))

    workflows = list((await db.execute(workflow_query)).scalars().all())
    runs = list((await db.execute(run_query)).scalars().all())
    jobs = list((await db.execute(job_query)).scalars().all())

    sync_diagnostics = {}
    if portfolio == "indmoney_us":
        from .indmoney_sync_diagnostics import read_diagnostics
        sync_diagnostics = await read_diagnostics(db, user_id, [
            stage.summary_json for workflow in workflows for stage in workflow.stages
            if stage.stage == "sync" and stage.status == "partial"
            and not (stage.summary_json or {}).get("partial_notice")
        ])
    budgets = await spend_guard.history_budgets(db, workflows)
    verified_attempts = await evidence_only_final_attempts(db, [workflow for workflow in workflows
        if portfolio == "india" and workflow.status in AUTO_REBALANCE_ACTIVE_STATUSES
        and any(stage.stage in LLM_STAGES and stage.status in AUTO_REBALANCE_ACTIVE_STATUSES
                and stage.run_id is None and stage.job_id is None for stage in workflow.stages)])
    grouped: dict[int, dict] = {}
    for workflow in workflows:
        grouped[workflow.sequence] = {
            "workflow": workflow,
            "runs": [],
            "jobs": [],
        }
    for run in runs:
        if run.auto_rebalance_sequence is None:
            continue
        grouped.setdefault(run.auto_rebalance_sequence, {"workflow": None, "runs": [], "jobs": []})["runs"].append(run)
    run_job_ids = {link.job_id for run in runs for link in run.run_jobs}
    for job in jobs:
        if job.auto_rebalance_sequence is None or job.id in run_job_ids:
            continue
        grouped.setdefault(job.auto_rebalance_sequence, {"workflow": None, "runs": [], "jobs": []})["jobs"].append(job)

    result: list[tuple[AutoRebalanceHistoryItemResponse, list[Run], list[Job]]] = []
    for sequence, group in grouped.items():
        workflow: AutoRebalanceWorkflow | None = group["workflow"]
        group_runs: list[Run] = group["runs"]
        group_jobs: list[Job] = group["jobs"]
        label_source = workflow.label if workflow else next(
            (run.auto_rebalance_label for run in group_runs if run.auto_rebalance_label),
            next((job.auto_rebalance_label for job in group_jobs if job.auto_rebalance_label), None),
        )
        label = _base_auto_rebalance_label(label_source, portfolio, sequence)
        events = {event.stage: event for event in (workflow.stages if workflow else [])}
        runs_by_stage: dict[AutoRebalanceStageKey, list[Run]] = {}
        jobs_by_stage: dict[AutoRebalanceStageKey, list[Job]] = {}
        # Group the execution itself, not earlier-stage text quoted inside its
        # inputs. Keep the historical heuristic only for unclassified records.
        for run in group_runs:
            canonical_stage = analysis_run_identity(run).stage
            stage = (
                canonical_stage if canonical_stage in LLM_STAGES
                else _infer_auto_rebalance_stage(run.auto_rebalance_label, run.prompt)
            )
            runs_by_stage.setdefault(stage, []).append(run)
        for job in group_jobs:
            canonical_stage = analysis_run_identity(job).stage
            stage = (
                canonical_stage if canonical_stage in LLM_STAGES
                else _infer_auto_rebalance_stage(job.auto_rebalance_label, job.prompt)
            )
            jobs_by_stage.setdefault(stage, []).append(job)
        stage_responses = [
            _stage_response(
                stage,
                event=events.get(stage),
                runs=runs_by_stage.get(stage, []),
                standalone_jobs=jobs_by_stage.get(stage, []),
            )
            for stage in AUTO_REBALANCE_STAGE_ORDER
            if stage in events or stage in runs_by_stage or stage in jobs_by_stage
        ]
        if sync_diagnostics:
            from .indmoney_sync_diagnostics import enrich
            for stage in stage_responses:
                if stage.stage == "sync" and stage.status == "partial":
                    stage.summary = enrich(stage.summary, sync_diagnostics)
        recovered_audit = False
        if workflow and (saved_attempts := verified_attempts.get(workflow.id)):
            for stage in stage_responses:
                if (stage.stage not in saved_attempts or stage.status not in AUTO_REBALANCE_ACTIVE_STATUSES
                        or stage.run_id or stage.job_id or stage.provider_count):
                    continue
                attempt, status = saved_attempts[stage.stage]
                stage.status = status
                stage.completed_at = attempt.created_at
                stage.summary = {**stage.summary, "run_status": status, "final_inputs": {
                    "stage2_revision": attempt.summary_json["revision_id"], "attempt": attempt.id,
                }}
                recovered_audit = True
        active = [stage for stage in stage_responses if stage.status in AUTO_REBALANCE_ACTIVE_STATUSES]
        failed = [stage for stage in stage_responses if stage.status == "failed"]
        if failed:
            derived_status = "failed"
        elif active:
            derived_status = "processing"
        elif stage_responses:
            derived_status = "completed"
        else:
            derived_status = "queued"
        current_stage = (
            active[-1].stage if active else (stage_responses[-1].stage if stage_responses else None)
        )
        all_jobs = [
            *(job for run in group_runs for link in run.run_jobs if (job := link.job) is not None),
            *group_jobs,
        ]
        created_at = _earliest_timestamp([
            workflow.created_at if workflow else None,
            *(run.created_at for run in group_runs),
            *(job.created_at for job in group_jobs),
        ]) or datetime.now(timezone.utc)
        updated_at = _latest_timestamp([
            workflow.updated_at if workflow else None,
            *(run.updated_at for run in group_runs),
            *(job.updated_at for job in group_jobs),
        ]) or created_at
        error_message = (
            workflow.error_message if workflow else (failed[-1].error_message if failed else None)
        )
        completed_from_evidence = recovered_audit and all(
            any(row.stage == required and row.completed_at is not None
                and row.status in {"completed", "partial", "skipped"} for row in stage_responses)
            for required in AUTO_REBALANCE_STAGE_ORDER
        )
        result.append((
            AutoRebalanceHistoryItemResponse(
                portfolio=portfolio,
                sequence=sequence,
                label=label,
                side_effect_policy=workflow.side_effect_policy_json if workflow else None,
                **(budgets.get(workflow.id, {}) if workflow else {}),
                # A subset of finished child jobs is not a finished workflow.
                # Preserve the durable parent's lifecycle; derivation is only
                # a compatibility fallback for runs predating workflow audits.
                status=("partial" if any(stage.status == "partial" for stage in stage_responses) else "completed")
                if completed_from_evidence else workflow.status if workflow else derived_status,
                current_stage=workflow.current_stage if workflow else current_stage,
                error_message=error_message,
                created_at=created_at,
                updated_at=updated_at,
                completed_at=(
                    workflow.completed_at if workflow and not completed_from_evidence
                    else _latest_timestamp([stage.completed_at for stage in stage_responses])
                ),
                total_estimated_cost=round(sum(job.estimated_cost or 0 for job in all_jobs), 8),
                stages=stage_responses,
            ),
            group_runs,
            group_jobs,
        ))
    return sorted(result, key=lambda entry: (entry[0].sequence, entry[0].updated_at), reverse=True)


@router.get("/final-actionables/stock-observations")
async def stock_observations(market: str = Query(pattern="^(india|us)$"), symbol: str = Query(min_length=1, max_length=64), cursor: str | None = Query(default=None, max_length=100), limit: int = Query(default=50, ge=1, le=100), db: AsyncSession = Depends(get_async_db), current_user: User = Depends(get_current_user)):
    from .stock_observations import stock_observation_page
    try:
        return await db.run_sync(lambda session: stock_observation_page(session, user_id=current_user.id, market=market, symbol=symbol, cursor=cursor, limit=limit))
    except ValueError as exc: raise HTTPException(422, str(exc)) from exc


@router.get("/final-actionables/workflow-score-chart")
async def workflow_score_chart(symbol: str = Query(pattern=r"^[A-Z0-9&._-]{1,64}$"), exchange: Literal["NSE", "BSE", "NASDAQ", "NYSE", "NYSEARCA", "NYSEAMERICAN"] = Query(),
                               period: Literal["5d", "1m", "3m", "6m", "1y"] = Query(default="3m"), as_of: datetime = Query(),
                               peers: str = Query(default="", max_length=140, pattern=r"^((NSE|BSE):[A-Z0-9&._-]{1,64}(,(NSE|BSE):[A-Z0-9&._-]{1,64})?)?$"),
                               db: AsyncSession = Depends(get_async_db), current_user: User = Depends(get_current_user)):
    from .workflow_score_replay import active_policy
    portfolio = "india" if exchange in {"NSE", "BSE"} else "indmoney_us"
    current = await active_policy(db, current_user.id, portfolio)
    from .workflow_score_chart import workflow_chart
    try:
        return await db.run_sync(lambda session: workflow_chart(session, current_user.id, symbol, exchange,
                                 period, as_of, peers.split(",") if peers else [], current, portfolio))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/final-actionables/older-workflow-scores")
async def older_workflow_scores(symbol: str = Query(pattern=r"^[A-Z0-9&._-]{1,64}$"), exchange: Literal["NSE", "BSE", "NASDAQ", "NYSE", "NYSEARCA", "NYSEAMERICAN"] = Query(),
                                before: datetime = Query(), as_of: datetime = Query(), db: AsyncSession = Depends(get_async_db),
                                current_user: User = Depends(get_current_user)):
    from .workflow_score_replay import active_policy
    portfolio = "india" if exchange in {"NSE", "BSE"} else "indmoney_us"
    current = await active_policy(db, current_user.id, portfolio)
    from .workflow_final_history import older_workflow_scores as read_scores
    try:
        return await db.run_sync(lambda session: read_scores(session, current_user.id, symbol, exchange, before, as_of, current, portfolio))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/final-actionables/score-history")
async def basket_score_history(market: str = Query(pattern="^(india|us)$"), symbols: list[str] = Query(),
                               days: int = Query(default=5, ge=1, le=3650), as_of: datetime | None = Query(default=None),
                               basis: Literal["run", "workflow_final", "analysis_workflow_final"] = "run",
                               analysis_final_id: int | None = Query(default=None, gt=0),
                               db: AsyncSession = Depends(get_async_db), current_user: User = Depends(get_current_user)):
    from .workflow_score_replay import active_policy
    portfolio = "india" if market == "india" else "indmoney_us"
    current = await active_policy(db, current_user.id, portfolio) if basis == "workflow_final" else None
    from .basket_score_history import score_history_view
    # Authentication eagerly loads User.profile; timezone is a profile field,
    # not a User attribute. Missing profile context must not silently change it.
    if current_user.profile is None or not current_user.profile.timezone:
        raise HTTPException(422, "A profile timezone is required for historical scores")
    try:
        return await db.run_sync(lambda session: score_history_view(
            session, user_id=current_user.id, market=market, symbols=symbols, days=days,
            as_of=as_of or datetime.now(timezone.utc), timezone_name=current_user.profile.timezone,
            basis=basis, current=current, analysis_final_id=analysis_final_id))
    except ValueError as exc: raise HTTPException(422, str(exc)) from exc


@router.get(
    "/final-actionables/history",
    response_model=FinalActionableHistoryListResponse,
)
async def get_final_actionable_history(
    market: str = Query(..., pattern="^(india|us)$"),
    symbol: str = Query(..., min_length=1, max_length=64),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    try:
        items, next_cursor, has_more = await list_stock_history(
            db,
            user_id=current_user.id,
            market=market,
            symbol=symbol,
            limit=limit,
            cursor=cursor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return FinalActionableHistoryListResponse(
        items=items,
        next_cursor=next_cursor,
        has_more=has_more,
    )


@router.post(
    "/final-actionables/history",
    response_model=FinalActionableHistoryBulkCreateResponse,
)
async def save_final_actionable_history(
    body: FinalActionableHistoryBulkCreateRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    try:
        inserted, skipped, coverage_inserted = await persist_history_items(
            db,
            user_id=current_user.id,
            items=body.items,
        )
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return FinalActionableHistoryBulkCreateResponse(
        inserted=inserted,
        skipped=skipped,
        coverage_inserted=coverage_inserted,
    )


@router.post(
    "/final-actionables/history/backfill",
    response_model=FinalActionableHistoryBackfillResponse,
)
async def queue_final_actionable_history_backfill(
    current_user: User = Depends(get_current_user),
):
    redis = _get_redis()
    dedupe_key = final_actionable_history_backfill_key(current_user.id)
    try:
        queued = await redis.set(dedupe_key, "queued", nx=True, ex=60 * 60)
    finally:
        await redis.aclose()
    if not queued:
        return FinalActionableHistoryBackfillResponse(status="already_queued")

    from app.domains.runs.tasks import backfill_final_actionable_history_task

    task = backfill_final_actionable_history_task.delay(current_user.id)
    return FinalActionableHistoryBackfillResponse(status="queued", task_id=task.id)


@router.post("/auto-rebalance-label", response_model=AutoRebalanceRunReservationResponse)
async def reserve_auto_rebalance_label(
    body: AutoRebalanceRunReservationRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    await require_workflow_policy_schema(db)
    # Serialize a new sequence with any exact-run parameter publication for
    # this owner. No worker/queue reservation is changed by this DB lock.
    from app.domains.bottom_fishing.store import lock

    await lock(db, current_user.id)
    redis = _get_redis()
    try:
        sequence = await _reserve_auto_rebalance_sequence(db, redis, body.portfolio)
    finally:
        await redis.aclose()
    workflow = AutoRebalanceWorkflow(
        user_id=current_user.id,
        portfolio=body.portfolio,
        sequence=sequence,
        label=_format_auto_rebalance_label(body.portfolio, sequence),
        status="queued",
        current_stage="sync",
        side_effect_policy_json=body.side_effect_policy.model_dump() if body.side_effect_policy else None,
    )
    db.add(workflow)
    try:
        receipt = await spend_guard.attach_budget(
            db, workflow,
            limit_paise=int(body.max_cost_inr * 100) if body.max_cost_inr is not None else None,
            parent_sequence=body.budget_parent_sequence,
        )
    except spend_guard.SpendLimitError as exc:
        await db.rollback()
        raise HTTPException(422, str(exc)) from exc
    await db.flush()
    created_at = workflow.created_at
    created_at = (created_at.replace(tzinfo=timezone.utc) if created_at.tzinfo is None
                  else created_at.astimezone(timezone.utc))
    workflow_events.record(db, workflow.id, "workflow.created", "sync",
                           status=workflow.status, policy_mode=(workflow.side_effect_policy_json or {}).get("mode"))
    await db.commit()
    return AutoRebalanceRunReservationResponse(
        **receipt,
        portfolio=body.portfolio,
        sequence=sequence,
        label=workflow.label,
        created_at=created_at,
        side_effect_policy=workflow.side_effect_policy_json,
    )


@router.get("/auto-rebalance-history", response_model=AutoRebalanceHistoryListResponse)
async def list_auto_rebalance_history(
    offset: int = Query(default=0, ge=0),
    portfolio: str = Query(..., pattern="^(india|indmoney_us)$"),
    limit: int = Query(default=100, ge=1, le=250),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
    technical_coverage: bool = False,
):
    await require_workflow_policy_schema(db)
    # Include legacy run/job sequences as well as durable workflow rows. All
    # branches retain the authenticated owner and market boundary.
    sequence_query = select(AutoRebalanceWorkflow.sequence).where(
        AutoRebalanceWorkflow.user_id == current_user.id,
        AutoRebalanceWorkflow.portfolio == portfolio,
    ).union(
        select(Run.auto_rebalance_sequence).where(
            Run.user_id == current_user.id,
            Run.auto_rebalance_portfolio == portfolio,
            Run.auto_rebalance_sequence.is_not(None),
        ),
        select(Job.auto_rebalance_sequence).where(
            Job.user_id == current_user.id,
            Job.auto_rebalance_portfolio == portfolio,
            Job.auto_rebalance_sequence.is_not(None),
        ),
    ).subquery()
    sequences = list((await db.execute(
        select(sequence_query.c.sequence)
        .order_by(sequence_query.c.sequence.desc())
        .offset(offset).limit(limit)
    )).scalars().all())
    total = (await db.execute(select(func.count()).select_from(sequence_query))).scalar_one()
    history = await _build_auto_rebalance_history(
        db, user_id=current_user.id, portfolio=portfolio, sequences=set(sequences),
    )
    if technical_coverage:
        from app.domains.scorecards.coverage import technical_catalogue
        summaries = await technical_catalogue(db, current_user.id, portfolio, sequences)
        for item, _, _ in history:
            if item.sequence in summaries:
                item.technical_output = TechnicalHistoryOutput(**summaries[item.sequence])
    return AutoRebalanceHistoryListResponse(
        items=[item for item, _, _ in history], total=total,
    )


@router.get(
    "/auto-rebalance-history/{portfolio}/{sequence}",
    response_model=AutoRebalanceHistoryDetailResponse,
)
async def get_auto_rebalance_history_detail(
    portfolio: str,
    sequence: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    if portfolio not in AUTO_REBALANCE_LABEL_PREFIXES:
        raise HTTPException(404, detail="Auto-rebalance portfolio not found")
    history = await _build_auto_rebalance_history(
        db,
        user_id=current_user.id,
        portfolio=portfolio,
        sequences={sequence},
    )
    match = next((entry for entry in history if entry[0].sequence == sequence), None)
    if not match:
        raise HTTPException(404, detail="Auto-rebalance run not found")
    item, runs, standalone_jobs = match
    from app.domains.runs.output_provenance import load_output_provenance
    provenance = await load_output_provenance(
        db, user_id=current_user.id,
        job_ids={job.id for job in standalone_jobs} | {
            link.job.id for run in runs for link in run.run_jobs if link.job is not None
        },
    )
    detailed_runs = [
        AutoRebalanceRunDetailResponse(
            id=run.id,
            status=_status_value(run.status),
            prompt=run.prompt,
            created_at=run.created_at,
            updated_at=run.updated_at,
            jobs=[
                _serialize_auto_rebalance_job(link.job, provenance.get(link.job.id))
                for link in run.run_jobs
                if link.job is not None
            ],
        )
        for run in sorted(runs, key=lambda value: value.id)
    ]
    return AutoRebalanceHistoryDetailResponse(
        **item.model_dump(),
        runs=detailed_runs,
        standalone_jobs=[
            _serialize_auto_rebalance_job(job, provenance.get(job.id))
            for job in sorted(standalone_jobs, key=lambda value: value.id)
        ],
    )


@router.get("/auto-rebalance-history/{portfolio}/{sequence}/events")
async def get_auto_rebalance_events(
    portfolio: Literal["india", "indmoney_us"], sequence: int, response: Response,
    before: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=100),
    search: str | None = Query(default=None, max_length=100),
    stage: str | None = Query(default=None, max_length=48),
    source_filter: Literal["workflow", "provider"] | None = Query(default=None),
    severity_filter: Literal["info", "warning", "error"] | None = Query(default=None),
    provider_filter: str | None = Query(default=None, max_length=64),
    error_code: str | None = Query(default=None, max_length=64),
    retry_only: bool = Query(default=False),
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    sanitized: bool = Query(default=False),
    db: AsyncSession = Depends(get_async_db), current_user: User = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "private, no-store"
    page = await workflow_events.list_events(db, current_user.id, portfolio, sequence, before, limit,
                                              search=search, stage=stage, source_filter=source_filter,
                                              severity_filter=severity_filter, provider_filter=provider_filter,
                                              error_code=error_code, retry_only=retry_only, since=since, until=until)
    if sanitized:
        from app.domains.runs.log_export import safe_export_details
        page["items"] = [{**event, "details": safe_export_details(event["details"])} for event in page["items"]]
        page["sanitized"] = True
    return page


@router.post("/auto-rebalance-history/{portfolio}/{sequence}/events", status_code=204,
             responses={200: {"description": "Saved observation identity (opt-in receipt)"}})
async def save_auto_rebalance_observation(
    portfolio: Literal["india", "indmoney_us"], sequence: int, body: workflow_events.BrowserObservation,
    receipt: bool = Query(False),
    db: AsyncSession = Depends(get_async_db), current_user: User = Depends(get_current_user),
):
    await workflow_events.save_observation(db, current_user.id, portfolio, sequence, body)
    headers = {"Cache-Control": "private, no-store"}
    if receipt:
        return JSONResponse({
            "saved": True, "observation_id": str(body.observation_id),
            "portfolio": portfolio, "sequence": sequence,
        }, headers=headers)
    return Response(status_code=204, headers=headers)


@router.post("/auto-rebalance-history/{portfolio}/{sequence}/cancel")
async def cancel_auto_rebalance_workflow(
    portfolio: str, sequence: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    if portfolio not in AUTO_REBALANCE_LABEL_PREFIXES:
        raise HTTPException(404, detail="Auto-rebalance portfolio not found")
    parent = select(AutoRebalanceWorkflow).where(
        AutoRebalanceWorkflow.user_id == current_user.id,
        AutoRebalanceWorkflow.portfolio == portfolio,
        AutoRebalanceWorkflow.sequence == sequence,
    ).with_for_update().options(selectinload(AutoRebalanceWorkflow.stages))
    workflow = await db.scalar(parent)
    if workflow is None:
        # Older workflows have children but no parent row. Serialize creation
        # for concurrent Kill requests, then check again under the owner lock.
        await db.scalar(select(User.id).where(User.id == current_user.id).with_for_update())
        workflow = await db.scalar(parent)
        if workflow is None:
            history = await _build_auto_rebalance_history(db, user_id=current_user.id,
                                                         portfolio=portfolio, sequences={sequence})
            if not history:
                raise HTTPException(404, detail="Auto-rebalance run not found")
            item = history[0][0]
            if item.status not in AUTO_REBALANCE_ACTIVE_STATUSES:
                return {"status": item.status}
            workflow = AutoRebalanceWorkflow(user_id=current_user.id, portfolio=portfolio,
                sequence=sequence, label=item.label, current_stage=item.current_stage or "sync",
                stages=[], status="processing")
            db.add(workflow)
    if workflow.status in AUTO_REBALANCE_TERMINAL_STATUSES and workflow.status != "cancelled":
        return {"status": workflow.status}

    now = datetime.now(timezone.utc)
    message = "Auto-rebalance flow was killed by user."
    previous_status = workflow.status
    workflow.status = "cancelled"
    workflow.error_message = message
    workflow.completed_at = workflow.completed_at or now
    for stage in workflow.stages:
        if stage.status in AUTO_REBALANCE_ACTIVE_STATUSES:
            stage.status = "cancelled"
            stage.error_message = message
            stage.completed_at = now

    def active_children(model):
        belongs = (model.auto_rebalance_portfolio == portfolio) & (model.auto_rebalance_sequence == sequence)
        if model is Job:
            belongs |= Job.id.in_(select(RunJob.job_id).join(Run, Run.id == RunJob.run_id).where(
                Run.user_id == current_user.id, Run.auto_rebalance_portfolio == portfolio,
                Run.auto_rebalance_sequence == sequence,
            ))
        return select(model).where(
            model.user_id == current_user.id, belongs,
            model.status.in_(JobStatus.active()),
        ).order_by(model.id).with_for_update()

    for run in (await db.scalars(active_children(Run))).all():
        run.status = JobStatus.FAILED
        run.export_status = "failed"
        run.export_error = "Cancelled by user"
    jobs = (await db.scalars(active_children(Job))).all()
    revoke_ids = [job.id for job in jobs]
    for job in jobs:
        job.status = JobStatus.FAILED
        job.error_message = "Cancelled by user"
        if job.export_status not in {None, "disabled"}:
            job.export_status = "failed"
            job.export_error = job.error_message
    if workflow.id is not None:
        from app.domains.scorecards.screener_runs import cancel_workflow_runs
        await cancel_workflow_runs(db, current_user.id, workflow.id, message, now)
    if previous_status != workflow.status:
        await db.flush()
        workflow_events.record(db, workflow.id, "workflow.cancelled", workflow.current_stage,
                               previous_status=previous_status, status=workflow.status,
                               cancelled_jobs=len(revoke_ids), reason="user_requested")
    await db.commit()
    for job_id in revoke_ids:
        await revoke_registered_job_task(job_id)
    return {"status": "cancelled"}


@router.patch(
    "/auto-rebalance-history/{portfolio}/{sequence}/stages/{stage}",
    response_model=AutoRebalanceStageResponse,
)
async def update_auto_rebalance_stage(
    portfolio: str,
    sequence: int,
    stage: AutoRebalanceStageKey,
    body: AutoRebalanceStageUpdateRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    await require_workflow_policy_schema(db)
    if portfolio not in AUTO_REBALANCE_LABEL_PREFIXES:
        raise HTTPException(404, detail="Auto-rebalance portfolio not found")
    # Lock the parent row. The dashboard may send a "started" audit update and
    # an ID-linking update almost at the same time; serializing them prevents a
    # duplicate stage row and makes updates idempotent across browser retries.
    workflow = (await db.execute(
        select(AutoRebalanceWorkflow)
        .where(
            AutoRebalanceWorkflow.user_id == current_user.id,
            AutoRebalanceWorkflow.portfolio == portfolio,
            AutoRebalanceWorkflow.sequence == sequence,
        )
        .with_for_update()
        .options(selectinload(AutoRebalanceWorkflow.stages))
        .execution_options(populate_existing=True)
    )).scalar_one_or_none()
    if not workflow:
        raise HTTPException(404, detail="Auto-rebalance run not found")
    stage_record = next((item for item in workflow.stages if item.stage == stage), None)
    # A browser's disappearance is not evidence that a detached worker has
    # stopped. Reject premature interruption before modifying any audit row.
    # Manual cancellation remains available via the dedicated cancel route.
    if body.status == "interrupted" and workflow.status in AUTO_REBALANCE_ACTIVE_STATUSES:
        from app.domains.scorecards.screener_runs import ACTIVE_ACTIONS

        live_screen = await db.scalar(select(ActivityLog.id).where(
            ActivityLog.user_id == current_user.id, ActivityLog.resource_id == workflow.id,
            ActivityLog.action.in_(ACTIVE_ACTIONS),
        ).limit(1))
        live_run = await db.scalar(select(Run.id).where(
            Run.user_id == current_user.id, Run.auto_rebalance_portfolio == portfolio,
            Run.auto_rebalance_sequence == sequence, Run.status.in_(JobStatus.active()),
        ).limit(1))
        live_job = await db.scalar(select(Job.id).where(
            Job.user_id == current_user.id, Job.status.in_(JobStatus.active()),
            ((Job.auto_rebalance_portfolio == portfolio) & (Job.auto_rebalance_sequence == sequence))
            | Job.id.in_(select(RunJob.job_id).join(Run, Run.id == RunJob.run_id).where(
                Run.user_id == current_user.id, Run.auto_rebalance_portfolio == portfolio,
                Run.auto_rebalance_sequence == sequence,
            )),
        ).limit(1))
        if any(child is not None for child in (live_screen, live_run, live_job)):
            raise HTTPException(409, detail="Workflow has active worker receipts; browser interruption is not a terminal result.")
    previous_stage = workflow_events.stage_facts(stage_record) if stage_record is not None else {}
    previous_workflow = (workflow.status, workflow.current_stage)
    existing_status = stage_record.status.lower() if stage_record else "queued"
    was_terminal = existing_status in AUTO_REBALANCE_TERMINAL_STATUSES
    if workflow.status == "cancelled" and not was_terminal and body.status in AUTO_REBALANCE_ACTIVE_STATUSES:
        raise HTTPException(409, detail="Auto-rebalance workflow has been cancelled")
    status = existing_status if was_terminal else body.status
    if existing_status in {"processing", "running"} and body.status == "queued":
        status = existing_status
    existing_run_id = stage_record.run_id if stage_record else None
    existing_job_id = stage_record.job_id if stage_record else None
    effective_run_id = existing_run_id if was_terminal and existing_run_id is not None else body.run_id or existing_run_id
    effective_job_id = existing_job_id if was_terminal and existing_job_id is not None else body.job_id or existing_job_id
    if body.run_id is not None or body.job_id is not None:
        # Validate even ignored incoming IDs, but the effective pair below is
        # authoritative when a late callback names superseded execution.
        await validate_execution(
            db, user_id=current_user.id, portfolio=portfolio, sequence=sequence,
            stage=stage, run_id=body.run_id, job_id=body.job_id, verify_pair=False,
        )
    expected_status = status if stage in LLM_STAGES and status in {"completed", "partial"} else None
    receipt = (stage_record.summary_json or {}) if was_terminal and stage_record else body.summary
    if expected_status and await evidence_only_stage_status(db, workflow, stage, receipt, effective_run_id, effective_job_id) == expected_status:
        expected_status = None
    await validate_execution(
        db, user_id=current_user.id, portfolio=portfolio, sequence=sequence,
        stage=stage, run_id=effective_run_id, job_id=effective_job_id,
        expected_status=expected_status,
    )
    if {"corrected_final_v2", "previous_sizing_replay", "previous_valuation_replay", "previous_price_replay"} & body.summary.keys():
        raise HTTPException(422, detail="Corrected calculations are generated from saved sources")
    if "frozen_final" in body.summary:
        if stage != "actionables":
            raise HTTPException(422, detail="Final capture belongs only to the actionables stage")
        from .frozen_final import validate_frozen_final
        capture = deepcopy(body.summary["frozen_final"])
        body.summary = {**body.summary, "frozen_final": capture}
        prior = (stage_record.summary_json or {}).get("frozen_final") if stage_record and was_terminal else None
        if isinstance(capture, dict) and capture.get("formula_version") == "score-matrix-v2":
            technical_stage = next((item for item in workflow.stages if item.stage == "technical"), None)
            receipt = (technical_stage.summary_json or {}).get("final_inputs") if technical_stage else None
            keys = ("formula_version", "formula", "rebalance_run_ids", "response_hashes", "buy_price_policy")
            if portfolio == "indmoney_us":
                keys += ("position_policy",)
            if (not isinstance(receipt, dict) or technical_stage.run_id != capture.get("technical_run_id")
                    or any(capture.get(key) != receipt.get(key) for key in keys)):
                raise HTTPException(409, detail="Final inputs differ from the saved Technical stage receipt")
        await validate_frozen_final(db, body.summary["frozen_final"], user_id=current_user.id,
                                   portfolio=portfolio, sequence=sequence,
                                   stored_record=prior is not None and prior == capture,
                                   allow_legacy=bool(was_terminal and stage_record
                                       and isinstance((stage_record.summary_json or {}).get("frozen_final"), dict)
                                       and stage_record.summary_json["frozen_final"].get("schema") == "workflow-final-v1"))
    previous_summary = (stage_record.summary_json or {}) if stage_record else {}
    # Late metadata may fill omissions, while the saved terminal facts take precedence.
    summary = {**body.summary, **previous_summary} if was_terminal else {**previous_summary, **body.summary}
    recorded_at = datetime.now(timezone.utc)
    if portfolio == "indmoney_us" and stage == "sync" and status == "completed":
        from .indmoney_sync_diagnostics import capture_at, stamp

        captured_at = capture_at(summary)
        if captured_at is not None and (not was_terminal or capture_at(previous_summary) is None):
            completed_at = stage_record.completed_at if was_terminal else body.completed_at or recorded_at
            completion = stamp(completed_at)
            if completion is None or captured_at > min(completion, recorded_at):
                raise HTTPException(409, "The INDmoney capture is later than the sync completion.")
    if stage_record is None:
        # Defaults run at flush; linking the relationship also keeps the
        # loaded stages collection current for first-write serialization.
        stage_record = AutoRebalanceWorkflowStage(workflow=workflow, stage=stage, status="queued")
        db.add(stage_record)
    stage_record.status = status
    stage_record.run_id = effective_run_id
    stage_record.job_id = effective_job_id
    stage_record.summary_json = summary
    if portfolio == "indmoney_us" and stage == "sync" and status == "partial" and not was_terminal:
        from .indmoney_sync_diagnostics import capture_at, read_diagnostics
        synced = await read_diagnostics(db, current_user.id, [stage_record.summary_json])
        stage_record.summary_json = {**stage_record.summary_json, **synced.get(capture_at(stage_record.summary_json), {})}
    if not was_terminal and body.error_message is not None:
        stage_record.error_message = body.error_message
    # A first terminal callback can carry an earlier finish with no observed start.
    # Its arrival time is not a start, including on a later metadata-only retry.
    if stage_record.started_at is None:
        if body.started_at is not None:
            stage_record.started_at = body.started_at
        elif not was_terminal and (status not in AUTO_REBALANCE_TERMINAL_STATUSES or body.completed_at is None):
            stage_record.started_at = recorded_at
    if not was_terminal and status in AUTO_REBALANCE_TERMINAL_STATUSES:
        stage_record.completed_at = body.completed_at or recorded_at

    # The parent lock serializes different stage writers too. A delayed sync
    # update cannot move a later stage backward or reopen a terminal workflow.
    if workflow.status not in AUTO_REBALANCE_TERMINAL_STATUSES:
        stage_rank = AUTO_REBALANCE_STAGE_ORDER.index(stage)
        current_rank = (
            AUTO_REBALANCE_STAGE_ORDER.index(workflow.current_stage)
            if workflow.current_stage in AUTO_REBALANCE_STAGE_ORDER else -1
        )
        if stage_rank >= current_rank:
            workflow.current_stage = stage
        def independent(event):
            receipt = (event.summary_json or {}).get("final_inputs")
            return isinstance(receipt, dict) and bool(receipt.get("stage2_revision"))
        if status in {"paused", "cancelled", "interrupted"} or status == "failed" and not independent(stage_record):
            workflow.status = status
            workflow.error_message = stage_record.error_message or f"{stage} stage {status}"
            workflow.completed_at = stage_record.completed_at
        elif all(
            any(
                event.stage == required_stage
                and (event.status in {"completed", "partial", "skipped"} or event.status == "failed" and independent(event))
                and event.completed_at is not None
                for event in workflow.stages
            )
            for required_stage in AUTO_REBALANCE_STAGE_ORDER
            if required_stage != "pairwise" or any(e.stage == "pairwise" or independent(e) for e in workflow.stages)
        ):
            workflow.status = "partial" if any(event.status in {"failed", "partial"} for event in workflow.stages) else "completed"
            workflow.current_stage = "actionables"
            workflow.error_message = None
            workflow.completed_at = _latest_timestamp([event.completed_at for event in workflow.stages])
        else:
            workflow.status = "processing" if status != "skipped" else workflow.status
            workflow.error_message = None
    if (permits_side_effects(workflow.side_effect_policy_json)
            and status in {"completed", "partial"} and existing_status not in AUTO_REBALANCE_TERMINAL_STATUSES):
        from app.domains.mails.completion_events import add_completion_event
        from app.domains.mails.completion_preferences import STOCK_STAGES, stock_segment
        # Preserve the existing NULL resource_id for stage notices: the
        # overall notice has its own resource_id-based deduplication contract.
        outbox = add_completion_event(db, user_id=current_user.id, payload={
            "schema_version": 1, "segment": stock_segment(portfolio), "stage": stage,
            "workflow_id": workflow.id, "workflow_sequence": workflow.sequence,
            "label": dict(STOCK_STAGES)[stage],
            "run_id": str(stage_record.run_id or f"{portfolio}:{sequence}"),
            "completed_at": stage_record.completed_at.isoformat(),
            "summary": f"{workflow.label}: {status}",
        })
        await db.flush()
        workflow_events.record(db, workflow.id, "notification.queued", stage,
                               record_id=outbox.id, status="queued", run_id=stage_record.run_id)
    current_stage = workflow_events.stage_facts(stage_record)
    if current_stage != previous_stage:
        workflow_events.record(db, workflow.id, "stage.updated", stage,
                               previous_status=previous_stage.get("status"), **current_stage)
        if stage == "sync" and status == "completed":
            from app.domains.scorecards.workflow_holdings import pin_synced_holdings

            await pin_synced_holdings(db, workflow, stage_record)
    if (workflow.status, workflow.current_stage) != previous_workflow:
        workflow_events.record(db, workflow.id, "workflow.updated", workflow.current_stage,
                               previous_status=previous_workflow[0], previous_stage=previous_workflow[1],
                               status=workflow.status)
    await db.commit()

    history = await _build_auto_rebalance_history(
        db,
        user_id=current_user.id,
        portfolio=portfolio,
        sequences={sequence},
    )
    item = next((entry[0] for entry in history if entry[0].sequence == sequence), None)
    if not item:
        raise HTTPException(500, detail="Auto-rebalance stage could not be reloaded")
    response = next((stage_item for stage_item in item.stages if stage_item.stage == stage), None)
    if not response:
        raise HTTPException(500, detail="Auto-rebalance stage could not be serialized")
    return response


@router.get("/auto-rebalance-history/{portfolio}/{sequence}/score-verification")
async def verify_saved_india_score(sequence: int, db: AsyncSession = Depends(get_async_db),
                                   current_user: User = Depends(get_current_user), portfolio: Literal["india", "indmoney_us"] = "india"):
    from .frozen_final import validate_frozen_final

    workflow = (await db.execute(select(AutoRebalanceWorkflow).where(
        AutoRebalanceWorkflow.user_id == current_user.id,
        AutoRebalanceWorkflow.portfolio == portfolio,
        AutoRebalanceWorkflow.sequence == sequence,
    ).options(selectinload(AutoRebalanceWorkflow.stages)))).scalar_one_or_none()
    if workflow is None:
        raise HTTPException(404, "Workflow not found")
    stage = next((item for item in workflow.stages if item.stage == "actionables"), None)
    summary = (stage.summary_json or {}) if stage is not None else {}
    corrected = summary.get("corrected_final_v2")
    record = corrected or summary.get("frozen_final")
    if not record:
        from app.domains.scorecards.partial_parameter_handoff import verify_recovered_scores

        replay = await verify_recovered_scores(db, workflow)
        if replay:
            return {"verified": False, "reason": "Original full calculation incomplete",
                    "analysis_only_replay": replay}
        return {"verified": False, "reason": "No completed original calculation or saved replay"}
    if not isinstance(record, dict):
        return {"verified": False, "reason": "Saved score revision has an invalid format"}
    independent = record.get("schema") == "independent-scorecards-v1"
    terminal_partial = (independent and stage.status == "partial" and stage.completed_at is not None
                        and workflow.status in {"completed", "partial"} and workflow.completed_at is not None)
    if not corrected and stage.status != "completed" and not terminal_partial:
        return {"verified": False, "reason": "No completed original calculation or saved replay"}
    if independent:
        final=await validate_frozen_final(db,record,user_id=current_user.id,portfolio=portfolio,sequence=sequence)
        if final.result_json.get("pending_cards"):
            return {"verified": False, "reason": "The saved calculation is waiting for additional scorecards"}
        return {"verified":True,"record":{"id":final.id,**final.result_json},"replayed":False,"evidence":{}}
    if record.get("formula_version") != "score-matrix-v2":
        return {"verified": False, "reason": "Original formula requires a saved-input v2 replay"}
    candidate = deepcopy(record)
    evidence = {}
    try:
        await validate_frozen_final(db, candidate, user_id=current_user.id, portfolio=portfolio, sequence=sequence, scorecard_evidence=evidence, stored_record=True)
    except HTTPException as error:
        if error.status_code not in (409, 422):
            raise
        return {"verified": False, "reason": str(error.detail)}
    return {"verified": True, "record": candidate, "replayed": bool(corrected), "evidence": evidence}


@router.post("/auto-rebalance-history/{portfolio}/{sequence}/replay-score-v2")
async def replay_india_score(sequence: int, db: AsyncSession = Depends(get_async_db),
                            current_user: User = Depends(get_current_user), portfolio: Literal["india", "indmoney_us"] = "india"):
    from .final_reconciliation import recover_final
    workflow = (await db.execute(select(AutoRebalanceWorkflow).where(
        AutoRebalanceWorkflow.user_id == current_user.id, AutoRebalanceWorkflow.portfolio == portfolio,
        AutoRebalanceWorkflow.sequence == sequence,
    ).options(selectinload(AutoRebalanceWorkflow.stages)).with_for_update())).scalar_one_or_none()
    if workflow is None:
        raise HTTPException(404, "Workflow not found")
    replay = await recover_final(db, workflow, corrected=True)
    final = next(stage for stage in workflow.stages if stage.stage == "actionables")
    summary = final.summary_json or {}
    previous = summary.get("corrected_final_v2")
    if previous != replay:
        archive_key = "previous_valuation_replay" if previous and previous.get("sizing_policy") == "directional-v2" else "previous_sizing_replay"
        if previous and previous.get("position_policy"):
            archive_key = "previous_price_replay"
        archive = {archive_key: previous} if previous is not None else {}
        final.summary_json = {**summary, **archive, "corrected_final_v2": replay}
        await db.commit()
    return {"formula_version": replay["formula_version"], "listings": len(replay["rows"]), "sequence": sequence}


@router.post("/auto-rebalance-history/{portfolio}/{sequence}/reconcile", response_model=AutoRebalanceStageResponse)
async def reconcile_auto_rebalance(portfolio: str, sequence: int, db: AsyncSession = Depends(get_async_db),
                                   current_user: User = Depends(get_current_user)):
    from .final_reconciliation import recover_final
    workflow = (await db.execute(select(AutoRebalanceWorkflow).where(
        AutoRebalanceWorkflow.user_id == current_user.id, AutoRebalanceWorkflow.portfolio == portfolio,
        AutoRebalanceWorkflow.sequence == sequence,
    ).options(selectinload(AutoRebalanceWorkflow.stages)).with_for_update())).scalar_one_or_none()
    if workflow is None:
        raise HTTPException(404, "Workflow not found")
    if workflow.status not in {"processing", "running", "completed", "partial"}:
        raise HTTPException(409, "Workflow is ineligible for final reconciliation")
    capture = await recover_final(db, workflow)
    return await update_auto_rebalance_stage(portfolio, sequence, "actionables", AutoRebalanceStageUpdateRequest(
        status="completed", summary={"frozen_final": capture, "run_status": "saved calculation",
                                    "recommended_stocks": len(capture["rows"])}), db, current_user)


@router.post("/auto-rebalance-completion-email")
async def queue_auto_rebalance_completion_email(
    body: AutoRebalanceCompletionEmailRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    await require_workflow_policy_schema(db)
    workflow = (await db.execute(
        select(AutoRebalanceWorkflow)
        .where(
            AutoRebalanceWorkflow.user_id == current_user.id,
            AutoRebalanceWorkflow.portfolio == body.portfolio,
            AutoRebalanceWorkflow.sequence == body.sequence,
        )
        .with_for_update()
        .options(selectinload(AutoRebalanceWorkflow.stages))
        .execution_options(populate_existing=True)
    )).scalar_one_or_none()
    if not workflow:
        raise HTTPException(404, detail="Auto-rebalance run not found")
    if not permits_side_effects(workflow.side_effect_policy_json):
        return {"status": "suppressed", "reason": "run_side_effect_policy"}
    stages = {event.stage: event for event in workflow.stages}
    if (
        workflow.status not in {"completed", "partial"}
        or workflow.completed_at is None
        or any(
            stage not in stages
            or stages[stage].status not in {"completed", "partial", "skipped"}
            or stages[stage].completed_at is None
            for stage in AUTO_REBALANCE_STAGE_ORDER if stage != "pairwise" or stage in stages
        )
    ):
        raise HTTPException(
            409,
            detail="Auto-rebalance completion audit is incomplete or unsuccessful; retry after audit persistence succeeds",
        )
    for stage in LLM_STAGES:
        record = stages.get(stage)
        if record is None or record.status == "skipped":
            continue
        if await evidence_only_stage_status(db, workflow, stage, record.summary_json or {}, record.run_id, record.job_id) == record.status:
            continue
        try:
            await validate_execution(
                db, user_id=current_user.id, portfolio=body.portfolio, sequence=body.sequence,
                stage=stage, run_id=record.run_id, job_id=record.job_id, expected_status=record.status,
            )
        except HTTPException as exc:
            raise HTTPException(
                409,
                detail=f"Auto-rebalance {stage} completion is not verified by matching persisted execution evidence",
            ) from exc
    from app.domains.mails.completion_events import PENDING_ACTION, RESOURCE, add_completion_event
    from app.domains.mails.completion_preferences import STOCK_STAGES

    # Client labels and timestamps are retained in the request schema for
    # compatibility, but cannot claim stages that were never persisted.
    completed_stages = [
        label + (" (partial)" if stages[stage].status == "partial" else "")
        for stage, label in STOCK_STAGES
        if stage in stages and stages[stage].status in {"completed", "partial"}
    ]
    if not completed_stages:
        raise HTTPException(409, detail="Auto-rebalance has no completed stages")
    # The workflow lock makes this one durable outbox event per workflow.
    # Broker failures leave it pending for the existing beat recovery job;
    # repeated publishes share its delivery lock and idempotency reservation.
    existing_event = (await db.execute(select(ActivityLog.id).where(
        ActivityLog.user_id == current_user.id,
        ActivityLog.resource_type == RESOURCE,
        ActivityLog.resource_id == workflow.id,
        ActivityLog.action.in_((PENDING_ACTION, "completion.processed", "completion.failed")),
    ).limit(1))).scalar_one_or_none()
    if existing_event is not None:
        return {"status": "already_queued"}

    # Honor markers created by the previous endpoint, without creating new
    # non-durable claims. Historical ambiguous delivery is not retried here.
    dedupe_key = f"auto_rebalance_success_email_sent:{current_user.id}:{body.portfolio}:{body.sequence}"
    redis = _get_redis()
    try:
        legacy_queued = await redis.get(dedupe_key)
    finally:
        await redis.aclose()
    if legacy_queued:
        return {"status": "already_queued"}
    outbox = add_completion_event(db, user_id=current_user.id, resource_id=workflow.id, payload={
        "schema_version": 1, "kind": "auto_rebalance_success",
        "workflow_id": workflow.id, "workflow_sequence": workflow.sequence,
        "segment": "zerodha" if body.portfolio == "india" else "indmoney",
        "stage": "overall", "label": "Overall completion",
        "run_id": f"{body.portfolio}:{body.sequence}", "portfolio": body.portfolio,
        "workflow_label": workflow.label, "completed_at": workflow.completed_at.isoformat(),
        "total_cost_inr": body.total_cost_inr, "total_llm_time": body.total_llm_time,
        "stages_completed": completed_stages,
    })
    await db.flush()
    workflow_events.record(db, workflow.id, "notification.queued", "overall",
                           record_id=outbox.id, status="queued")
    await db.commit()
    return {"status": "queued"}


@router.post("", response_model=RunResponse)
async def create_run(
    body: RunCreate,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    if body.workflow_screen_ids is not None and not body.workflow_swing:
        raise HTTPException(422, detail="Workflow screener admission requires a reserved Swing workflow.")
    if body.workflow_swing:
        portfolio = body.auto_rebalance_portfolio
        if portfolio not in {"india", "indmoney_us"} or not body.auto_rebalance_sequence:
            raise HTTPException(422, detail="Workflow Swing requires a reserved market sequence.")
        parent = await db.scalar(select(AutoRebalanceWorkflow).where(
            AutoRebalanceWorkflow.user_id == current_user.id,
            AutoRebalanceWorkflow.portfolio == portfolio,
            AutoRebalanceWorkflow.sequence == body.auto_rebalance_sequence,
        ).with_for_update())
        if not parent:
            raise HTTPException(404, detail="Workflow not found.")
        if body.auto_rebalance_label != f"{parent.label} (Swing Scan)":
            raise HTTPException(409, detail="Swing label does not match the reserved workflow.")
        prior = await db.scalar(select(Run.id).where(
            Run.user_id == current_user.id, Run.auto_rebalance_portfolio == portfolio,
            Run.auto_rebalance_sequence == parent.sequence, Run.auto_rebalance_label == body.auto_rebalance_label,
        ).order_by(Run.id))
        if prior:
            return await PostgresRunRepository(db).get(prior)
        if parent.status in AUTO_REBALANCE_TERMINAL_STATUSES:
            raise HTTPException(409, detail="This workflow has already ended.")
        newest = await db.scalar(select(AutoRebalanceWorkflow.id).where(
            AutoRebalanceWorkflow.user_id == current_user.id,
            AutoRebalanceWorkflow.portfolio == portfolio,
        ).order_by(AutoRebalanceWorkflow.sequence.desc()).limit(1))
        if newest != parent.id:
            raise HTTPException(409, detail="This workflow has been superseded.")
        if body.workflow_screen_ids is not None:
            from app.domains.scorecards.workflow_screeners import validate_swing_screener_selection

            await validate_swing_screener_selection(db, current_user.id, parent.id, portfolio, body.workflow_screen_ids)
    for t in body.targets:
        if not ProviderFactory.supports(t.provider):
            raise HTTPException(400, detail=f"Unsupported provider: '{t.provider}'")
        if not ProviderFactory.is_configured(t.provider):
            raise HTTPException(
                400,
                detail=f"Provider '{t.provider}' is not configured. Set the API key in your environment.",
            )
        is_compatible, reason = ProviderFactory.model_compatibility(t.provider, t.model)
        if not is_compatible:
            raise HTTPException(
                400,
                detail=(
                    f"Model '{t.model}' for provider '{t.provider}' is currently incompatible. "
                    f"{reason or ''}".strip()
                ),
            )
        if (
            body.polymarket_event_context is not None
            and body.polymarket_event_context.evidence_options.require_fresh_internet_evidence
            and not body.polymarket_event_context.evidence_options.allow_evidence_grounded_non_web_models
            and not _provider_uses_model_side_search(t.provider)
        ):
            raise HTTPException(
                400,
                detail=(
                    f"Model '{t.model}' for provider '{t.provider}' has no model-side search. "
                    "Enable 'Allow evidence-grounded non-web models' or choose a searchable model."
                ),
            )

    redis = _get_redis()
    uc = CreateRunUseCase(session=db, lock=RedisLock(redis))
    try:
        run = await uc.execute(
            CreateRunCommand(
                prompt=body.prompt,
                targets=[RunModelTarget(provider=t.provider, model=t.model) for t in body.targets],
                user_id=UserId(current_user.id),
                polymarket_event_context=(
                    body.polymarket_event_context.model_dump(mode="json")
                    if body.polymarket_event_context is not None
                    else None
                ),
                recommendation_audit=body.recommendation_audit,
                output_source_jobs=body.output_source_jobs,
                prompt_id=body.prompt_id,
                scheduled_at=body.scheduled_at,
                auto_export_enabled=body.auto_export_enabled,
                export_spreadsheet_url=body.export_spreadsheet_url,
                export_sheet_name=body.export_sheet_name,
                export_investment_amount=body.export_investment_amount,
                export_title=body.export_title,
                allow_parallel=body.allow_parallel,
                auto_rebalance_portfolio=body.auto_rebalance_portfolio,
                auto_rebalance_sequence=body.auto_rebalance_sequence,
                auto_rebalance_label=body.auto_rebalance_label,
            )
        )
    except AppException as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)

    return run


@router.get("")
async def list_runs(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    summary: bool = Query(False),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    repo = PostgresRunRepository(db)
    result = await repo.list(
        PagedQuery(page=page, limit=limit),
        user_id=current_user.id,
        summary=summary,
    )
    items = (
        [_serialize_run_list_item(run) for run in result.items]
        if summary
        else [RunResponse.model_validate(run) for run in result.items]
    )
    if not summary and _full_run_list_size_bytes(items) > MAX_FULL_RUN_LIST_RESPONSE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=(
                "The requested full run list exceeds the response budget. "
                "Use summary=true and load a selected run from /runs/{id}."
            ),
        )
    return {
        **result.to_dict(),
        "items": items,
    }


@router.get("/{run_id}", response_model=RunResponse)
async def get_run(
    run_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    repo = PostgresRunRepository(db)
    run = await repo.get(run_id, user_id=current_user.id)
    if not run:
        raise HTTPException(404, detail="Run not found")
    await reconcile_swing(db, run)
    if run.auto_rebalance_portfolio and run.status in (JobStatus.PENDING, JobStatus.PROCESSING):
        from app.domains.api_usage.coverage import summarize_attempt_coverage
        from app.domains.api_usage.models import ApiUsageAttemptEvent as Event
        jobs = [link.job for link in run.run_jobs if link.job]
        # Prefer the job total when settled. Price reported attempts only for jobs
        # without a total, so polling across batch completions never counts both.
        costs = [job.estimated_cost for job in jobs if job.estimated_cost is not None]
        outstanding = [job.id for job in jobs if job.estimated_cost is None]
        if outstanding:
            events = await db.scalars(select(Event).where(Event.user_id == current_user.id,
                Event.job_id.in_(outstanding)).order_by(Event.started_at, Event.event_id).limit(1024))
            summary = summarize_attempt_coverage(events.all(), max_event_rows=1024)["summary"]
            costs.extend(value for value in (summary["known_token_estimate_subtotal_usd"],
                         summary["known_tool_estimate_subtotal_usd"]) if value is not None)
        run.observed_cost_usd = sum(costs) if costs else None
    return run


@router.post("/{run_id}/cancel", response_model=RunResponse)
async def cancel_run(
    run_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    repo = PostgresRunRepository(db)
    run = await repo.get(run_id, user_id=current_user.id)
    if not run:
        raise HTTPException(404, detail="Run not found")
    if run.user_id != current_user.id:
        raise HTTPException(403, detail="Not allowed")

    if run.status in {JobStatus.COMPLETED, JobStatus.FAILED}:
        return run

    run.status = JobStatus.FAILED
    run.export_status = "failed"
    run.export_error = "Cancelled by user"

    run_job_rows = await db.execute(
        select(RunJob).where(RunJob.run_id == run_id)
    )
    run_jobs = run_job_rows.scalars().all()
    jobs: list[Job] = []
    if run_jobs:
        job_ids = [rj.job_id for rj in run_jobs]
        jobs_rows = await db.execute(select(Job).where(Job.id.in_(job_ids)))
        jobs = jobs_rows.scalars().all()
        for job in jobs:
            if job.status in {JobStatus.SCHEDULED, JobStatus.PENDING, JobStatus.PROCESSING}:
                job.status = JobStatus.FAILED
                job.error_message = "Cancelled by user"
                if run.auto_export_enabled:
                    job.export_status = "failed"
                    job.export_error = "Cancelled by user"

    await db.commit()

    from app.domains.jobs.tasks import _publish_job_update, _publish_run_update

    for job in jobs:
        if job.status == JobStatus.FAILED and (job.error_message or "").lower().find("cancelled") >= 0:
            _publish_job_update(job)
            await revoke_registered_job_task(job.id)

    run = await repo.get(run_id, user_id=current_user.id)
    if not run:
        raise HTTPException(404, detail="Run not found")
    _publish_run_update(
        run.id,
        run.user_id,
        run.status,
        run.current_stage,
        run.export_status,
        run.export_error,
        run.exported_at.isoformat() if run.exported_at else None,
        run.exported_sheet_url,
    )
    return run
