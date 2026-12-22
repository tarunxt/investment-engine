"""Provider-boundary Threats limits exercised on an isolated offline ledger."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from time import time

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.domains.api_usage import metering
from app.domains.api_usage.models import ApiUsageAttemptEvent
from app.domains.api_usage.recorder import reset_provider_usage_context, set_provider_usage_context
from app.domains.jobs.models import Job
from app.domains.runs import spend_guard
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, Run, RunJob
from app.domains.scorecards import storage, threat_spend
from test_auto_rebalance_audit_durability import anyio_backend, audit_db  # noqa: F401


@pytest.fixture
def ledger(audit_db, monkeypatch):
    engine = create_engine(audit_db.sync_url)
    sessions = sessionmaker(engine)
    monkeypatch.setattr(spend_guard, "SyncSessionLocal", sessions)

    def persist(values):
        with sessions() as db, db.begin():
            db.add(ApiUsageAttemptEvent(**values))

    monkeypatch.setattr(metering, "_persist_attempt", persist)
    yield sessions
    engine.dispose()


async def _jobs(db, workflow, count, *, budget=None, evidence_only=False):
    run = Run(user_id=workflow.user_id, prompt="fixture", prompt_preview="fixture")
    db.add(run)
    await db.flush()
    listing = "NSE:ABC" if workflow.portfolio == "india" else "NASDAQ:ABC"
    targets = {listing: ["C6"]}
    batch = {"kind": "equity_scorecard_batch_v1", "card": "threats", "threat_protocol": 1,
             "threat_batch": 0, "listings": [listing], "threat_targets": targets}
    await threat_spend.authorize(db, workflow, budget, evidence_only=evidence_only)
    attempt = await storage.append(db, workflow.id, "attempt", str(run.id), {
        "card": "threats", "settings": {"targets": [{"provider": "fixture", "model": "bounded"}],
        "threat_batches": [targets], "evidence_only": evidence_only},
        "threat_work": {"deadline": int(time()) + 90},
    })
    attempt.row.run_id = run.id
    ids = []
    for _ in range(count):
        job = Job(user_id=workflow.user_id, provider="fixture", model="bounded", prompt="fixture",
                  auto_rebalance_portfolio=workflow.portfolio, auto_rebalance_sequence=workflow.sequence,
                  request_context_json={"kind": "equity_output_sources_v1",
                     "market": "india" if workflow.portfolio == "india" else "us", "scorecard_batch": batch})
        db.add(job)
        await db.flush()
        db.add(RunJob(run_id=run.id, job_id=job.id, stage=1))
        ids.append(job.id)
    return ids


def _call(ledger, job_id, dispatch, *, phase="request"):
    with ledger() as db:
        job = db.get(Job, job_id)
        user_id = job.user_id
        token = spend_guard.bind_job_budget(db, job)
    usage = set_provider_usage_context(user_id=user_id, job_id=job_id)
    try:
        return metering.metered_call(dispatch, provider="fixture", meter_model="bounded", phase=phase,
                                     tariff_rates={"input": 0.1, "output": 0.5})
    finally:
        reset_provider_usage_context(usage)
        spend_guard.reset_job_budget(token)


def _denied():
    pytest.fail("A blocked Threats request reached the provider")


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
async def test_threat_limits_quotes_and_reserves_an_uncertain_request(audit_db, ledger, monkeypatch, portfolio):
    async with audit_db.sessions() as db:
        workflow = await db.get(Workflow, 7001)
        workflow.portfolio = portfolio
        first, second = await _jobs(db, workflow, 2, budget=5.00)
        source_run = await db.scalar(select(RunJob.run_id).where(RunJob.job_id == first))
        replay = await storage.append(db, workflow.id, "attempt", "replay", {"card": "threats", "settings": {}})
        replay.row.run_id = source_run
        await db.commit()
        with pytest.raises(spend_guard.SpendLimitError, match="original Threats"):
            await threat_spend.authorize(db, workflow, 5.01, evidence_only=False)
    monkeypatch.setattr(settings, "zerodha_run_charge_ceilings", {})
    with pytest.raises(spend_guard.SpendLimitError, match="No verified"):
        _call(ledger, first, _denied)
    quote = {
        "max_paise": 501, "contract_ref": "offline-fixture",
        "valid_until": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
    }
    monkeypatch.setattr(settings, "zerodha_run_charge_ceilings", {"fixture:bounded:request": quote})
    with pytest.raises(spend_guard.SpendLimitError, match="workflow spending limit"):
        _call(ledger, first, _denied)
    monkeypatch.setattr(settings, "zerodha_run_charge_ceilings", {
        "fixture:bounded:request": {**quote, "max_paise": 500},
    })
    with pytest.raises(spend_guard.SpendLimitError, match="one assigned model"):
        _call(ledger, first, _denied, phase="format_repair")

    def ambiguous():
        raise TimeoutError("fixture timeout after dispatch")

    with pytest.raises(TimeoutError):
        _call(ledger, first, ambiguous)
    with pytest.raises(spend_guard.SpendLimitError, match="already dispatched"):
        _call(ledger, first, _denied)
    with pytest.raises(spend_guard.SpendLimitError, match="workflow spending limit"):
        _call(ledger, second, _denied)
    async with audit_db.sessions() as db:
        jobs = (await db.scalars(select(Job))).all()
        info = await threat_spend.usage(db, jobs)
        assert info["requests_reserved"] == info["requests_observed"] == info["requests_finished"] == 1
        assert info["reserved_paise"] == 500 and info["unknown_cost_requests"] == 1


@pytest.mark.anyio
async def test_threat_concurrency_and_daily_request_limit_cross_markets(audit_db, ledger, monkeypatch):
    monkeypatch.setattr(settings, "threats_account_concurrent_request_limit", 1)
    monkeypatch.setattr(settings, "threats_account_daily_request_limit", 2)
    async with audit_db.sessions() as db:
        india = await db.get(Workflow, 7001)
        us = Workflow(id=7002, user_id=7, portfolio="indmoney_us", sequence=42, label="US")
        db.add(us)
        await db.flush()
        first, third = await _jobs(db, india, 2)
        second, = await _jobs(db, us, 1)
        await db.commit()
    started, release = Event(), Event()

    def response():
        return {"usage": {"input_tokens": 50, "output_tokens": 40, "output_tokens_details": {"reasoning_tokens": 5}}}

    def blocking():
        started.set()
        assert release.wait(5)
        return response()

    with ThreadPoolExecutor() as pool:
        running = pool.submit(_call, ledger, first, blocking)
        try:
            assert started.wait(5)
            with pytest.raises(spend_guard.SpendLimitError, match="concurrency limit"):
                _call(ledger, second, _denied)
        finally:
            release.set()
            running.result(timeout=5)
    assert _call(ledger, second, response) == response()
    with pytest.raises(spend_guard.SpendLimitError, match="daily Threats request limit"):
        _call(ledger, third, _denied)
    async with audit_db.sessions() as db:
        info = await threat_spend.usage(db, (await db.scalars(select(Job))).all())
        assert info["requests_observed"] == info["requests_reserved"] == 2
        assert info["input_tokens"] == 100 and info["reasoning_tokens"] == 10
        assert info["reserved_paise"] is None and info["unknown_cost_requests"] == 0


@pytest.mark.anyio
async def test_threat_evidence_only_cannot_authorize_a_model_job(audit_db, ledger):
    async with audit_db.sessions() as db:
        job, = await _jobs(db, await db.get(Workflow, 7001), 1, evidence_only=True)
        await db.commit()
    with pytest.raises(spend_guard.SpendLimitError, match="differs from its authorization"):
        _call(ledger, job, _denied)
