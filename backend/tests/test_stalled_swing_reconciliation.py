from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.domains.runs import swing_reconciliation as recovery
from app.shared.types import JobStatus


def child(response="saved rows", **changes):
    claim = {"state": "owned", "expires_at": 100, "provider_started": True, "pending_calls": 0}
    return SimpleNamespace(status=JobStatus.PROCESSING, response=response, scheduled_at=None,
                           runtime_metadata_json={"execution_claim": {**claim, **changes}})


@pytest.mark.parametrize("changes", [{"expires_at": 201, "pending_calls": 1},
                                     {"provider_started": False}, {"state": "retrying"}])
def test_live_or_redispatchable_job_is_preserved(changes):
    assert recovery.stopped_claim(child(**changes), 200) is None


def mock_run(*jobs):
    run = SimpleNamespace(id=488, current_stage=1, status=JobStatus.PROCESSING,
                          auto_rebalance_sequence=225, auto_rebalance_label="India Run #225 (Swing Scan)",
                          run_jobs=[SimpleNamespace(stage=1, job=j) for j in jobs])
    db = AsyncMock()
    locked, rows = Mock(), Mock()
    locked.one.return_value = SimpleNamespace(status=run.status, current_stage=1)
    rows.scalars.return_value.all.return_value = list(jobs)
    db.execute.side_effect = [locked, rows]
    return db, run


@pytest.mark.asyncio
@pytest.mark.parametrize("pending, outcome", [(0, JobStatus.PARTIAL), (1, JobStatus.FAILED)])
async def test_one_pass_one_recovered_partial(monkeypatch, pending, outcome):
    passed, partial = child(), child(state="reconciliation_needed", pending_calls=pending)
    passed.status = JobStatus.COMPLETED
    db, run = mock_run(passed, partial)
    monkeypatch.setattr(recovery, "configure_output_context", lambda *args: None)
    monkeypatch.setattr(recovery, "output_validation_metadata", lambda s: {"safe_to_render": True})
    await recovery.reconcile_swing(db, run)
    await recovery.reconcile_swing(db, run)
    assert passed.status == JobStatus.COMPLETED
    assert partial.status == outcome
    assert run.status == JobStatus.PARTIAL
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_balance_rejections_without_response_settle_immediately(monkeypatch):
    jobs = [child(response=None, state="reconciliation_needed", expires_at=500, pending_calls=1)
            for _ in range(2)]
    diagnostic = {"http_status": 402, "exception_message": "Error code 402: Insufficient Balance"}
    for job in jobs:
        job.runtime_metadata_json["failure_diagnostics"] = diagnostic
    db, run = mock_run(*jobs)
    monkeypatch.setattr(recovery, "time", lambda: 200)

    await recovery.reconcile_swing(db, run)
    await recovery.reconcile_swing(db, run)

    assert run.status == JobStatus.FAILED
    assert all(job.status == JobStatus.FAILED for job in jobs)
    assert all(job.error_message == diagnostic["exception_message"] and job.response is None for job in jobs)
    assert all(job.runtime_metadata_json["failure_diagnostics"] == diagnostic for job in jobs)
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_expired_swing_job_settles_while_live_job_continues(monkeypatch):
    expired = child(response=None, pending_calls=1)
    live = child(response=None, expires_at=500, pending_calls=1)
    db, run = mock_run(expired, live)
    monkeypatch.setattr(recovery, "time", lambda: 200)

    await recovery.reconcile_swing(db, run)

    assert expired.status == JobStatus.FAILED
    assert "saved a provider response" in expired.error_message
    assert live.status == run.status == JobStatus.PROCESSING
    db.commit.assert_awaited_once()
