"""Bind Pairwise job receipts to frozen assignments and project usable work."""
from collections import defaultdict
from datetime import datetime, timezone

from app.domains.jobs.output_sources import scorecard_batch_for_job
from app.domains.runs.models import Run
from sqlalchemy import select

from . import pair_evidence, pair_plan
from .scoring import project
from .universe import digest

TERMINAL = frozenset({"partial", "completed", "failed", "cancelled"})


def batch_id(keys, pairs):
    return digest([keys, pairs])


def _retry_rescued(result, parent):
    if parent is None or "attempted_pairs" not in parent or "batch_diagnostics" not in parent:
        return None

    def receipt_edges(data):
        unresolved_receipts = {tuple(sorted(pair)) for issue in data["batch_diagnostics"] for pair in issue.get("pairs", [])}
        return {tuple(sorted(pair)) for pair in data["attempted_pairs"]} - unresolved_receipts

    def judged(rows):
        return {(row["listing"], item["opponent"]) for row in rows for item in row["comparisons"]
                if row["listing"] < item["opponent"] and item["verdict"] != "UNKNOWN"}

    return len(receipt_edges(result) & receipt_edges(parent) & (judged(result["rows"]) - judged(parent["rows"])))


def _runtime(attempt, result, *, preview=False, terminal=False, parent=None):
    previous = attempt.data.get("preview")
    recorded = dict(result.get("runtime_evidence", (previous or {}).get("runtime_evidence", {})))
    observed = datetime.now(timezone.utc).isoformat()
    if preview and previous is None:
        recorded.setdefault("preview_at", observed)
    counts = result["pair_counts"]
    if counts["judged"] and not (previous or {}).get("pair_counts", {}).get("judged"):
        recorded.setdefault("scored_at", observed)
    if terminal:
        recorded.setdefault("terminal_at", observed)
    if "attempted_pairs" in result and not preview:
        attempted = {tuple(sorted(pair)) for pair in result["attempted_pairs"]}
        votes = pair_plan.saved_votes(result["rows"])
        recorded["abstained"] = sum(bool(records) and all(vote["result"] == "UNKNOWN" for vote in records.values())
                                     for edge, records in votes.items() if edge in attempted)
        recorded["retry_rescued"] = _retry_rescued(result, parent)
    result["runtime_evidence"] = recorded


def observations(jobs, settings):
    """Require valid assignment context for new jobs and preserve archived v2 order."""
    planned = {batch_id(keys, pairs): (keys, pairs) for keys, pairs in settings["assignments"]}
    contexts = [scorecard_batch_for_job(job) for job in jobs]
    if not settings.get("pair_batch_identity") and not any(contexts) and len(jobs) == len(planned):
        return [(job, keys, pairs) for job, (keys, pairs) in zip(jobs, planned.values())], []

    receipts = defaultdict(list)
    diagnostics = []
    for job, context in zip(jobs, contexts):
        if not context or context.get("card") != "pairwise":
            diagnostics.append({"job_id": job.id, "code": "assignment_context_missing"})
            continue
        identity = batch_id(context.get("listings"), context.get("pairs_v2"))
        if identity not in planned or (
            settings.get("pair_batch_identity") and context.get("pair_batch_id") != identity
        ):
            diagnostics.append({"job_id": job.id, "code": "assignment_context_mismatch"})
            continue
        receipts[identity].append(job)
    accepted = []
    for identity, (keys, pairs) in planned.items():
        matches = receipts[identity]
        if len(matches) != 1:
            diagnostics.append({"batch_id": identity, "code": "assignment_duplicate" if matches else "assignment_missing",
                                "job_ids": [job.id for job in matches], "pairs": pairs})
            continue
        accepted.append((matches[0], keys, pairs))
    return accepted, diagnostics


async def snapshot(db, attempt, revision, packets, parent, previous, jobs):
    settings = attempt.data["settings"]
    matched, diagnostics = observations(jobs, settings)
    terminal = [(j, settings.get("vote_slot", 0), keys, pairs, packets)
                for j, keys, pairs in matched if j.status in TERMINAL]
    planned = len(settings["assignments"])
    processing = len(terminal) < planned
    if processing and len(terminal) == len(matched) and attempt.row.run_id is not None:
        # A terminal run with missing or corrupt linkage must yield a repairable partial
        # attempt. An active run can still attach its jobs or finish outbox delivery.
        state = await db.scalar(select(Run.status).where(Run.id == attempt.row.run_id))
        processing = state is not None and state not in TERMINAL

    result = project("pairwise", revision.manifest, terminal)
    if not processing:
        result["errors"].extend({"reason": d["code"], **d} for d in diagnostics)
    result = pair_plan.project_plan(revision.manifest, packets, settings["pair_mode"], result,
                                    parent.result_json if parent else None, previous.get("packets"), jobs=planned)
    result["source_hashes"] = {str(j.id): digest(j.response or "") for j, *_ in terminal}
    result["batch_diagnostics"] = diagnostics
    result["attempted_pairs"] = [pair for _, _, _, pairs, _ in terminal for pair in pairs]
    if not processing:
        # A durable planned batch missing its receipt may have run before the
        # linkage was lost. Bound recovery in that case, too.
        result["attempted_pairs"].extend(pair for entry in diagnostics for pair in entry.get("pairs", []))
    if not processing:
        costs = [j.estimated_cost for j, *_ in terminal]
        if costs and all(value is not None for value in costs):
            from app.domains.fx_rates.service import load_persisted_usd_inr_rate
            fx = await load_persisted_usd_inr_rate()
            result["attempt_cost_inr"] = round(sum(costs) * fx.value, 2) if fx.value else None
        if terminal and all(j.created_at and j.updated_at for j, *_ in terminal):
            result["attempt_elapsed_seconds"] = max(
                0, (max(j.updated_at for j, *_ in terminal) - min(j.created_at for j, *_ in terminal)).total_seconds(),
            )
    result["completed"] = len(terminal)
    _runtime(attempt, result, terminal=not processing, parent=parent.result_json if parent else None)
    return result, processing


def save_preview(attempt, result, packets, revision_id):
    original = attempt.data
    _runtime(attempt, result, preview=True)
    out = pair_evidence.finish(result, attempt, packets, revision_id)
    out.update(status="processing", completed=result.get("completed", 0))
    attempt.row.status = "processing"
    attempt.row.summary_json = {**original, "preview": out}
    return out
