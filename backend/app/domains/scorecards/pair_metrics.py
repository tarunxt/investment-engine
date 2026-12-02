"""Report recorded Pairwise runtime and costs for one owner and market."""
from collections import defaultdict
from datetime import datetime
from math import ceil, fsum
from statistics import median
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, or_, select

from app.domains.api_usage.models import ApiUsageAttemptEvent as Event
from app.domains.jobs.models import Job
from app.domains.jobs.output_sources import SOURCE_CONTEXT_KIND
from app.domains.runs.models import Run, RunJob

from .pair_progress import TERMINAL, batch_id
from .pair_records import COMPACT_MARKER
from .storage import Stage, Workflow, of_kind
from .universe import digest, finite, utc

MAX_JOB_ROWS = 20_000
MAX_EVENT_ROWS = 60_000
MARKET_CLOCKS = {"india": ZoneInfo("Asia/Kolkata"), "indmoney_us": ZoneInfo("America/New_York")}
SOURCE_NOTES = (
    "Workflow and job records are limited to the selected account and market. "
    "Recovery copies never count as separate paid runs.",
    "Provider billing, tariff estimates, and job estimates are recorded separately. "
    "Provider invoices and retries hidden inside SDKs may be unavailable.",
    "Preview and first score are persisted milestones measured from the attempt record. "
    "They exclude setup before that record and browser rendering time. Historical gaps stay blank.",
    "Matched comparisons require the same frozen revision, packet, scheduled edges, and requested model, "
    "with a finished V2 run followed by a finished V3 run. A billed total also requires complete observed coverage.",
    "An evidence session is shown when all listings have a common verified closed candle at the frozen cutoff.",
    "Retry rescues count newly judged pairs with verified batch receipts in both the retry and its immediate parent.",
)


def _map(value):
    return value if isinstance(value, dict) else {}


def _money(values):
    known = [amount for value in values if (amount := finite(value)) is not None]
    return round(fsum(known), 10) if known else None


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return utc(stamp) if stamp.tzinfo is not None else None


def _elapsed(start, value):
    stamp = _timestamp(value)
    return finite((stamp - utc(start)).total_seconds()) if stamp and start else None


def _evidence_session(coverage, listing_count, cutoff, portfolio):
    if not cutoff or not isinstance(coverage, list) or len(coverage) != listing_count or not coverage:
        return None
    sessions, listings = set(), set()
    for item in coverage:
        row = _map(item)
        stamp = _timestamp(row.get("last_session"))
        listing = row.get("listing")
        if not (row.get("ready") is True and isinstance(listing, str) and listing and stamp and stamp <= cutoff):
            return None
        listings.add(listing)
        sessions.add(stamp.astimezone(MARKET_CLOCKS[portfolio]).date().isoformat())
    return _unique_value(sessions) if len(listings) == listing_count else None


def _p95(values):
    ordered = sorted(value for value in values if value is not None)
    return ordered[ceil(len(ordered) * 0.95) - 1] if ordered else None


def _median(values):
    known = [value for value in values if value is not None]
    return median(known) if known else None


async def _job_rows(db, owner, portfolio, run_ids):
    marker = func.substr(Job.prompt, 1, 180)
    protocol = case(
        (marker.contains(COMPACT_MARKER), "v3"),
        (marker.contains("[PAIR_RECORDS_V2]"), "v2"),
        else_="legacy",
    )
    context = Job.request_context_json
    envelope = context["scorecard_batch"]
    market = "india" if portfolio == "india" else "us"
    receipt = case(
        ((context["kind"].as_string() == SOURCE_CONTEXT_KIND) & (context["market"].as_string() == market)
         & (envelope["card"].as_string() == "pairwise"), envelope["pair_batch_id"].as_string()),
        (context["card"].as_string() == "pairwise", context["pair_batch_id"].as_string()),
    )
    query = select(
        RunJob.run_id, Job.id.label("job_id"), Job.provider, Job.model, Job.status, protocol.label("protocol"),
        Job.created_at, Job.updated_at, Job.estimated_cost, Job.tokens_in, Job.tokens_out, receipt.label("receipt"),
    ).join(Job, Job.id == RunJob.job_id).join(Run, Run.id == RunJob.run_id).where(
        RunJob.stage == 1, RunJob.run_id.in_(run_ids), Run.user_id == owner, Job.user_id == owner,
        or_(Run.auto_rebalance_portfolio == portfolio, Run.auto_rebalance_portfolio.is_(None)),
        or_(Job.auto_rebalance_portfolio == portfolio, Job.auto_rebalance_portfolio.is_(None)),
    ).distinct().order_by(RunJob.run_id.desc(), Job.id).limit(MAX_JOB_ROWS + 1)
    return (await db.execute(query)).all()


async def _call_rows(db, owner, job_ids):
    query = select(
        Event.attempt_id, Event.job_id, Event.event_kind, Event.status, Event.phase, Event.finished_at,
        Event.duplicate_of_attempt_id, Event.retry_of_attempt_id, Event.actual_provider, Event.actual_model,
        Event.latency_ms, Event.reported_usage,
        Event.tariff_estimated_cost_usd, Event.provider_billed_cost_usd,
        Event.tool_tariff_estimated_cost_usd, Event.tool_provider_billed_cost_usd,
    ).where(Event.user_id == owner, Event.job_id.in_(job_ids), Event.event_kind.in_(("started", "finished")))
    return (await db.execute(query.order_by(Event.job_id.desc(), Event.attempt_id, Event.event_kind)
                             .limit(MAX_EVENT_ROWS + 1))).all()


def _call_details(jobs, calls, *, terminal, truncated):
    finished = [call for call in calls if call.event_kind == "finished" and call.finished_at]
    billed = sum(finite(call.provider_billed_cost_usd) is not None and
                 (call.tool_tariff_estimated_cost_usd is None or
                  finite(call.tool_provider_billed_cost_usd) is not None) for call in finished)
    jobs_seen = {call.job_id for call in calls}
    coverage = bool(calls and terminal and not truncated and jobs_seen == {job.job_id for job in jobs})
    billing_complete = coverage and billed == len(calls)
    model_calls = [call for call in calls if call.phase != "search"]
    models = sorted({(call.actual_provider, call.actual_model) for call in model_calls if call.actual_model})
    model_complete = bool(coverage and {call.job_id for call in model_calls} == jobs_seen
                          and all(call.actual_model for call in model_calls))
    cache_observations = [count for call in finished
                          if (count := finite(_map(call.reported_usage).get("cache_read_input_tokens"))) is not None]
    cache_input_observations = [(cache, tokens) for call in finished
                                if (cache := finite(_map(call.reported_usage).get("cache_read_input_tokens"))) is not None
                                and (tokens := finite(_map(call.reported_usage).get("input_tokens"))) is not None
                                and cache <= tokens]
    comparable_tokens = sum(tokens for _, tokens in cache_input_observations)
    known_billed = _money(value for call in finished for value in
                         (call.provider_billed_cost_usd, call.tool_provider_billed_cost_usd))
    return {
        "provider_calls": len(calls) if calls else None,
        "provider_calls_finished": len(finished) if calls else None,
        "provider_calls_billed": billed if calls else None,
        "provider_calls_estimated": sum(finite(call.tariff_estimated_cost_usd) is not None for call in finished)
        if calls else None,
        "provider_calls_retried": sum(bool(call.retry_of_attempt_id) for call in calls) if calls else None,
        "provider_latency_p95_ms": _p95(finite(call.latency_ms) for call in finished),
        "provider_usage_reported_calls": sum(bool(call.reported_usage) for call in finished) if calls else None,
        "provider_call_coverage_complete": coverage,
        "provider_billing_complete": billing_complete,
        "provider_billed_usd": known_billed if billing_complete else None,
        "provider_billed_known_usd": known_billed,
        "provider_estimated_usd": _money(call.tariff_estimated_cost_usd for call in finished),
        "provider_tool_estimated_usd": _money(call.tool_tariff_estimated_cost_usd for call in finished),
        "actual_models": [{"provider": provider, "model": model} for provider, model in models],
        "actual_model_complete": model_complete,
        "cache_observed_calls": len(cache_observations) if calls else None,
        "cache_read_input_tokens": sum(cache_observations) if cache_observations else None,
        "cache_read_share": sum(cache for cache, _ in cache_input_observations) / comparable_tokens
        if comparable_tokens else None,
    }


def _edges(assignments):
    """Digest the frozen comparison set without emitting portfolio constituents."""
    if not isinstance(assignments, list):
        return None
    edges = set()
    for batch in assignments:
        if not isinstance(batch, list) or len(batch) != 2 or not isinstance(batch[1], list):
            return None
        for edge in batch[1]:
            if not isinstance(edge, list) or len(edge) != 2 or not all(isinstance(key, str) for key in edge):
                return None
            identity = tuple(sorted(edge))
            if identity[0] == identity[1] or identity in edges:
                return None
            edges.add(identity)
    return digest(sorted(edges)) if edges else None


def _unique_value(values):
    unique = set(values)
    return next(iter(unique)) if len(unique) == 1 else None


def _assignment_match(assignments, receipts):
    if not all(receipts) or not isinstance(assignments, list):
        return None
    expected = [batch_id(*batch) for batch in assignments if isinstance(batch, list) and len(batch) == 2]
    return len(expected) == len(assignments) and sorted(receipts) == sorted(expected)


def _job_details(jobs, *, terminal, assignments, targets, truncated):
    known = _money(job.estimated_cost for job in jobs)
    priced = sum(finite(job.estimated_cost) is not None for job in jobs)
    expected_jobs = len(assignments) * len(targets) if isinstance(assignments, list) and isinstance(targets, list) else 0
    complete = bool(jobs and terminal and len(jobs) == expected_jobs and not truncated
                    and all(job.status in TERMINAL for job in jobs))
    job_models = {(job.provider, job.model) for job in jobs}
    assignments_match = _assignment_match(assignments, [job.receipt for job in jobs]) if complete and len(targets) == 1 else None
    job_start = min(utc(job.created_at) for job in jobs) if complete and all(job.created_at for job in jobs) else None
    job_end = max(utc(job.updated_at) for job in jobs) if complete and all(job.updated_at for job in jobs) else None
    usage = [(job.tokens_in, job.tokens_out) for job in jobs
             if type(job.tokens_in) is int and type(job.tokens_out) is int and job.tokens_in >= 0 and job.tokens_out >= 0]
    return {
        "linked_jobs": len(jobs), "expected_jobs": expected_jobs,
        "job_estimated_usd": known if complete and priced == len(jobs) else None,
        "job_estimated_known_usd": known, "jobs_estimated": priced,
        "jobs_complete": complete,
        "jobs_terminal": sum(job.status in TERMINAL for job in jobs),
        "jobs_with_token_counts": len(usage),
        "job_tokens_in_known": sum(tokens_in for tokens_in, _ in usage) if usage else None,
        "job_tokens_out_known": sum(tokens_out for _, tokens_out in usage) if usage else None,
        "job_assignment_match": assignments_match,
        "job_model_match": bool(targets and len(job_models) == 1 and all(
            (_map(target).get("provider"), _map(target).get("model")) in job_models for target in targets)),
        "job_last_update_at": job_end.isoformat() if job_end else None,
        "job_elapsed_seconds": finite((job_end - job_start).total_seconds()) if job_end and job_start else None,
    }


def _attempt(row, portfolio, jobs, calls_by_job, *, cutoff, shared_jobs, truncated):
    counts = _map(row.result_counts if row.result_counts is not None else row.preview_counts)
    runtime = _map(row.result_runtime if row.result_runtime is not None else row.preview_runtime)
    targets = row.targets if isinstance(row.targets, list) else []
    target = _map(targets[0]) if len(targets) == 1 else {}
    terminal = row.status != "processing" and row.result_counts is not None
    protocol = _unique_value(job.protocol for job in jobs) or ("mixed" if jobs else "evidence_only")
    schedule = row.schedule or counts.get("mode")
    jobs_details = _job_details(jobs, terminal=terminal, assignments=row.assignments,
                                targets=targets, truncated=truncated or shared_jobs)
    call_details = _call_details(jobs, [call for job in jobs for call in calls_by_job[job.job_id]],
                                 terminal=jobs_details["jobs_complete"], truncated=truncated or shared_jobs)
    since = row.created_at or row.started_at
    judged, carried = counts.get("judged"), counts.get("carried")
    new_judgments = (max(0, judged - carried) if type(judged) is int and type(carried) is int else None)
    estimate = jobs_details["job_estimated_usd"]
    terminal_marker = _timestamp(runtime.get("terminal_at"))
    terminal_seconds = _elapsed(since, runtime.get("terminal_at"))
    return {
        "attempt_id": row.id, "sequence": row.sequence, "revision_id": row.revision_id,
        "run_id": row.run_id, "parent_attempt_id": row.parent,
        "started_at": utc(since).isoformat() if since else None,
        "market_date": utc(since).astimezone(MARKET_CLOCKS[portfolio]).date().isoformat() if since else None,
        "evidence_cutoff_at": cutoff.isoformat() if cutoff else None,
        "evidence_session": _evidence_session(row.evidence_readiness, counts.get("listings"), cutoff, portfolio),
        "protocol": protocol, "schedule": schedule,
        "provider": target.get("provider") or _unique_value(job.provider for job in jobs),
        "model": target.get("model") or _unique_value(job.model for job in jobs),
        "status": row.status, "listings": counts.get("listings"), "planned": counts.get("expected"),
        "eligible": counts.get("eligible"), "judged": judged, "carried": carried, "new_judgments": new_judgments,
        "abstained": runtime.get("abstained"), "retry_rescued": runtime.get("retry_rescued"),
        "job_estimated_inr": finite(row.result_cost_inr) if jobs_details["job_estimated_usd"] is not None else None,
        "first_preview_seconds": _elapsed(since, runtime.get("preview_at")),
        "first_scored_seconds": _elapsed(since, runtime.get("scored_at")),
        "terminal_seconds": terminal_seconds,
        "terminal_at": terminal_marker.isoformat() if terminal_seconds is not None else None,
        "estimated_usd_per_judgment": round(estimate / new_judgments, 10)
        if estimate is not None and new_judgments else None,
        "cost_attributed_to_other_attempt": shared_jobs,
        **jobs_details, **call_details,
    }


def _cohorts(attempts):
    groups = defaultdict(list)
    for attempt in attempts:
        if attempt["linked_jobs"] and not attempt["cost_attributed_to_other_attempt"]:
            groups[(attempt["protocol"], attempt["schedule"], attempt["provider"], attempt["model"])].append(attempt)
    return [{
        "protocol": protocol, "schedule": schedule, "provider": provider, "model": model,
        "attempts": len(rows), "workflow_days": len({row["market_date"] for row in rows if row["market_date"]}),
        "sampled": sum(row["jobs_complete"] for row in rows),
        "samples": {field: sum(row[field] is not None for row in rows) for field in (
            "job_estimated_usd", "job_estimated_inr", "first_preview_seconds", "first_scored_seconds",
            "terminal_seconds", "job_elapsed_seconds", "provider_billed_usd",
        )},
        "median_job_estimated_usd": _median(row["job_estimated_usd"] for row in rows),
        "median_job_estimated_inr": _median(row["job_estimated_inr"] for row in rows),
        "median_first_preview_seconds": _median(row["first_preview_seconds"] for row in rows),
        "p95_first_preview_seconds": _p95(row["first_preview_seconds"] for row in rows),
        "median_first_scored_seconds": _median(row["first_scored_seconds"] for row in rows),
        "p95_first_scored_seconds": _p95(row["first_scored_seconds"] for row in rows),
        "p95_terminal_seconds": _p95(row["terminal_seconds"] for row in rows),
        "p95_job_elapsed_seconds": _p95(row["job_elapsed_seconds"] for row in rows),
        "billing_complete_attempts": sum(row["provider_billing_complete"] for row in rows),
    } for (protocol, schedule, provider, model), rows in groups.items()]


def _matched(attempts, frozen):
    baselines, paired = defaultdict(list), {}
    for attempt in reversed(attempts):
        protocol = attempt["protocol"]
        if protocol not in {"v2", "v3"} or not attempt["jobs_complete"] or not attempt["job_model_match"]:
            continue
        revision, packet, edges = frozen[attempt["attempt_id"]]
        if not all((revision, packet, edges, attempt["schedule"], attempt["provider"], attempt["model"],
                    attempt["started_at"])) or attempt["carried"] != 0 or attempt["parent_attempt_id"]:
            continue
        key = (revision, packet, edges, attempt["schedule"], attempt["provider"], attempt["model"],
               attempt["listings"], attempt["planned"], attempt["eligible"])
        if protocol == "v2":
            baselines[key].append(attempt)
        elif key not in paired:
            for baseline in reversed(baselines[key]):
                baseline_end = baseline["terminal_at"] or baseline["job_last_update_at"]
                if baseline_end and baseline_end <= attempt["started_at"] and baseline["run_id"] != attempt["run_id"]:
                    paired[key] = (baseline, attempt)
                    break
    results = []
    for key, (baseline, current) in paired.items():
        both_assignments = [baseline["job_assignment_match"], current["job_assignment_match"]]
        results.append({
            "revision_id": key[0], "cohort": digest(key), "schedule": key[3], "provider": key[4], "model": key[5],
            "market_date": current["market_date"], "planned": key[7], "eligible": key[8],
            "evidence_session": current["evidence_session"] if current["evidence_session"] == baseline["evidence_session"] else None,
            "evidence_cutoff_at": current["evidence_cutoff_at"],
            "actual_model_match": len(baseline["actual_models"]) == 1 and baseline["actual_models"] == current["actual_models"]
            if baseline["actual_model_complete"] and current["actual_model_complete"] else None,
            "job_assignment_match": all(both_assignments) if None not in both_assignments else None,
            **{f"{label}_{name}": row[name] for label, row in [("baseline", baseline), ("current", current)]
               for name in ("attempt_id", "started_at", "market_date", "protocol", "job_estimated_usd",
                            "terminal_seconds", "job_elapsed_seconds", "first_preview_seconds", "first_scored_seconds",
                            "provider_billed_usd", "provider_billing_complete")},
            "judged_baseline": baseline["judged"], "judged_current": current["judged"],
            "baseline_billing_complete": baseline["provider_billing_complete"],
            "current_billing_complete": current["provider_billing_complete"],
        })
    return results


async def saved_metrics(db, owner, portfolio, *, limit=60):
    """Read the bounded saved history without dispatching or reconciling AI jobs."""
    limit = max(1, min(100, limit))
    detail, result, preview = Stage.summary_json, Stage.summary_json["result"], Stage.summary_json["preview"]
    settings = detail["settings"]
    query = select(
        Stage.id, Stage.run_id, Stage.created_at, Stage.started_at, Stage.status, Workflow.sequence,
        detail["revision_id"].label("revision_id"), detail["recovered_from"].label("recovered_from"),
        settings["assignments"].label("assignments"), settings["targets"].label("targets"),
        settings["parent"].label("parent"), settings["pair_mode"].as_string().label("schedule"),
        settings["packet_id"].label("packet_id"), result["pair_counts"].label("result_counts"),
        preview["pair_counts"].label("preview_counts"), result["runtime_evidence"].label("result_runtime"),
        preview["runtime_evidence"].label("preview_runtime"), result["attempt_cost_inr"].label("result_cost_inr"),
        result["evidence_readiness"].label("evidence_readiness"),
    ).join(Workflow, Stage.workflow_id == Workflow.id).where(
        Workflow.user_id == owner, Workflow.portfolio == portfolio, of_kind("attempt"),
        detail["card"].as_string() == "pairwise",
    ).order_by(Stage.id.desc()).limit(limit + 1)
    rows = (await db.execute(query)).all()
    history_limited = len(rows) > limit
    rows = rows[:limit]
    revision_ids = {row.revision_id for row in rows if isinstance(row.revision_id, int)}
    cutoffs = {}
    if revision_ids:
        revision_query = select(Stage.id, detail["manifest"]["as_of"].as_string()).join(Workflow).where(
            Stage.id.in_(revision_ids), of_kind("revision"), Workflow.user_id == owner, Workflow.portfolio == portfolio,
        )
        cutoffs = {revision_id: _timestamp(cutoff) for revision_id, cutoff in (await db.execute(revision_query)).all()}
    run_ids = {row.run_id for row in rows if row.run_id is not None and row.recovered_from is None}
    jobs = await _job_rows(db, owner, portfolio, run_ids) if run_ids else []
    jobs_truncated = len(jobs) > MAX_JOB_ROWS
    jobs = jobs[:MAX_JOB_ROWS]
    job_ids = {job.job_id for job in jobs}
    events = await _call_rows(db, owner, job_ids) if job_ids else []
    truncated = jobs_truncated or len(events) > MAX_EVENT_ROWS

    calls_by_id = {}
    for event in events[:MAX_EVENT_ROWS]:
        if event.attempt_id not in calls_by_id or event.event_kind == "finished":
            calls_by_id[event.attempt_id] = event
    calls_by_job = defaultdict(list)
    for call in calls_by_id.values():
        if not call.duplicate_of_attempt_id:
            calls_by_job[call.job_id].append(call)

    by_run, job_runs = defaultdict(list), defaultdict(set)
    for job in jobs:
        by_run[job.run_id].append(job)
        job_runs[job.job_id].add(job.run_id)
    shared_runs = {run for runs in job_runs.values() if len(runs) > 1 for run in runs}
    seen_runs, attempts, frozen = set(), [], {}
    for row in reversed(rows):
        shared = bool(row.run_id is not None and (row.recovered_from is not None or row.run_id in seen_runs
                                                  or row.run_id in shared_runs))
        attempts.append(_attempt(row, portfolio, by_run[row.run_id] if not shared else [], calls_by_job,
                                 cutoff=cutoffs.get(row.revision_id), shared_jobs=shared, truncated=truncated))
        frozen[row.id] = row.revision_id, row.packet_id, _edges(row.assignments)
        if row.run_id is not None and not shared:
            seen_runs.add(row.run_id)
    attempts.reverse()
    return {"portfolio": portfolio, "attempts": attempts, "cohorts": _cohorts(attempts),
            "matched": _matched(attempts, frozen), "limit": limit, "history_limited": history_limited,
            "observation_truncated": truncated, "source_notes": list(SOURCE_NOTES)}
