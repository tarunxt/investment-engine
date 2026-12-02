from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import BackgroundTasks, HTTPException
from pydantic import ValidationError
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.recovery import recovery_http_allowed
from app.domains.jobs.models import Job
from app.domains.runs import spend_guard
from app.domains.runs.models import Run, RunJob
from app.domains.scorecards import rebalance_observation as pilot, storage
from app.infrastructure.database.outbox.models import OutboxMessage
from app.shared.types import JobStatus
from scripts.collect_rebalance_observation import export_pair
from test_auto_rebalance_audit_durability import anyio_backend, audit_db
from test_jobs_admission_dispatch import sqlite_jsonb  # noqa: F401 - compile SQLite fixture only
from test_rebalance_rules_candidate import AS_OF, packet


ACTOR = SimpleNamespace(id=7)


def enable(monkeypatch, max_paise=3000):
    monkeypatch.setenv("CREDX_REBALANCE_OBSERVATION_OWNERS", "7")
    monkeypatch.setenv("CREDX_REBALANCE_OBSERVATION_TOTAL_MAX_PAISE", str(max_paise))
    monkeypatch.setenv("CREDX_REBALANCE_OBSERVATION_ENABLED", "1")
    monkeypatch.setattr(settings, "zerodha_run_charge_ceilings", {
        "deepseek:deepseek-v4-flash:request": {"max_paise": 400, "contract_ref": "fixture",
                                              "valid_until": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()},
    })


async def make_case(db, *, market="india", sequence=43):
    portfolio, prefix, ccy = ("india", "NSE", "INR") if market == "india" else ("indmoney_us", "NASDAQ", "USD")
    listing, missing = prefix + ":DEMO", prefix + ":GAP"
    workflow = storage.Workflow(user_id=ACTOR.id, portfolio=portfolio, sequence=sequence,
                                label="Frozen sample", status="completed")
    run = Run(user_id=ACTOR.id, prompt="incumbent", prompt_preview="incumbent", status=JobStatus.COMPLETED)
    db.add_all([workflow, run])
    await db.flush()
    manifest = {
        "market": market, "currency": ccy, "as_of": AS_OF, "strategy": "og", "research_horizon_weeks": [2, 12],
        "stocks": [{"listing": listing, "units": 0, "settled": 0}, {"listing": missing, "units": None}],
    }
    revision = await storage.append(db, workflow.id, "revision", "inputs", {"manifest": manifest, "digest": "freeze"})
    evidence = await storage.append(db, workflow.id, "packet", "evidence", {
        "research": {"version": 4, "packets": {
            listing: packet(listing, ccy), missing: {"allowed": {}, "refs": {}, "units": None},
        }},
    }, revision_id=revision.id)
    baseline = await storage.append(db, workflow.id, "attempt", "incumbent", {
        "card": "rebalance", "settings": {"packet_id": evidence.id},
        "result": {"rebalance_version": 2, "rows": [{"listing": listing, "score": 55}, {"listing": missing, "score": None}]},
    }, revision_id=revision.id)
    baseline.row.status = "completed"
    baseline.row.run_id = run.id
    return portfolio, listing, missing, baseline, workflow


@pytest.fixture
async def observation_db(audit_db):
    async with audit_db.engine.begin() as conn:
        await conn.run_sync(OutboxMessage.__table__.create)
    return audit_db


@pytest.mark.anyio
@pytest.mark.parametrize("market", ["india", "us"])
async def test_isolated_observation_dispatch_projection_and_export(observation_db, monkeypatch, market):
    enable(monkeypatch)
    async with observation_db.sessions() as db:
        portfolio, listing, missing, baseline, wf = await make_case(db, market=market)
        await db.commit()
        baseline_id, workflow_id = baseline.id, wf.id
        before = await pilot.read_observation(portfolio, baseline_id, db, ACTOR)
        assert before["can_start"] and before["minimum_cap_inr"] == 4 and before["maximum_cap_inr"] == 30
        with pytest.raises(HTTPException) as denied:
            await pilot.read_observation(portfolio, baseline_id, db, SimpleNamespace(id=8))
        assert denied.value.status_code == 404
        body, bg = pilot.ObservationStart(max_cost_inr=12), BackgroundTasks()
        first = (await pilot.start_observation(portfolio, baseline_id, body, bg, db, ACTOR))["observation"]
        assert len(bg.tasks) == 1
        assert first["status"] == "queued" and first["scored"] == 1 and first["expected"] == 2
        assert {row["listing"] for row in first["rows"]} == {listing, missing}
        retry = BackgroundTasks()
        second = (await pilot.start_observation(portfolio, baseline_id, body, retry, db, ACTOR))["observation"]
        assert second["id"] == first["id"] and second["job_id"] == first["job_id"]
        assert len(retry.tasks) == 1  # The same pending obligation, never a second job.
        assert await db.scalar(select(func.count()).select_from(OutboxMessage)) == 1
        assert await db.scalar(select(func.count()).select_from(RunJob)) == 0
        assert len((await db.scalars(select(storage.Stage).where(storage.of_kind("attempt")))).all()) == 1
        assert baseline.result_json["rows"][0]["score"] == 55
        await db.rollback()

    engine = create_engine(observation_db.sync_url)

    @contextmanager
    def session_factory():
        with Session(engine) as session:
            yield session

    try:
        with session_factory() as db:
            job = db.get(Job, first["job_id"])
            assert job.auto_rebalance_sequence is None
            token = spend_guard.bind_job_budget(db, job)
            try:
                for index in range(3):
                    spend_guard.reserve_transport("deepseek", job.model, "request", f"{job.id}-fixture-{index}",
                                                  session_factory=session_factory)
                with pytest.raises(spend_guard.SpendLimitError, match="spending limit"):
                    spend_guard.reserve_transport("deepseek", job.model, "request", f"{job.id}-fixture-denied",
                                                  session_factory=session_factory)
                monkeypatch.setenv("CREDX_REBALANCE_OBSERVATION_ENABLED", "0")
                with pytest.raises(spend_guard.SpendLimitError, match="disabled"):
                    spend_guard.reserve_transport("deepseek", job.model, "request", f"{job.id}-fixture-disabled",
                                                  session_factory=session_factory)
            finally:
                spend_guard.reset_job_budget(token)
            job.status = JobStatus.COMPLETED
            job.runtime_metadata_json = {"rebalance_records": {
                "rows": {}, "routing": {"mode": "lean-v1", "paid_requests": 3, "stopped_reason": "workflow_budget"},
            }}
            db.commit()
            pilot.publish_terminal(db, job.id)
            pilot.publish_terminal(db, job.id)
    finally:
        engine.dispose()

    async with observation_db.sessions() as db:
        result = (await pilot.read_observation(portfolio, baseline_id, db, ACTOR))["observation"]
        assert result["status"] == "partial"
        assert result["reserved_inr"] == 12
        assert (await db.get(storage.Workflow, workflow_id)).status == "completed"
        pair = await export_pair(db, ACTOR.id, portfolio, baseline_id, first["id"])
        assert pair["baseline"]["rows"][0]["score"] == 55
        assert pair["candidate"]["artifact"] == f"rebalance-observation:{first['id']}"
        assert pair["candidate"]["evidence_digest"] == pair["baseline"]["evidence_digest"]
        assert "billing" not in pair["candidate"] and "timing" not in pair["candidate"]


@pytest.mark.anyio
async def test_allocations_share_owner_campaign_and_failed_admission_creates_no_job(observation_db, monkeypatch):
    enable(monkeypatch, 1500)
    async with observation_db.sessions() as db:
        india, _, _, old, _ = await make_case(db)
        us, _, _, other, _ = await make_case(db, market="us")
        await db.commit()
        await pilot.start_observation(india, old.id, pilot.ObservationStart(max_cost_inr=12), BackgroundTasks(), db, ACTOR)
        remaining = await pilot.read_observation(us, other.id, db, ACTOR)
        assert not remaining["can_start"] and remaining["maximum_cap_inr"] == 3
        with pytest.raises(HTTPException) as rejected:
            await pilot.start_observation(us, other.id, pilot.ObservationStart(max_cost_inr=4), BackgroundTasks(), db, ACTOR)
        assert rejected.value.status_code == 409
        assert await db.scalar(select(func.count()).select_from(Job)) == 1


@pytest.mark.parametrize("amount", [True, "4", 0, 1000.01, 4.001, float("nan")])
def test_observation_has_a_real_explicit_inr_amount(amount):
    with pytest.raises(ValidationError):
        pilot.ObservationStart(max_cost_inr=amount)


def test_recovery_containment_allows_only_the_explicit_rebalance_observation_write():
    valid = "/runs/scorecards/indmoney_us/attempts/123/rebalance-observation"
    assert recovery_http_allowed("POST", valid)
    assert not recovery_http_allowed("PUT", valid)
    assert not recovery_http_allowed("POST", valid + "/unexpected")
