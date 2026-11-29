"""Resolve discovery provenance against the final's pinned Stage 2 publication."""
from sqlalchemy import select

from app.domains.jobs.models import Job
from app.domains.runs.models import AutoRebalanceWorkflowStage as Stage, RunJob
from .screener_library import read_library
from .storage import of_kind


def row_labels(row, models, names):
    matches = {models[j] for j in row.get("sources", []) if j in models}
    sources = {ref.split(":", 1)[0] for ref in row.get("screener_runs", [])}
    labels = []
    if matches or "swing" in sources:
        labels.append(f"Swing Scan ({len(matches)}/{len(set(models.values()))})" if matches else "Swing Scan")
    if "bottom" in sources:
        labels.append("Bottom Fishing")
    labels.extend(names.get(key, key) for key in sorted(sources - {"swing", "bottom"}))
    return labels


async def final_response(db, item, owner, portfolio):
    from datetime import timezone
    result = {"id": item.id, "updated_at": item.row.created_at.replace(tzinfo=timezone.utc), **item.result_json}
    if portfolio != "india" or not result.get("revision_id"):
        return result
    manifest = Stage.summary_json["manifest"]
    revision = (await db.execute(select(manifest["swing_job_ids"], manifest["screener_runs"], Stage.created_at)
        .where(Stage.id == result["revision_id"], Stage.workflow_id == item.row.workflow_id, of_kind("revision")))).first()
    if revision is None:
        return result
    jobs, refs, captured_at = revision
    runs = [int(ref[6:]) for ref in refs or {} if ref.startswith("swing:") and ref[6:].isdigit()]
    pinned_runs = select(RunJob.run_id).where(RunJob.job_id.in_(jobs or []))
    model_rows = await db.execute(select(Job.id, Job.provider, Job.model).join(RunJob, RunJob.job_id == Job.id)
        .where(Job.user_id == owner, Job.created_at <= captured_at, RunJob.run_id.in_(runs or pinned_runs)))
    models = {j: (provider, model) for j, provider, model in model_rows}
    names = {}
    if any(ref.startswith("custom-") for ref in refs or {}):
        _, library = await read_library(db, owner)
        names = {r["id"]: r["name"] for r in library["custom"]}
    return {**result, "rows": [{**row, "screeners": row_labels(row, models, names)} for row in result["rows"]]}
