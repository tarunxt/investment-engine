import pytest
from fastapi import HTTPException

from app.domains.scorecards import pair_rollout, pair_trial


def paired(session, **changes):
    return {
        "evidence_session": f"2026-11-{session:02d}", "market_date": f"2026-12-{session:02d}",
        "actual_model_match": True, "job_assignment_match": True,
        "eligible": 32, "judged_baseline": 32, "judged_current": 32,
        "baseline_provider_billed_usd": 0.2, "current_provider_billed_usd": 0.09,
        "baseline_billing_complete": True, "current_billing_complete": True,
        "baseline_first_scored_seconds": 16, "current_first_scored_seconds": 8,
        **changes,
    }


def ranking(portfolio, **changes):
    return {"portfolio": portfolio, "methods": [{
        "method": "selective", "session_count": 20, "top5_agreement_pct": 91,
        "scored": 60, "reference_scored": 60, "reference_scored_lost": 0,
        "listing_count": 75, "listing_rows_matched": 75,
        "forward_quality": {"status": "passed"}, **changes,
    }]}


def result(portfolio, pairs, **changes):
    return pair_rollout.qualification(portfolio, ranking(portfolio, **changes),
                                      {"portfolio": portfolio, "matched": pairs})


@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
def test_qualification_is_read_only_and_requires_separate_market_evidence(portfolio):
    out = result(portfolio, [paired(day) for day in range(1, 6)])
    assert out["status"] == "qualification_passed"
    assert out["active_method"] == "incumbent"
    assert out["candidate"] == {"method": "selective", "status": "shadow"}
    assert all(row["status"] == "pass" for row in out["gates"])
    with pytest.raises(ValueError, match="selected market"):
        pair_rollout.qualification(portfolio, ranking("other"), {"portfolio": portfolio})


def test_cannot_qualify_from_an_estimate_repeat_missing_model_or_lost_coverage():
    out = result("india", [paired(1), paired(1, market_date="2026-12-17"), paired(2),
                           paired(3, baseline_billing_complete=False), paired(4, actual_model_match=None),
                           paired(5, judged_current=31), paired(6), paired(7, evidence_session=None),
                           paired(8, job_assignment_match=None)],
                 top5_agreement_pct=80, reference_scored_lost=1)
    gates = {row["id"]: row for row in out["gates"]}
    assert gates["cost"]["detail"].startswith("3/5")
    assert gates["latency"]["detail"].startswith("4/5")
    assert gates["continuity"]["status"] == gates["coverage"]["status"] == "fail"
    assert out["status"] == "review_required"


def test_latency_uses_tail_even_when_median_improved():
    pairs = [paired(day) for day in range(1, 5)] + [paired(5, current_first_scored_seconds=9)]
    out = result("indmoney_us", pairs)
    assert {row["id"]: row["status"] for row in out["gates"]}["latency"] == "fail"


@pytest.mark.asyncio
async def test_preview_uses_exact_saved_rows_with_scoped_read_only_case(monkeypatch):
    saved = {"listing": "NASDAQ:AAA", "final": 51.1, "action": "Hold", "suggested_units": 0}
    candidate = {**saved, "final": 49.8, "action": "Trim", "suggested_units": 2}

    async def replay(db, owner, portfolio, final_id, *, include_rows):
        assert (db, owner, portfolio, final_id, include_rows) == ("db", 7, "indmoney_us", 12, True)
        return {"pairwise_output": 15, "as_of": "2026-11-02", "methodology": "v2",
                "saved_rows": [saved], "variants": [{"method": "selective", "preview_rows": [candidate]}]}

    monkeypatch.setattr(pair_trial, "ranking_case", replay)
    out = await pair_rollout.saved_candidate("db", 7, "indmoney_us", 12, "selective")
    assert out["mode"] == "shadow" and out["pairwise_output"] == 15
    assert out["rows"] == [{"listing": "NASDAQ:AAA", "saved_score": 51.1, "candidate_score": 49.8,
                            "saved_action": "Hold", "candidate_action": "Trim", "saved_quantity": 0,
                            "candidate_quantity": 2}]
    with pytest.raises(HTTPException) as rejected:
        await pair_rollout.saved_candidate("db", 7, "indmoney_us", 12, "deterministic")
    assert rejected.value.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
async def test_qualification_reads_reports_concurrently_in_separate_scoped_sessions(monkeypatch, portfolio):
    from asyncio import Event, wait_for
    from contextlib import asynccontextmanager

    from app.domains.scorecards import pair_metrics

    ranking_db, metrics_db = object(), object()
    ranking_started, metrics_started = Event(), Event()

    @asynccontextmanager
    async def session():
        yield metrics_db

    async def read_ranking(db, owner, market):
        assert (db, owner, market) == (ranking_db, 7, portfolio)
        ranking_started.set()
        await metrics_started.wait()
        return ranking(portfolio)

    async def read_metrics(db, owner, market):
        assert (db, owner, market) == (metrics_db, 7, portfolio)
        metrics_started.set()
        await ranking_started.wait()
        return {"portfolio": portfolio, "matched": [paired(day) for day in range(1, 6)]}

    monkeypatch.setattr(pair_rollout, "AsyncSessionLocal", session)
    monkeypatch.setattr(pair_trial, "ranking_validation", read_ranking)
    monkeypatch.setattr(pair_metrics, "saved_metrics", read_metrics)
    output = await wait_for(pair_rollout.saved_rollout(ranking_db, 7, portfolio), timeout=1)
    assert output["status"] == "qualification_passed"
    assert output["active_method"] == "incumbent"
