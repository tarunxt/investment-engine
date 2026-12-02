import pytest

from app.domains.scorecards import storage, technical_metrics
from test_auto_rebalance_audit_durability import anyio_backend, audit_db


def observation(**fields):
    return {"id": 1, "sequence": 42, "status": "completed", "counts": {}, "jobs": 0, "cost": None, **fields}


def test_metrics_keep_unmeasured_values_separate_from_verified_zero_cost():
    result = technical_metrics.measured([observation(), observation(id=2, jobs=1)])
    row = result["rows"][0]
    assert row["cache"] == "Unmetered"
    assert row["processing_seconds"] is None
    assert row["estimated_model_usd"] == 0
    assert result["rows"][1]["estimated_model_usd"] is None
    summary = result["summary"][0]
    assert summary["processing_seconds"] == {"n": 0, "p50": None, "p95": None}
    assert summary["outputs_without_cost_estimate"] == 1


def test_metrics_group_actual_cache_vintages_and_preserve_zero_scores():
    counts = {"expected": 74, "complete": 74, "provisional": 0, "stage4_scored": 0,
              "timing": {"evidence_seconds": 2, "score_seconds": 0},
              "market_archive": {"bars_requested": 100, "bar_hits": 100, "public_archive_http_requests": 0}}
    result = technical_metrics.measured([observation(counts=counts)])
    assert result["rows"][0]["stage4_scored"] == 0
    summary = result["summary"][0]
    assert summary["cache"] == "Warm"
    assert summary["processing_seconds"] == {"n": 1, "p50": 2, "p95": 2}
    assert summary["public_requests"] == 0
    assert summary["expected"] == summary["complete"] == 74


@pytest.mark.anyio
async def test_metrics_stay_within_owner_market_and_requested_limit(audit_db):
    async with audit_db.sessions() as db:
        db.add(storage.Workflow(id=7002, user_id=8, portfolio="india", sequence=42, label="Other owner"))
        db.add(storage.Workflow(id=7003, user_id=7, portfolio="indmoney_us", sequence=42, label="US"))
        await db.flush()
        ids = []
        for workflow in (7001, 7001, 7002, 7003):
            attempt = await storage.append(db, workflow, "attempt", str(len(ids)), {
                "card": "technical", "result": {"jobs": 0, "technical_counts": {"expected": 1, "complete": 1}},
            })
            attempt.row.status = "completed"
            ids.append(attempt.id)
        await db.commit()
        result = await technical_metrics.report(db, 7, "india", 1)
        assert result["samples"] == 1
        assert result["rows"][0]["output_id"] == ids[1]
        assert (await technical_metrics.report(db, 7, "indmoney_us", 60))["rows"][0]["output_id"] == ids[3]
