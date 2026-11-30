"""Validate audit references and LLM outcomes against persisted execution."""
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.jobs.models import Job
from app.domains.runs.models import AutoRebalanceWorkflowStage as Stage, Run, RunJob
from app.domains.runs.run_identity import analysis_run_identity

LLM_STAGES = ("threats", "swing", "rebalance", "technical", "pairwise")
INDEPENDENT_EVIDENCE_STAGES = {"technical", "pairwise", "rebalance", "threats"}


def evidence_only_status(attempt, stage, revision_id):
    from app.domains.scorecards.storage import prefix

    if stage not in INDEPENDENT_EVIDENCE_STAGES or type(revision_id) is not int or not attempt:
        return None
    data = attempt.summary_json or {}
    result = data.get("result") or {}
    if (not attempt.stage.startswith(prefix("attempt", revision_id)) or attempt.run_id is not None
            or attempt.job_id is not None or data.get("card") != stage or data.get("revision_id") != revision_id
            or result.get("id") != attempt.id or result.get("jobs") != 0 or result.get("status") != attempt.status):
        return None
    if attempt.status == "completed":
        return "completed"
    if attempt.status in {"partial", "unassessed"}:
        return "partial"


async def evidence_only_stage_status(db, workflow, stage, summary, run_id, job_id):
    if workflow.portfolio != "india" or stage not in INDEPENDENT_EVIDENCE_STAGES or run_id or job_id:
        return None
    receipt = summary.get("final_inputs")
    if not isinstance(receipt, dict) or type(receipt.get("attempt")) is not int:
        return None
    attempt = await db.scalar(select(Stage).where(Stage.id == receipt["attempt"], Stage.workflow_id == workflow.id))
    return evidence_only_status(attempt, stage, receipt.get("stage2_revision"))


async def evidence_only_final_attempts(db, workflows):
    """Find the exact saved inputs of a terminal final for older workflow history."""
    from app.domains.scorecards.storage import of_kind

    captures = {}
    for workflow in workflows:
        actionables = next((row for row in workflow.stages if row.stage == "actionables"), None)
        if actionables and actionables.status in {"completed", "partial"}:
            capture = (actionables.summary_json or {}).get("frozen_final") or {}
            final_id = capture.get("final_id")
            if (capture.get("schema") == "independent-scorecards-v1" and capture.get("workflow_sequence") == workflow.sequence
                    and type(final_id) is int):
                captures[workflow.id] = final_id
    if not captures:
        return {}
    finals = (await db.scalars(select(Stage).where(Stage.id.in_(captures.values()), of_kind("final")))).all()
    sources = {}
    for final in finals:
        if captures.get(final.workflow_id) != final.id:
            continue
        result = (final.summary_json or {}).get("result") or {}
        for card, attempt_id in (result.get("attempts") or {}).items():
            if card in INDEPENDENT_EVIDENCE_STAGES and type(attempt_id) is int:
                sources[(final.workflow_id, attempt_id)] = (card, result.get("revision_id"))
    if not sources:
        return {}
    attempts = (await db.scalars(select(Stage).where(Stage.id.in_({i for _, i in sources}), of_kind("attempt")))).all()
    verified = {}
    for attempt in attempts:
        card, revision = sources.get((attempt.workflow_id, attempt.id), (None, None))
        if status := evidence_only_status(attempt, card, revision):
            verified.setdefault(attempt.workflow_id, {})[card] = (attempt, status)
    return verified


def _status(record):
    return getattr(record.status, "value", str(record.status)).lower()


async def validate_execution(
    db: AsyncSession, *, user_id: int, portfolio: str, sequence: int,
    stage: str, run_id: int | None, job_id: int | None,
    expected_status: str | None = None, verify_pair: bool = True,
) -> None:
    records = {}
    for kind, model, record_id in (("run", Run, run_id), ("job", Job, job_id)):
        if record_id is None:
            continue
        record = (await db.execute(select(model).where(
            model.id == record_id, model.user_id == user_id,
        ))).scalar_one_or_none()
        if record is None:
            raise HTTPException(404, detail=f"Referenced {kind} not found")
        if record.auto_rebalance_portfolio != portfolio or record.auto_rebalance_sequence != sequence:
            raise HTTPException(422, detail=f"Referenced {kind} belongs to another auto-rebalance")
        if analysis_run_identity(record).stage != stage:
            raise HTTPException(422, detail=f"Referenced {kind} belongs to another auto-rebalance stage")
        records[kind] = record
    if verify_pair and run_id is not None and job_id is not None:
        link = (await db.execute(select(RunJob.id).where(
            RunJob.run_id == run_id, RunJob.job_id == job_id,
        ).limit(1))).scalar_one_or_none()
        if link is None:
            raise HTTPException(422, detail="Referenced job does not belong to the referenced run")
    if expected_status is None:
        return
    aggregate = records.get("run") or records.get("job")
    aggregate_status = _status(aggregate) if aggregate is not None else None
    if "run" in records:
        children = list((await db.execute(select(Job).join(RunJob, RunJob.job_id == Job.id).where(
            RunJob.run_id == run_id, Job.user_id == user_id,
        ))).scalars())
        statuses = {_status(child) for child in children}
        if statuses and statuses <= {"completed", "partial", "failed", "cancelled"} and "completed" in statuses and statuses != {"completed"}:
            aggregate_status = "partial"
    child_statuses = {"completed", "partial", "failed"} if expected_status == "partial" else {"completed"}
    if (
        aggregate is None or aggregate_status != expected_status
        or ("run" in records and "job" in records and _status(records["job"]) not in child_statuses)
    ):
        raise HTTPException(
            409,
            detail=f"Auto-rebalance {stage} completion is not verified by matching persisted execution evidence",
        )
