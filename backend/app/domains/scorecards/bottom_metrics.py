"""Measure native Bottom Fishing without provider payloads or a second data fetch."""
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from math import ceil, floor, isfinite
from statistics import fmean
from time import perf_counter

from sqlalchemy import JSON, case, cast, func, select, type_coerce

from app.domains.auth.models import ActivityLog
from . import storage


_ACTIVE = ContextVar("bottom_metrics", default=None)
TERMINAL = ("completed", "partial", "unassessed", "failed", "cancelled")
COHORTS = ("original", "unmetered", "current", "warm", "cold", "mixed", "unknown_cache")
PROVIDERS = {
    "alpaca.markets": "Alpaca", "bseindia.com": "BSE", "nasdaq.com": "Nasdaq",
    "nseindia.com": "NSE", "screener.in": "Screener.in",
    "sec.gov": "SEC", "upstox.com": "Upstox", "yahoo.com": "Yahoo Finance",
}


def elapsed_ms(start):
    return round(max(0.0, perf_counter() - start) * 1000, 2)


@dataclass
class Measurement:
    started: float = field(default_factory=lambda: perf_counter())
    requests: Counter = field(default_factory=Counter)
    rate_limited: Counter = field(default_factory=Counter)
    cache_hits: Counter = field(default_factory=Counter)
    cache_misses: Counter = field(default_factory=Counter)

    def finish(self, *, first_table_ready_ms=None):
        return {"version": 1, "worker_ms": elapsed_ms(self.started),
                "provider_requests": dict(self.requests), "rate_limited": dict(self.rate_limited),
                "cache_hits": dict(self.cache_hits), "cache_misses": dict(self.cache_misses),
                **({"first_table_ready_ms": first_table_ready_ms} if first_table_ready_ms is not None else {})}


@contextmanager
def capture():
    measure = Measurement()
    token = _ACTIVE.set(measure)
    try:
        yield measure
    finally:
        _ACTIVE.reset(token)


def provider(host):
    return next((label for domain, label in PROVIDERS.items()
                 if host == domain or host.endswith("." + domain)), "Other market data")


async def _request(request):
    if measure := _ACTIVE.get():
        measure.requests[provider(request.url.host)] += 1


async def _response(response):
    if response.status_code == 429 and (measure := _ACTIVE.get()):
        measure.rate_limited[provider(response.request.url.host)] += 1


def http_hooks():
    """Count actual client sends, including fallbacks, 429s, and timed-out requests."""
    return {"request": [_request], "response": [_response]} if _ACTIVE.get() is not None else {}


def cache_event(family, hit):
    if measure := _ACTIVE.get():
        (measure.cache_hits if hit else measure.cache_misses)[family] += 1


def number(value):
    if type(value) is int:
        return value if 0 <= value <= 2**53 else None
    return value if type(value) is float and isfinite(value) and value >= 0 else None


def timestamp(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if isinstance(value, datetime):
        return value if value.utcoffset() is not None else value.replace(tzinfo=timezone.utc)
    return None


def lifecycle_ms(created_at, finished_at):
    created, finished = timestamp(created_at), timestamp(finished_at)
    if created is not None and finished is not None and finished >= created:
        return (finished - created).total_seconds() * 1000
    return None


def quantiles(values):
    values = sorted(value for value in values if value is not None)

    def percentile(fraction):
        if not values:
            return None
        rank = (len(values) - 1) * fraction
        low, high = floor(rank), ceil(rank)
        return round(values[low] + (values[high] - values[low]) * (rank - low), 2)

    return {"n": len(values), "p50": percentile(.5), "p95": percentile(.95)}


def counters(value):
    return {key: count for key, count in value.items() if type(count) is int and count >= 0} if isinstance(value, dict) else {}


def sample(record, scope):
    metric = record["telemetry"]
    measured = isinstance(metric, dict) and metric.get("version") == 1
    data = metric if measured else {}
    hits, misses = sum(counters(data.get("cache_hits")).values()), sum(counters(data.get("cache_misses")).values())
    cache_state = ("mixed" if misses else "warm") if hits else "cold" if misses else "unknown_cache"
    assessment = record["assessment"] if isinstance(record["assessment"], dict) else {}
    inputs = number(record["input_count"])
    if inputs is None:
        inputs = number(assessment.get("candidate_count")) if scope == "paper" else number(assessment.get("expected"))
    assessed = number(assessment.get("assessed", assessment.get("evaluated_count")))
    missing = number(assessment.get("missing"))
    if scope == "paper" and inputs is not None and assessed is not None and assessed <= inputs:
        missing = inputs - assessed
    model_requests = number(record["jobs"])
    if model_requests is None and scope == "paper":
        model_requests = 0
    duration = lifecycle_ms(record["created_at"], record["finished_at"])
    worker = number(data.get("worker_ms"))
    return {"cohort": "current" if measured else "original" if scope == "og" and record["work_version"] is None else "unmetered",
            "cache_state": cache_state, "lifecycle_ms": duration, "worker_ms": worker,
            "queue_ms": lifecycle_ms(record["created_at"], record["worker_started_at"]),
            "first_table_ready_ms": number(data.get("first_table_ready_ms")),
            "provider_requests": counters(data.get("provider_requests")) if measured else None,
            "rate_limited": counters(data.get("rate_limited")) if measured else None, "cache_hits": hits, "cache_misses": misses,
            "status": record["status"], "inputs": inputs,
            "returned": number(record["returned"]) if scope == "og" else number(assessment.get("returned", assessment.get("candidate_count"))),
            "assessed": assessed, "missing": missing,
            "model_requests": model_requests, "recovery": record["recovered_from"] is not None}


def sum_known(values):
    values = [value for value in values if value is not None]
    return sum(values) if values else None


def summarize(samples):
    measured = [row for row in samples if row["provider_requests"] is not None]
    counts, limited = Counter(), Counter()
    for row in measured:
        counts.update(row["provider_requests"])
        limited.update(row["rate_limited"])
    per_input = [sum(row["provider_requests"].values()) / row["inputs"] for row in measured if row["inputs"]]
    model_requests = sum_known(row["model_requests"] for row in samples)
    return {"attempts": len(samples), "status_counts": dict(Counter(row["status"] for row in samples)),
            **{field: quantiles(row[field] for row in samples)
               for field in ("lifecycle_ms", "worker_ms", "queue_ms", "first_table_ready_ms")},
            "provider_requests": {"n": len(measured), "total": sum(counts.values()) if measured else None,
                                  "by_provider": dict(counts), "rate_limited": sum(limited.values()) if measured else None,
                                  "rate_limited_by_provider": dict(limited),
                                  "per_input": round(fmean(per_input), 3) if per_input else None},
            "cache": {"hits": sum(row["cache_hits"] for row in measured), "misses": sum(row["cache_misses"] for row in measured)},
            "coverage": {**{key: sum_known(row[key] for row in samples) for key in ("inputs", "returned", "assessed", "missing")},
                         "row_parity_failures": sum(row["inputs"] is not None and row["returned"] is not None
                                                    and row["inputs"] != row["returned"] for row in samples)},
            "model_requests": model_requests, "model_cost_usd": 0 if samples and all(row["model_requests"] == 0 for row in samples) else None,
            "market_data_cost_usd": None}


def comparison(samples):
    def reduction(baseline, current, key):
        before = baseline[key]
        return round(100 * (before - current[key]) / before, 1) if before and current[key] is not None else None

    comparisons, warm_vs_cold = {}, {}
    launches = [row for row in samples if not row["recovery"] and row["status"] == "completed"]
    for label, low, high in (("1-25", 1, 25), ("26-100", 26, 100), ("101+", 101, float("inf"))):
        def matching_size(row):
            count = row["inputs"]
            if count is None and row["cohort"] == "original":
                count = row["returned"]
            return count is not None and low <= count <= high

        sized = [row for row in launches if matching_size(row)]
        earlier = summarize([row for row in sized if row["cohort"] == "original"])
        current = summarize([row for row in sized if row["cohort"] == "current" and row["cache_state"] == "warm"])
        cold = summarize([row for row in sized if row["cohort"] == "current" and row["cache_state"] == "cold"])
        if earlier["attempts"] and current["attempts"]:
            comparisons[label] = {"original_n": earlier["attempts"], "warm_n": current["attempts"],
                                  "latency_p95_reduction_pct": reduction(earlier["lifecycle_ms"], current["lifecycle_ms"], "p95"),
                                  "provider_requests_per_input_reduction_pct": reduction(earlier["provider_requests"], current["provider_requests"], "per_input")}
        if cold["attempts"] and current["attempts"]:
            warm_vs_cold[label] = {"cold_n": cold["attempts"], "warm_n": current["attempts"],
                                   "latency_p95_reduction_pct": reduction(cold["lifecycle_ms"], current["lifecycle_ms"], "p95"),
                                   "provider_requests_per_input_reduction_pct": reduction(cold["provider_requests"], current["provider_requests"], "per_input")}
    only = next(iter(comparisons.values())) if len(comparisons) == 1 else {}
    return {"latency_p95_reduction_pct": only.get("latency_p95_reduction_pct"),
            "provider_requests_per_input_reduction_pct": only.get("provider_requests_per_input_reduction_pct"),
            "provider_baseline_status": "unavailable_no_historical_request_records",
            "input_basis": "frozen_input_count_or_original_completed_row_count",
            "matched_input_ranges": comparisons, "warm_vs_measured_cold": warm_vs_cold}


def og_records(db, owner, market, since):
    stage, workflow = storage.Stage, storage.Workflow
    data, result = stage.summary_json, stage.summary_json["result"]
    kind = func.json_type if db.bind.dialect.name == "sqlite" else func.json_typeof
    count = case((kind(result["rows"]) == "array", func.json_array_length(result["rows"])))
    return (select(stage.created_at, stage.updated_at.label("finished_at"), stage.status,
                   data["work_version"].as_integer().label("work_version"),
                   data["recovered_from"].as_integer().label("recovered_from"),
                   data["worker_started_at"].as_string().label("worker_started_at"),
                   data["input_count"].as_integer().label("input_count"), count.label("returned"),
                   result["assessment"].label("assessment"), result["telemetry"].label("telemetry"),
                   result["jobs"].as_integer().label("jobs"))
            .join(workflow).where(workflow.user_id == owner, workflow.portfolio == market,
                                  storage.of_kind("attempt"), data["card"].as_string() == "bottom",
                                  stage.status.in_(TERMINAL), result["status"].as_string().is_not(None),
                                  stage.created_at >= since).order_by(stage.created_at.desc(), stage.id.desc()))


def paper_records(db, owner, market, since):
    value = (type_coerce(ActivityLog.details, JSON) if db.bind.dialect.name == "sqlite"
             else cast(ActivityLog.details, JSON))
    if market == "india":
        from app.domains.bottom_fishing import store
        actions, scope = (store.STAGE_OUTPUT + "score", store.REVIEW), "india"
        body, assessment = value["state"], value["state"]["scorecard_inputs"]
    else:
        from .us_bfs import FINISHED, KIND
        actions, scope = (FINISHED,), KIND
        body, assessment = value, value["assessment"]
    return (select(ActivityLog.created_at, value["requested_at"].as_string().label("requested_at"),
                   value["finished_at"].as_string().label("finished_at"), body["status"].as_string().label("status"),
                   body["telemetry"].label("telemetry"), assessment.label("assessment"),
                   body["input_count"].as_integer().label("input_count"),
                   value["worker_started_at"].as_string().label("worker_started_at"))
            .where(ActivityLog.user_id == owner, ActivityLog.action.in_(actions), ActivityLog.resource_type == scope,
                   ActivityLog.created_at >= since).order_by(ActivityLog.created_at.desc(), ActivityLog.id.desc()))


async def report(db, owner, portfolio, *, scope="og", days=90, limit=250):
    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
    query = og_records(db, owner, portfolio, since) if scope == "og" else paper_records(db, owner, portfolio, since)
    records = (await db.execute(query.limit(limit + 1))).mappings().all()
    if scope == "paper":
        records = [{"work_version": None, "recovered_from": None, "returned": None, "jobs": None, **record,
                    "created_at": record["requested_at"]} for record in records]
    samples = [sample(row, scope) for row in records[:limit]]
    cohorts = {cohort: summarize([row for row in samples if row["cohort"] == cohort or (
        row["cohort"] == "current" and row["cache_state"] == cohort)]) for cohort in COHORTS}
    current = cohorts["current"]
    alerts = []
    if current["coverage"]["row_parity_failures"]:
        alerts.append("input_row_count_mismatch")
    if current["model_requests"]:
        alerts.append("unexpected_language_model_request")
    return {"market": portfolio, "scope": scope, "window_days": days, "sample_limit": limit, "truncated": len(records) > limit,
            "cohorts": cohorts, "comparison": comparison(samples), "alerts": alerts,
            "targets": {"first_table_ready_p95_ms": 2000, "warm_lifecycle_p95_ms": 10000,
                        "provider_requests_reduction_pct": 50, "maximum_inputs": 100}}
