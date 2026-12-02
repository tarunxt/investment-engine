import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing import store
from app.domains.scorecards import bottom_metrics, storage, us_bfs
from test_auto_rebalance_audit_durability import audit_db, anyio_backend


@pytest.mark.anyio
async def test_transport_hooks_count_rate_limits_failures_and_concurrent_runs_without_leaks():
    async def reply(request):
        if request.url.host == "api.upstox.com":
            raise httpx.ReadTimeout("provider did not reply", request=request)
        return httpx.Response(429 if request.url.host == "www.screener.in" else 200)

    async def run(urls):
        with bottom_metrics.capture() as meter:
            async with httpx.AsyncClient(transport=httpx.MockTransport(reply), event_hooks=bottom_metrics.http_hooks()) as client:
                await asyncio.gather(*(client.get(url) for url in urls), return_exceptions=True)
            return meter.finish()

    india, us = await asyncio.gather(
        run(["https://api.upstox.com/secret?token=example", "https://www.screener.in/company/A"]),
        run(["https://data.sec.gov/api/facts", "https://query1.finance.yahoo.com/history"]),
    )
    assert india["provider_requests"] == {"Upstox": 1, "Screener.in": 1}
    assert india["rate_limited"] == {"Screener.in": 1}
    assert us["provider_requests"] == {"SEC": 1, "Yahoo Finance": 1}
    assert us["rate_limited"] == {}
    assert "example" not in json.dumps(india) and bottom_metrics.http_hooks() == {}


@pytest.mark.anyio
async def test_og_report_authorizes_market_and_owner_and_keeps_legacy_provider_baseline_unknown(audit_db):
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    async def save(db, workflow, key, duration, *, current=False, miss=False, owner_count=2):
        result = {"status": "completed", "rows": [{}] * owner_count, "jobs": 0, "assessment": {"assessed": owner_count, "missing": 0}}
        data = {"card": "bottom", "result": result}
        if current:
            with bottom_metrics.capture() as meter:
                bottom_metrics.cache_event("bars", not miss)
                meter.requests["NSE"] = 2
                result["telemetry"] = meter.finish(first_table_ready_ms=12)
            data.update(work_version=1, input_count=owner_count, worker_started_at=(now - timedelta(seconds=1)).isoformat())
        attempt = await storage.append(db, workflow, "attempt", key, data)
        attempt.row.status = "completed"
        attempt.row.created_at, attempt.row.updated_at = now - timedelta(seconds=duration), now

    async with audit_db.sessions() as db:
        db.add_all([storage.Workflow(id=9001, user_id=8, portfolio="india", sequence=51, label="India other owner"),
                    storage.Workflow(id=9002, user_id=7, portfolio="indmoney_us", sequence=52, label="US same owner")])
        await db.flush()
        await save(db, 7001, "legacy", 10)
        await save(db, 7001, "warm", 2, current=True)
        await save(db, 7001, "cold", 4, current=True, miss=True)
        await save(db, 9001, "other-owner", 50, current=True)
        await save(db, 9002, "other-market", 70, current=True)
        await db.commit()
        report = await bottom_metrics.report(db, 7, "india")
        page = await bottom_metrics.report(db, 7, "india", limit=2)
    assert page["truncated"] is True and page["sample_limit"] == 2
    cohorts = report["cohorts"]
    assert cohorts["original"]["lifecycle_ms"] == {"n": 1, "p50": 10000, "p95": 10000}
    assert cohorts["original"]["provider_requests"]["total"] is None
    assert cohorts["current"]["lifecycle_ms"] == {"n": 2, "p50": 3000, "p95": 3900}
    assert cohorts["current"]["first_table_ready_ms"]["p50"] == 12
    assert cohorts["warm"]["attempts"] == cohorts["cold"]["attempts"] == 1
    assert cohorts["warm"]["provider_requests"]["total"] == 2
    assert cohorts["warm"]["provider_requests"]["per_input"] == 1
    assert cohorts["current"]["model_cost_usd"] == 0
    assert cohorts["current"]["market_data_cost_usd"] is None
    assert report["comparison"]["latency_p95_reduction_pct"] == 80
    assert report["comparison"]["provider_requests_per_input_reduction_pct"] is None
    assert report["comparison"]["warm_vs_measured_cold"]["1-25"]["latency_p95_reduction_pct"] == 50
    assert report["comparison"]["warm_vs_measured_cold"]["1-25"]["provider_requests_per_input_reduction_pct"] == 0
    assert report["alerts"] == [] and report["targets"]["maximum_inputs"] == 100


@pytest.mark.anyio
@pytest.mark.parametrize("market", ["india", "indmoney_us"])
async def test_paper_report_only_reads_its_market_receipt(audit_db, market):
    requested = datetime.now(timezone.utc) - timedelta(seconds=3)
    finished = requested + timedelta(seconds=2)
    with bottom_metrics.capture() as meter:
        telemetry = meter.finish()
    fields = {"requested_at": requested.isoformat(), "finished_at": finished.isoformat()}
    assessment = {"returned": 1, "assessed": 1, "missing": 0}
    async with audit_db.sessions() as db:
        db.add_all([ActivityLog(user_id=7, resource_type="india", action=store.STAGE_OUTPUT + "score",
                    details=json.dumps({**fields, "state": {"status": "completed", "telemetry": telemetry,
                        "scorecard_inputs": {"evaluated_count": 1, "missing": 0, "unsupported": 1,
                                             "candidate_count": 2}}})),
                    ActivityLog(user_id=7, resource_type=us_bfs.KIND, action=us_bfs.FINISHED,
                    details=json.dumps({**fields, "status": "completed", "telemetry": telemetry,
                        "assessment": assessment, "input_count": 1}))])
        await db.commit()
        scope = await bottom_metrics.report(db, 7, market, scope="paper")
    cohort = scope["cohorts"]["current"]
    assert cohort["attempts"] == 1 and cohort["lifecycle_ms"]["p50"] == 2000
    assert cohort["provider_requests"]["total"] == 0
    expected = 2 if market == "india" else 1
    assert cohort["coverage"]["inputs"] == cohort["coverage"]["returned"] == expected
    assert cohort["coverage"]["assessed"] == 1
    assert cohort["coverage"]["missing"] == expected - 1


def test_us_shadow_paper_uses_same_risk_limits_and_counts_unpaired_separately():
    prices = {"score_close": 20, "stop": 19.8, "target": 22}
    rows = [
        {"listing": "NASDAQ:A", "score": 80, "entry_state": "qualified", "evidence": {
            **prices, "financial_shadow": {"version": 2, "score": 64, "reason": "Below 70", "reason_code": "below_threshold"}}},
        {"listing": "NASDAQ:B", "score": 64, "entry_state": "ineligible", "evidence": {
            **prices, "financial_shadow": {"version": 2, "score": 90, "reason": "Qualified", "reason_code": "qualified"}}},
        {"listing": "NASDAQ:C", "score": 85, "entry_state": "qualified", "evidence": prices},
    ]
    active, _ = us_bfs.paper_preview(rows, 1000, 100)
    result = us_bfs.shadow_paper_preview(rows, active, 1000, 100)
    summary = result["shadow_paper_state"]
    assert summary["entries_added"] == summary["entries_removed"] == summary["uncompared_active_entries"] == 1
    assert summary["compared_listings"] == 2
    assert [(row["listing"], row["quantity"]) for row in result["shadow_paper_rows"]] == [("NASDAQ:B", 4), ("NASDAQ:A", 0), ("NASDAQ:C", 0)]
