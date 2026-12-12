"""Resolve discovery provenance against the final's pinned Stage 2 publication."""
from sqlalchemy import select

from app.domains.jobs.models import Job
from app.domains.runs.models import AutoRebalanceWorkflowStage as Stage, RunJob
from .discovery_provenance import row_provenance, saved_native_tiers
from .screener_library import BULK_NAME, BULK_SCREENER, CSV_NAME, CSV_SCREENER, read_library
from .storage import Workflow, of_kind
from .screener_queries import NAMES as CSV_SCAN_NAMES


def row_labels(row, jobs_run, names):
    matches = jobs_run.intersection(row.get("sources", []))
    sources = {ref.split(":", 1)[0] for ref in row.get("screener_runs", [])}
    labels = []
    if matches or "swing" in sources:
        labels.append(f"Swing Scan ({len(matches)}/{len(jobs_run)})" if matches else "Swing Scan")
    if "bottom" in sources:
        labels.append("Bottom Fishing")
    if BULK_SCREENER in sources:
        labels.append(BULK_NAME)
    if CSV_SCREENER in sources:
        labels.append(CSV_NAME)
    labels.extend(names.get(key, key) for key in sorted(sources - {"swing", "bottom", BULK_SCREENER, CSV_SCREENER}))
    return labels


async def final_response(db, item, owner, portfolio):
    from datetime import timezone
    result = {"id": item.id, "updated_at": item.row.created_at.replace(tzinfo=timezone.utc), **item.result_json}
    if not result.get("revision_id"):
        return result
    manifest = Stage.summary_json["manifest"]
    fields = [manifest["swing_job_ids"], manifest["screener_runs"], Stage.created_at]
    if portfolio == "indmoney_us":
        fields.extend([manifest["snapshot_id"].as_integer(), manifest["snapshot_at"].as_string()])
    revision = (await db.execute(select(*fields).select_from(Stage).join(Workflow)
        .where(Stage.id == result["revision_id"], Workflow.user_id == owner,
               Workflow.portfolio == portfolio, of_kind("revision")))).first()
    if revision is None:
        return result
    jobs, refs, captured_at = revision[:3]
    refs = refs or {}
    runs = [int(ref[6:]) for ref in refs if ref.startswith("swing:") and ref[6:].isdigit()]
    pinned_runs = select(RunJob.run_id).where(RunJob.job_id.in_(jobs or []))
    job_ids = await db.scalars(select(Job.id).join(RunJob, RunJob.job_id == Job.id)
        .where(Job.user_id == owner, Job.created_at <= captured_at, RunJob.run_id.in_(runs or pinned_runs)))
    jobs_run = set(job_ids)
    names = dict(CSV_SCAN_NAMES)
    if any(ref.startswith("custom-") for ref in refs):
        _, library = await read_library(db, owner)
        names.update({r["id"]: r["name"] for r in library["custom"]})
    tiers = await saved_native_tiers(db, owner, portfolio, result["rows"], refs)
    rows = [{**row, "screeners": row_labels(row, jobs_run, names),
             "screener_provenance": row_provenance(row, refs, names, portfolio, tiers)} for row in result["rows"]]
    if portfolio == "indmoney_us":
        return {**result, "snapshot_id": revision[3], "snapshot_at": revision[4], "rows": rows}
    from .rebalance_identity import verified_dual_venues
    groups = {r["listing"]: {"isin": r["isin"], "listings": r["venue_listings"]}
              for r in result["rows"] if r.get("venue_listings")}
    # Older manifests can have separate research rows for the held and screened venues.
    if not groups and any(row.get("exchange") == "BSE" for row in result["rows"]):
        groups.update(await verified_dual_venues(result["rows"]))
    return {**result, "dual_venues": groups, "rows": rows}
