from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.domains.api_usage.models import ApiUsageAttemptEvent
from app.domains.jobs.models import Job
from app.domains.runs.models import AutoRebalanceWorkflow, Run, RunJob
from app.domains.runs.workflow_events import BrowserObservation, list_events, save_observation
from app.domains.scorecards import storage
from app.domains.scorecards.universe import publish_manifest
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot as Snapshot
from test_auto_rebalance_audit_durability import FINISH, START, anyio_backend, audit_db, write


@pytest.mark.anyio
async def test_chronology_keeps_provider_failures_and_deduplicates_retried_writes(audit_db):
    await write(audit_db, "sync", "completed", started_at=START, completed_at=FINISH)
    await write(audit_db, "sync", "completed", started_at=START, completed_at=FINISH)
    browser = BrowserObservation(observation_id=uuid4(), kind="basket", stage="basket", status="waiting")
    async with audit_db.sessions() as db:
        job = Job(user_id=7, provider="fixture", model="requested", prompt="private fixture prompt")
        other = Job(user_id=8, provider="fixture", model="other", prompt="private fixture prompt")
        run = Run(user_id=7, prompt="private fixture prompt", prompt_preview="private fixture prompt",
                  auto_rebalance_portfolio="india", auto_rebalance_sequence=42)
        db.add_all([job, other, run])
        await db.flush()
        db.add(RunJob(run_id=run.id, job_id=job.id))
        for owner, provider_job in [(7, job), (8, other)]:
            db.add(ApiUsageAttemptEvent(user_id=owner, job_id=provider_job.id, event_id=str(uuid4()),
                   attempt_id=str(uuid4()), event_kind="finished", market="india", stage="swing",
                   phase="request", status="failed", requested_provider="fixture", actual_provider="fixture",
                   requested_model="requested", actual_model=None, http_status=402, error_type="Credit",
                   started_at=START, finished_at=FINISH, instrumentation_scope="test", workflow_id="7001",
                   provider_request_id="private provider reference"))
        await db.commit()
        await save_observation(db, 7, "india", 42, browser)
        await save_observation(db, 7, "india", 42, browser)

        first = await list_events(db, 7, "india", 42, None, 2)
        items = first["items"]
        cursor = first["next_before"]
        while cursor:
            next_page = await list_events(db, 7, "india", 42, cursor, 2)
            items += next_page["items"]
            cursor = next_page["next_before"]
        assert [item["type"] for item in items if item["type"] != "notification.queued"] == [
            "browser.basket", "workflow.updated", "stage.updated", "provider.finished",
        ]
        assert sum(item["type"] == "notification.queued" for item in items) <= 1
        assert items[-1]["details"]["http_status"] == 402
        assert items[-1]["details"]["requested_model"] == "requested"
        assert "actual_model" not in items[-1]["details"]
        assert "private" not in str(items)
        with pytest.raises(HTTPException, match="No saved workflow"):
            await list_events(db, 8, "india", 42, None, 1)
        with pytest.raises(HTTPException, match="No saved workflow"):
            await save_observation(db, 7, "indmoney_us", 42, browser)


@pytest.mark.anyio
async def test_legacy_artifact_with_null_coverage_keeps_missing_counts(audit_db):
    async with audit_db.sessions() as db:
        await storage.append(db, 7001, "revision", "legacy", {
            "manifest": {"stocks": [], "unresolved": None, "screener_runs": None},
        })
        await db.commit()
        events = await list_events(db, 7, "india", 42, None, 10)
        details = events["items"][0]["details"]
        assert details["listings"] == 0
        assert "unresolved" not in details


@pytest.mark.anyio
async def test_merge_keeps_stage_one_positions_if_kite_refreshes_daily_snapshot(audit_db):
    async with audit_db.engine.begin() as connection:
        await connection.run_sync(Snapshot.__table__.create)
    async with audit_db.sessions() as db:
        snapshot = Snapshot(user_id=7, snapshot_date=START.date(), captured_at=START, holdings_count=1,
                            holdings=[{"exchange": "NSE", "tradingsymbol": "FIRST", "quantity": 4, "last_price": 101.0}],
                            available_margin=500.0)
        db.add(snapshot)
        await db.commit()
        snapshot_id = snapshot.id

    await write(audit_db, "sync", "completed", summary={"final_inputs": {"snapshot_at": START.isoformat()}})
    async with audit_db.sessions() as db:
        refreshed = await db.get(Snapshot, snapshot_id)
        refreshed.captured_at = START + timedelta(minutes=5)
        refreshed.holdings = [{"exchange": "NSE", "tradingsymbol": "SECOND", "quantity": 92}]
        refreshed.available_margin = 17.0
        await db.commit()
        workflow = await db.get(AutoRebalanceWorkflow, 7001)
        manifest = await publish_manifest(db, 7, workflow, SimpleNamespace(
            captured_at=START, snapshot_id=snapshot_id, swing_job_ids=[], verified_listings=[],
        ))
        assert [stock["listing"] for stock in manifest["stocks"]] == ["NSE:FIRST"]
        assert manifest["stocks"][0]["units"] == 4
        assert manifest["funds"]["value"] == 500.0
        events = await list_events(db, 7, "india", 42, None, 10)
        frozen = next(item for item in events["items"] if item["type"] == "portfolio.snapshot_saved")
        assert frozen["details"]["holdings"] == 1
        assert "FIRST" not in str(frozen)


@pytest.mark.anyio
async def test_run_log_search_applies_before_pagination_and_is_owner_scoped(audit_db):
    from app.domains.runs.workflow_events import record
    async with audit_db.sessions() as db:
        record(db, 7001, "chart.recovery_checked", "trend-pullback",
               unverified_listings=[{"listing": "NSE:FIXTURE", "reason": "bars"}])
        record(db, 7001, "chart.recovery_checked", "tight-base",
               unverified_listings=[{"listing": "NSE:OTHER", "reason": "bars"}])
        await db.commit()
        page = await list_events(db, 7, "india", 42, None, 1, search="nse:fixture",
                                 stage="trend-pullback", source_filter="workflow")
        assert page["workflow_id"] == 7001
        assert page["next_before"] is None
        assert len(page["items"]) == 1
        assert page["items"][0]["stage"] == "trend-pullback"
        assert not (await list_events(db, 7, "india", 42, None, 1, search="%_"))["items"]
        with pytest.raises(HTTPException, match="No saved workflow"):
            await list_events(db, 8, "india", 42, None, 1, search="NSE:FIXTURE")


@pytest.mark.anyio
async def test_both_markets_batched_logs_filters_and_sanitized_legacy(audit_db):
    from app.domains.runs.workflow_events import record, record_listing_batches
    from app.domains.runs.models import AutoRebalanceWorkflowEvent
    async with audit_db.sessions() as db:
        db.add(AutoRebalanceWorkflow(id=7002, user_id=7, portfolio="indmoney_us",
                                     sequence=43, label="US Run #43"))
        await db.flush()
        for workflow, venue in [(7001, "NSE"), (7002, "NASDAQ")]:
            record(db, workflow, "chart.recovery_checked", "screeners",
                   provider="fixture", status="failed", error_type="TimeoutError",
                   attempt=2, http_status=504, capture_id=123, access_token="untrusted-marker")
            record_listing_batches(db, workflow, "chart.listing_coverage", "screeners",
                capture_id=123, attempt=2, status="partial",
                listings=[{"listing": f"{venue}:X{i}", "missing_sessions": ["2026-12-24"]} for i in range(31)])
        db.add(AutoRebalanceWorkflowEvent(workflow_id=7001, event_type="legacy.fixture",
            stage="screeners", recorded_at=START, details={"api_key": "untrusted-marker", "status": "partial"}))
        await db.commit()
        for market, sequence, venue in [("india", 42, "NSE"), ("indmoney_us", 43, "NASDAQ")]:
            page = await list_events(db, 7, market, sequence, None, 100,
                severity_filter="error", provider_filter="fixture", error_code="504", retry_only=True)
            assert len(page["items"]) == 1
            assert page["items"][0]["details"]["attempt"] == 2
            assert page["items"][0]["severity"] == "error"
            page = await list_events(db, 7, market, sequence, None, 100, search=f"{venue}:X30")
            assert len(page["items"]) == 1
            assert page["items"][0]["details"]["batch_count"] == 3
            assert not (await list_events(db, 7, market, sequence, None, 100, search="untrusted-marker"))["items"]
            with pytest.raises(HTTPException, match="No saved workflow"):
                await list_events(db, 8, market, sequence, None, 100)


@pytest.mark.anyio
async def test_rotation_preserves_hot_and_failed_runs_and_search(audit_db, monkeypatch):
    from app.domains.runs.log_archive import rotate, restore, ENCODING
    from app.domains.runs.workflow_events import record
    from app.domains.runs.models import AutoRebalanceWorkflowEvent
    from sqlalchemy import select
    monkeypatch.setenv("CREDX_RUN_LOG_HOT_RUNS", "5")
    monkeypatch.setenv("CREDX_RUN_LOG_ROTATE_BATCH", "100")
    async with audit_db.sessions() as db:
        for market, start_id in (("india", 8100), ("indmoney_us", 8200)):
            for idx in range(8):
                workflow_id = start_id + idx
                status = "completed" if idx < 6 else ("failed" if idx == 6 else "running")
                db.add(AutoRebalanceWorkflow(id=workflow_id, user_id=7, portfolio=market,
                    sequence=workflow_id, label=f"Rotation {idx}", status=status,
                    completed_at=START + timedelta(days=idx) if idx < 7 else None))
                await db.flush()
                record(db, workflow_id, "chart.listing_coverage", "screeners", status="partial",
                    provider="fixture", error_code="missing_bars", attempt=2,
                    listing_coverage=[{"listing": f"FIXTURE:{workflow_id}:{i}",
                                       "missing_sessions": ["2026-12-24"] * 100} for i in range(12)])
        await db.commit()
        result = await rotate(db)
        assert result["rotated"] == 2
        assert result["logical_bytes_saved"] > 0
        await db.commit()
        for market, start_id in (("india", 8100), ("indmoney_us", 8200)):
            for idx in range(8):
                saved = await db.scalar(select(AutoRebalanceWorkflowEvent).where(
                    AutoRebalanceWorkflowEvent.workflow_id == start_id + idx))
                assert (saved.details.get("archive_encoding") == ENCODING) == (idx == 0)
            page = await list_events(db, 7, market, start_id, None, 5,
                search=f"fixture:{start_id}:11", provider_filter="fixture", retry_only=True, error_code="missing_bars")
            assert len(page["items"]) == 1
            assert page["items"][0]["details"]["listing_coverage"][-1]["listing"] == f"FIXTURE:{start_id}:11"
            assert "archive_payload" not in page["items"][0]["details"]
            assert not (await list_events(db, 7, market, start_id, None, 5, search="not-present"))["items"]
        assert (await rotate(db))["rotated"] == 0
        assert (await restore(db))["restored"] == 2
        await db.commit()
        assert (await restore(db))["restored"] == 0


def test_actionable_listing_receipts_log_hold_and_zero_reasons_without_amounts():
    from app.domains.runs.workflow_events import actionable_listing_receipts
    from app.domains.runs.log_safety import safe_details
    raw = [
        {"listing": "NSE:FIXTURE", "status": "Complete", "action": "Hold", "suggested_units": 0,
         "sizing_reason": "Hold", "trade_eligible": False,
         "sizing_plan": {"version": 1, "currency": "INR", "available_cash": 987654321}},
        {"listing": "NASDAQ:FIXTURE", "status": "Complete", "action": "Buy New", "suggested_units": None,
         "sizing_reason": "Allocation below the market order minimum after cash and exposure limits",
         "trade_eligible": False, "sizing_plan": {"version": 1, "currency": "USD", "gross_amount": 123456789}},
        {"listing": "NYSE:OTHER", "status": "Provisional", "action": None, "sizing_reason": "private token value",
         "suggested_units": None, "trade_eligible": False},
    ]
    result = safe_details({"listing_coverage": actionable_listing_receipts(raw)})
    india, us, unknown = result["listing_coverage"]
    assert (india["reason"], india["allocation_state"], india["trade_eligible"]) == ("hold", "zero", False)
    assert (us["reason"], us["allocation_state"]) == ("allocation_below_minimum", "unavailable")
    assert unknown["reason"] == "sizing_reason_unclassified"
    assert all(v not in str(result) for v in ("987654321", "123456789", "private token"))
