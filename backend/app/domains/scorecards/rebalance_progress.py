"""Publish Rebalance checkpoint projections without depending on a browser poll."""
from sqlalchemy import select

from . import rebalance_output, rebalance_readiness, storage
from .universe import digest


TERMINAL_JOBS = {"partial", "completed", "failed", "cancelled"}


def project_records(manifest, jobs, research, roadmap):
    if not roadmap:
        return rebalance_output.project(manifest, jobs)
    rubric_input = {**manifest, "research_horizon_weeks": roadmap["horizon_weeks"]} if "horizon_weeks" in roadmap else manifest
    result = rebalance_output.project(rubric_input, jobs, rubric_mode=roadmap["mode"], research=research)
    return {**result, "rebalance_policy": roadmap}


async def project(db, attempt, revision, jobs, base, *, owner, portfolio):
    settings = attempt.data["settings"]
    research = jobs[-1][-1] if jobs else None
    if not research and settings.get("packet_id"):
        packet = await storage.lookup(db, owner, portfolio, "packet", settings["packet_id"])
        if packet and packet.data["revision_id"] == revision.id:
            research = packet.data.get("research")
    roadmap = settings.get("rebalance_policy")
    processing = base["completed"] < base["jobs"] or not jobs
    # The incumbent doesn't need to recompute its shadow on every polling tick.
    result = project_records(revision.manifest, jobs, research,
                             None if processing and roadmap and roadmap["mode"] == "shadow" else roadmap)
    if roadmap:
        result["rebalance_policy"] = roadmap
    if processing:
        terminal_ids = {job.id for job, *_ in jobs if job.status in TERMINAL_JOBS}
        result["errors"] = [error for error in result["errors"] if error.get("job_id") in terminal_ids]
    if settings.get("repair_fields"):
        from .rebalance_recovery import combine

        parent = await storage.lookup(db, owner, portfolio, "attempt", settings["parent"])
        if parent and parent.data["revision_id"] == revision.id and parent.data.get("card") == "rebalance" and parent.result_json:
            result = combine(parent.result_json, result, settings["repair_fields"],
                             market=revision.manifest.get("market", "india"))
            if roadmap:
                result["rebalance_policy"] = roadmap
    scored = sum(row["score"] is not None for row in result["rows"])
    if processing:
        status = "processing"
    elif not result["errors"] and all(row["coverage"] == "Complete" for row in result["rows"]):
        status = "completed"
    else:
        status = "partial" if scored else "unassessed"
    result.update(base, status=status, scored=scored, research_notices=(research or {}).get("notices", []),
                  source_hashes={str(job.id): digest(getattr(job, "response", None) or "") for job, *_ in jobs})
    if settings.get("shared_scorecard"):
        result.update(shared_method_version=1, as_of=revision.manifest["as_of"])
    if research and research.get("readiness_version"):
        rebalance_readiness.annotate(result, research, score_supported_factors=settings.get("score_supported_factors", False))
    return result


async def terminal_output(db, workflow_id, revision_id):
    stage = storage.Stage
    data = stage.summary_json
    candidate = await db.scalar(select(stage).where(
        stage.workflow_id == workflow_id, storage.of_kind("attempt", revision_id),
        data["card"].as_string() == "rebalance",
    ).order_by(stage.id.desc()).limit(1))
    if candidate and candidate.status in {"completed", "partial"}:
        doc = storage.Document(candidate)
        result = doc.result_json or {}
        if result.get("rebalance_version") == 2 and result.get("scored", 0) > 0:
            return doc
    return None


async def reconcile_pending_final(db, user, portfolio, workflow_id, revision_id):
    """Advance only an existing progressive final that explicitly requested this card."""
    from .router import Finalize, build_final

    workflow = await db.scalar(select(storage.Workflow).where(
        storage.Workflow.id == workflow_id, storage.Workflow.user_id == user.id,
        storage.Workflow.portfolio == portfolio,
    ).with_for_update())
    if not workflow or workflow.status == "cancelled":
        return
    prior = await storage.latest_final(db, user.id, portfolio, workflow.sequence)
    if not prior or prior.data["revision_id"] != revision_id:
        return
    result = prior.result_json
    pins = result.get("attempts", {})
    pending = result.get("pending_cards", [])
    policy = result.get("policy", {})
    if ("rebalance" in pins or "rebalance" not in pending or not policy.get("redistribute_unavailable")
            or policy.get("weights", {}).get("rebalance", 0) <= 0):
        return
    if not await terminal_output(db, workflow.id, revision_id):
        return
    request = Finalize(sequence=workflow.sequence, attempts=pins, pending_cards=pending,
                       selected_cards=result.get("selected_cards"), **policy)
    # Pydantic converts integer action values to floats. Preserve the validated
    # snapshot's exact JSON representation so equivalent retries share a key.
    request = request.model_copy(update={"actions": policy.get("actions")})
    return await build_final(portfolio, revision_id, request, db, user)
