"""Read-only Pairwise qualification. Live Stage 4 remains pinned to its saved method."""
from asyncio import TaskGroup
from math import ceil, isfinite
from statistics import median

from fastapi import HTTPException

from app.infrastructure.database.session import AsyncSessionLocal

VERSION = "pairwise-rollout-v1"
CANDIDATE = "selective"
MIN_MATCHED_SESSIONS = 5
MIN_RANKING_SESSIONS = 20
MIN_TOP5_AGREEMENT = 90
MAX_COMPACT_FRACTION = 0.50


def nonnegative(value):
    return type(value) in (int, float) and isfinite(value) and value >= 0


def gate(identifier, label, status, detail):
    return {"id": identifier, "label": label, "status": status, "detail": detail}


def paired_sample(metrics, fields, *, billed=False):
    """Return at most one comparable observation per recorded market session."""
    by_session = {}
    for row in metrics.get("matched", []):
        day = row.get("evidence_session")
        if not day or day in by_session:
            continue
        eligible = row.get("eligible")
        if (row.get("actual_model_match") is not True or row.get("job_assignment_match") is not True
                or not nonnegative(eligible) or eligible == 0
                or row.get("judged_baseline") != eligible or row.get("judged_current") != eligible):
            continue
        if billed and not (row.get("baseline_billing_complete") and row.get("current_billing_complete")):
            continue
        baseline, current = (row.get(field) for field in fields)
        if nonnegative(baseline) and baseline > 0 and nonnegative(current):
            by_session[day] = (baseline, current)
    return list(by_session.values())


def compact_gate(values, identifier, label, *, tail=False):
    if len(values) < MIN_MATCHED_SESSIONS:
        return gate(identifier, label, "pending",
                    f"{len(values)}/{MIN_MATCHED_SESSIONS} comparable market sessions measured.")
    if tail:
        def p95(samples):
            return sorted(samples)[ceil(0.95 * len(samples)) - 1]

        before, after = map(p95, zip(*values))
        ratio = after / before
        measure = "95th-percentile time"
    else:
        ratio = median(new / old for old, new in values)
        measure = "median paired cost"
    return gate(identifier, label, "pass" if ratio <= MAX_COMPACT_FRACTION else "fail",
                f"Current {measure} is {ratio:.1%} of baseline across {len(values)} market sessions. "
                f"The target is at most {MAX_COMPACT_FRACTION:.0%}.")


def qualification(portfolio, ranking, telemetry):
    if ranking.get("portfolio") != portfolio or telemetry.get("portfolio") != portfolio:
        raise ValueError("Pairwise evidence must belong to the selected market")
    candidate = next((m for m in ranking.get("methods", []) if m.get("method") == CANDIDATE), {})
    sessions = candidate.get("session_count", 0)
    agreement = candidate.get("top5_agreement_pct")
    listings = candidate.get("listing_count", 0)
    coverage = candidate.get("listing_rows_matched")
    reference = candidate.get("reference_scored")
    lost = candidate.get("reference_scored_lost")
    scored = candidate.get("scored")
    outcome = candidate.get("forward_quality") or {}
    ranking_gates = [
        gate("sessions", "Independent replay sessions",
             "pass" if sessions >= MIN_RANKING_SESSIONS else "pending",
             f"{sessions}/{MIN_RANKING_SESSIONS} sessions available for the selective candidate."),
        gate("continuity", "Top-five Stage 4 agreement",
             ("pending" if sessions < MIN_RANKING_SESSIONS or not nonnegative(agreement)
              else "pass" if MIN_TOP5_AGREEMENT <= agreement <= 100 else "fail"),
             f"Observed {agreement:g}%. Threshold {MIN_TOP5_AGREEMENT}%." if nonnegative(agreement)
             else f"Stage 4 shortlist agreement is unavailable. Threshold {MIN_TOP5_AGREEMENT}%."),
        gate("coverage", "Intake and Stage 4 coverage",
             ("pending" if not listings or coverage is None or reference is None or lost is None
              else "pass" if coverage == listings and lost == 0 else "fail"),
             (f"{coverage}/{listings} listing rows reconciled. {scored}/{reference} candidate/reference scored. "
              f"{lost} previously scored rows lost a score." if listings and coverage is not None and reference is not None
              and lost is not None else "Comparable row coverage is unavailable.")),
        gate("forward", "Mature, net-of-cost forward results",
             {"passed": "pass", "failed": "fail"}.get(outcome.get("status"), "pending"),
             outcome.get("detail") or "Matched forward outcomes are required for the candidate and incumbent."),
    ]
    billed = paired_sample(telemetry, ("baseline_provider_billed_usd", "current_provider_billed_usd"), billed=True)
    latency = paired_sample(telemetry, ("baseline_first_scored_seconds", "current_first_scored_seconds"))
    gates = [*ranking_gates,
             compact_gate(billed, "cost", "Compact prompt billed-cost target"),
             compact_gate(latency, "latency", "Time to first persisted scored table", tail=True)]
    statuses = {row["status"] for row in gates}
    status = ("review_required" if "fail" in statuses else "insufficient_evidence"
              if "pending" in statuses else "qualification_passed")
    return {
        "portfolio": portfolio, "policy_version": VERSION, "active_method": "incumbent",
        "candidate": {"method": CANDIDATE, "status": "shadow"},
        "status": status, "gates": gates,
        "criteria": {"minimum_ranking_sessions": MIN_RANKING_SESSIONS,
                     "minimum_matched_sessions": MIN_MATCHED_SESSIONS,
                     "minimum_top5_agreement_pct": MIN_TOP5_AGREEMENT,
                     "maximum_compact_fraction": MAX_COMPACT_FRACTION},
    }


async def saved_rollout(db, owner, portfolio):
    from .pair_metrics import saved_metrics
    from .pair_trial import ranking_validation

    async def read_metrics():
        # AsyncSession cannot run overlapping queries. The independent read
        # uses its own connection and TaskGroup cancels it if ranking fails.
        async with AsyncSessionLocal() as metrics_db:
            return await saved_metrics(metrics_db, owner, portfolio)

    async with TaskGroup() as reads:
        ranking = reads.create_task(ranking_validation(db, owner, portfolio))
        metrics = reads.create_task(read_metrics())
    return qualification(portfolio, ranking.result(), metrics.result())


async def saved_candidate(db, owner, portfolio, final_id, method):
    """Preview only the exact owner-owned final and its original Stage 2 revision."""
    from .pair_trial import ranking_case

    replay = await ranking_case(db, owner, portfolio, final_id, include_rows=True)
    if replay is None:
        raise HTTPException(404, "Saved Pairwise replay unavailable")
    result = next((v for v in replay["variants"] if v["method"] == method), None)
    if not result:
        raise HTTPException(409, "This candidate cannot be replayed from the saved evidence")
    baseline = {row["listing"]: row for row in replay["saved_rows"]}
    return {
        "portfolio": portfolio, "method": method, "mode": "shadow", "final": final_id,
        "pairwise_output": replay["pairwise_output"],
        "as_of": replay["as_of"], "methodology": replay["methodology"],
        "rows": [
            {"listing": row["listing"], "saved_score": baseline.get(row["listing"], {}).get("final"),
             "candidate_score": row["final"], "saved_action": baseline.get(row["listing"], {}).get("action"),
             "candidate_action": row["action"], "saved_quantity": baseline.get(row["listing"], {}).get("suggested_units"),
             "candidate_quantity": row["suggested_units"]}
            for row in result["preview_rows"]
        ],
    }
