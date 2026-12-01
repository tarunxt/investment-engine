from __future__ import annotations

from app.domains.jobs.resource_policy import validate_prompt, validate_targets
from app.domains.jobs.resource_validation import validate_model_identifiers

from app.domains.runs.run_identity import guard_workflow_dispatch
from app.core.recovery import recovery_mode, require_equity_analysis

import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.ai_providers.availability import filter_recently_available_targets
from app.domains.jobs.models import Job
from app.domains.jobs.output_sources import OutputSourceJobReference, freeze_output_source_context
from app.domains.jobs.repository import PostgresJobRepository
from app.domains.runs.models import Run, RunJob
from app.domains.runs.spend_guard import SpendLimitError, check_run_requests
from app.domains.runs.presentation import build_run_prompt_preview
from app.domains.runs.repository import PostgresRunRepository
from app.infrastructure.database.outbox.dispatch import obligation, dispatch_one
from app.domains.jobs.admission import utc_schedule
from app.infrastructure.locks.redis_lock import LockAcquisitionError, RedisLock
from app.shared.exceptions import ConflictException, ValidationException
from app.shared.types import JobStatus, UserId


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunModelTarget:
    provider: str
    model: str


@dataclass(frozen=True)
class CreateRunCommand:
    prompt: str
    targets: list[RunModelTarget]
    user_id: UserId
    recommendation_audit: Any | None = None
    polymarket_event_context: dict[str, Any] | None = None
    output_source_jobs: list[OutputSourceJobReference] | None = None
    scorecard_attempt_id: int | None = None
    batch_prompts: tuple[str, ...] = ()
    scorecard_batches: tuple[dict, ...] = ()
    prompt_id: int | None = None
    scheduled_at: datetime | None = None
    auto_export_enabled: bool = False
    export_spreadsheet_url: str | None = None
    export_sheet_name: str | None = None
    export_investment_amount: str | None = None
    export_title: str | None = None
    stagger_gemini: bool = True
    allow_parallel: bool = False
    auto_rebalance_portfolio: str | None = None
    auto_rebalance_sequence: int | None = None
    auto_rebalance_label: str | None = None


class CreateRunUseCase:
    def __init__(self, session: AsyncSession, lock: RedisLock) -> None:
        self._session = session
        self._run_repo = PostgresRunRepository(session)
        self._job_repo = PostgresJobRepository(session)
        self._lock = lock

    async def execute(self, cmd: CreateRunCommand) -> Run:
        require_equity_analysis(cmd.auto_rebalance_portfolio, cmd.polymarket_event_context)
        validate_prompt(cmd.prompt)
        if cmd.scorecard_batches and (not cmd.scorecard_attempt_id or len(cmd.scorecard_batches) != len(cmd.batch_prompts)):
            raise ValidationException("Scorecard assignments must match their dispatched prompts.")
        for batch_prompt in cmd.batch_prompts:
            validate_prompt(batch_prompt)
        validate_targets(cmd.targets)
        for target in cmd.targets:
            validate_model_identifiers(target.provider, target.model)

        from app.domains.runs.side_effect_policy import execution_allows_side_effects
        if recovery_mode() or not await execution_allows_side_effects(self._session, cmd):
            # Existing six-stage UI requests sheet exports; contain that optional
            # side effect while preserving queued analysis and database results.
            cmd = replace(cmd, auto_export_enabled=False)
        if not cmd.targets:
            raise ValidationException("At least one (provider, model) target is required.")
        if cmd.output_source_jobs is not None and cmd.polymarket_event_context is not None:
            raise ValidationException("Equity output sources cannot be combined with Polymarket context.")
        output_source_context = await freeze_output_source_context(
            self._session, user_id=int(cmd.user_id), target=cmd, references=cmd.output_source_jobs,
        )

        targets, blocked_targets = await filter_recently_available_targets(
            self._session,
            cmd.targets,
        )
        if blocked_targets:
            logger.warning(
                "Skipping temporarily unavailable provider targets: %s",
                ", ".join(
                    f"{target.provider}/{target.model}"
                    for target, _availability in blocked_targets
                ),
            )
        if cmd.scorecard_attempt_id and blocked_targets:
            raise ValidationException("A selected scorecard model is temporarily unavailable")
        if not targets:
            reasons = "; ".join(
                availability.reason
                or f"{target.provider}/{target.model} is unavailable"
                for target, availability in blocked_targets
            )
            raise ValidationException(
                "No selected AI target is currently available. " + reasons
            )

        try:
            await check_run_requests(self._session, cmd, targets)
        except SpendLimitError as exc:
            raise ValidationException(str(exc)) from exc

        now = datetime.now(timezone.utc)
        scheduled_at = utc_schedule(cmd.scheduled_at)
        is_future = scheduled_at is not None and scheduled_at > now
        initial_status = JobStatus.SCHEDULED if is_future else JobStatus.PENDING

        # Auto-generate Google Sheets settings if auto-export is enabled
        export_url = cmd.export_spreadsheet_url
        export_sheet_name = cmd.export_sheet_name or now.strftime("%b %d")  # e.g., "May 22"

        if cmd.auto_export_enabled and not export_url:
            # Try to get user's master sheet, if available
            from sqlalchemy import select
            from app.domains.auth.models import UserProfile

            user_profile_result = await self._session.execute(
                select(UserProfile).where(UserProfile.user_id == cmd.user_id)
            )
            user_profile = user_profile_result.scalar_one_or_none()

            if user_profile and user_profile.google_sheets_master_url:
                export_url = user_profile.google_sheets_master_url

        lock_key = f"run:create:{cmd.user_id}:{cmd.prompt[:40]}"
        try:
            async with self._lock.acquire(lock_key, ttl=15, timeout=5):
                if not cmd.allow_parallel:
                    active_run = await self._run_repo.get_latest_active_for_user(int(cmd.user_id))
                    if active_run is not None:
                        raise ConflictException(
                            f"Run #{active_run.id} is already in progress. Confirm to run multiple jobs."
                        )
                await guard_workflow_dispatch(self._session, cmd.user_id, cmd.auto_rebalance_portfolio, cmd.auto_rebalance_sequence)
                run = Run(
                    user_id=cmd.user_id,
                    prompt=cmd.prompt,
                    prompt_preview=build_run_prompt_preview(cmd.prompt),
                    prompt_id=cmd.prompt_id,
                    status=initial_status,
                    current_stage=1,
                    auto_export_enabled=cmd.auto_export_enabled,
                    export_spreadsheet_url=export_url,
                    export_sheet_name=export_sheet_name,
                    export_investment_amount=cmd.export_investment_amount,
                    export_title=cmd.export_title,
                    export_status="pending" if cmd.auto_export_enabled else "disabled",
                    auto_rebalance_portfolio=cmd.auto_rebalance_portfolio,
                    auto_rebalance_sequence=cmd.auto_rebalance_sequence,
                    auto_rebalance_label=cmd.auto_rebalance_label,
                )
                await self._run_repo.create(run)  # flush → run.id populated

                jobs: list[Job] = []
                if cmd.scorecard_attempt_id is not None:
                    from app.domains.scorecards.storage import lookup
                    attempt = await lookup(self._session, int(cmd.user_id), cmd.auto_rebalance_portfolio,
                                           "attempt", cmd.scorecard_attempt_id, sequence=cmd.auto_rebalance_sequence)
                    if attempt is None or attempt.row.run_id is not None:
                        raise ConflictException("Scorecard attempt is missing or already dispatched")
                    attempt.row.run_id = run.id
                default_context = output_source_context if output_source_context is not None else cmd.polymarket_event_context
                batch_jobs = ((i, prompt, target) for i, prompt in enumerate(cmd.batch_prompts or (cmd.prompt,)) for target in targets)
                for index, prompt, target in batch_jobs:
                    job = Job(
                        prompt=prompt,
                        provider=target.provider,
                        model=target.model,
                        user_id=cmd.user_id,
                        status=initial_status,
                        request_context_json=cmd.scorecard_batches[index] if cmd.scorecard_batches else default_context,
                        scheduled_at=scheduled_at.replace(tzinfo=None) if scheduled_at else None,
                        auto_rebalance_portfolio=cmd.auto_rebalance_portfolio,
                        auto_rebalance_sequence=cmd.auto_rebalance_sequence,
                        auto_rebalance_label=cmd.auto_rebalance_label,
                    )
                    self._session.add(job)
                    jobs.append(job)

                await self._session.flush()  # populate job IDs

                messages = []
                gemini_offset = 0
                for job in jobs:
                    self._session.add(RunJob(run_id=run.id, job_id=job.id, stage=1))
                    offset = 0
                    if cmd.stagger_gemini and job.provider.strip().lower() == "gemini":
                        offset = gemini_offset
                        gemini_offset += 20
                    eta = (scheduled_at if is_future else now) + timedelta(seconds=offset)
                    message = obligation(job, eta)
                    self._session.add(message)
                    messages.append(message)

                from app.core.config import settings
                if settings.recommendation_audit_enabled:
                    from app.domains.recommendation_audit.capture import freeze_input
                    await self._session.run_sync(lambda session: freeze_input(session, run, jobs, cmd.recommendation_audit))
                await self._session.commit()

        except LockAcquisitionError:
            raise ConflictException("Another run creation is in progress. Retry shortly.")

        # Every child already has a durable obligation. A failed publication
        # preserves prior acknowledgements and leaves later children pending.
        run_id = run.id
        message_ids = [message.id for message in messages]
        for message_id in message_ids:
            await dispatch_one(self._session, message_id)

        # Re-fetch with all relationships loaded for the response
        result = await self._run_repo.get(run_id)
        assert result is not None, f"Run {run_id} not found after creation"
        return result

