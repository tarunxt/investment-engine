"""Settle Swing jobs whose provider execution has lost or relinquished ownership."""
from math import isfinite
from time import time

from sqlalchemy import select

from app.domains.jobs.execution_claim import KEY, TERMINAL
from app.domains.jobs.models import Job
from app.domains.jobs.output_runtime import configure_output_context, output_validation_metadata, reset_output_context
from app.domains.jobs.stage_status import aggregate_stage_status
from app.domains.runs.models import Run, RunJob
from app.domains.runs.run_identity import analysis_run_identity
from app.shared.types import JobStatus


def stopped_claim(job, now):
    claim = (job.runtime_metadata_json or {}).get(KEY) or {}
    if job.status != JobStatus.PROCESSING or job.scheduled_at or claim.get("provider_started") is not True:
        return None
    if claim.get("state") == "reconciliation_needed":
        # The worker already fenced this attempt. Its saved failure can be
        # published without waiting for the lease to expire or replaying it.
        return claim
    expiry = claim.get("expires_at")
    if claim.get("state") == "owned" and type(expiry) in (int, float) and isfinite(expiry) and expiry <= now:
        return claim
    return None


async def reconcile_swing(db, run):
    if (run.status != JobStatus.PROCESSING or not run.auto_rebalance_sequence
            or analysis_run_identity(run).stage != "swing"):
        return
    stage = run.current_stage
    jobs = [link.job for link in run.run_jobs if link.stage == stage and link.job is not None]
    now = time()
    if not jobs or not (all(j.status in TERMINAL for j in jobs) or any(stopped_claim(j, now) for j in jobs)):
        return

    # Serialize competing pollers. Refresh the identity map after acquiring locks
    # so cancellation, renewal or a newer stage always wins over a stale read.
    locked = (await db.execute(select(Run.status, Run.current_stage).where(Run.id == run.id)
              .with_for_update())).one()
    if locked.status != JobStatus.PROCESSING or locked.current_stage != stage:
        return
    jobs = (await db.execute(select(Job).join(RunJob, RunJob.job_id == Job.id)
            .where(RunJob.run_id == run.id, RunJob.stage == stage)
            .order_by(Job.id).with_for_update(of=Job)
            .execution_options(populate_existing=True))).scalars().all()
    if not jobs:
        return
    changed = False
    now = time()
    for job in jobs:
        claim = stopped_claim(job, now)
        if claim is None:
            continue
        metadata = job.runtime_metadata_json
        if not job.response or claim.get("pending_calls") != 0:
            diagnostic = (metadata.get("failure_diagnostics") or {}).get("exception_message")
            job.status = JobStatus.FAILED
            if diagnostic:
                job.error_message = diagnostic
            elif job.response:
                job.error_message = "Swing Scan lost worker ownership with an unconfirmed provider call."
            else:
                job.error_message = "Swing Scan ended before the worker saved a provider response."
        else:
            token = configure_output_context(job, {"run_id": str(run.id)})
            try:
                validation = output_validation_metadata(job.response)
            finally:
                reset_output_context(token)
            if validation and validation.get("safe_to_render"):
                job.status = JobStatus.PARTIAL
                job.error_message = "Recovered validated Swing output after worker ownership ended."
            else:
                job.status = JobStatus.FAILED
                job.error_message = "Saved Swing response failed contract validation after worker ownership ended."
            metadata = {**metadata, "deterministic_output": validation}
        job.runtime_metadata_json = {**metadata, "swing_reconciliation": job.error_message}
        changed = True
    status = aggregate_stage_status(j.status for j in jobs)
    if changed or run.status != status:
        run.status = status
        await db.commit()
