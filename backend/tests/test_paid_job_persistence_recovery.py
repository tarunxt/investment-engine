from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.domains.ai_providers.base import AIProviderResponse
from app.domains.jobs import execution_claim as claim
from app.domains.jobs.models import Job
from app.domains.jobs.persistence_recovery import (
    FINAL_WRITE, PRIVATE_PAYLOAD, RECEIPTS, paid_recovery_projection, retry_db,
)
from app.domains.jobs.public_projection import public_value
from app.domains.jobs.repository import SyncJobRepository
from app.domains.jobs.output_contracts import source_hash
from app.shared.types import JobStatus


def disconnect():
    return OperationalError("SELECT", {}, Exception("synthetic SSL disconnect"), connection_invalidated=True)


@pytest.fixture
def db(tmp_path):
    import app.infrastructure.database.all_models  # register ORM relationships
    engine = create_engine(f"sqlite:///{tmp_path / 'jobs.db'}", pool_pre_ping=True)
    Job.__table__.create(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    with sessions() as s:
        s.add_all([
            Job(id=1, status=JobStatus.PENDING, provider="fixture", model="model", prompt="US Swing Scan"),
            Job(id=2, status=JobStatus.COMPLETED, provider="fixture", model="model", prompt="US Swing Scan",
                response="sibling", tokens_in=10, tokens_out=20, estimated_cost=0.01),
        ])
        s.commit()
    yield engine, sessions
    engine.dispose()


def response():
    return AIProviderResponse("synthetic response", 100, 200, .02, "fixture", "model")


@pytest.mark.parametrize("commit_after_write", [False, True])
def test_returned_receipt_commit_disconnect_reconciles_exact_id(db, commit_after_write):
    engine, sessions = db
    with sessions() as session:
        token = claim.admit(session, 1, "delivery")
    owner = claim.ExecutionOwnership(sessions, 1, token)
    owner.before_call(receipt_id="call-1")
    calls = 0
    class FaultSession(Session):
        def commit(self):
            nonlocal calls
            calls += 1
            if calls == 1:
                if commit_after_write:
                    super().commit()
                raise disconnect()
            super().commit()
    owner.session_factory = sessionmaker(engine, class_=FaultSession)
    owner.after_call(response=response(), receipt_id="call-1")
    owner.after_call(response=response(), receipt_id="call-1")  # exact receipt redelivery
    with sessions() as session:
        job = session.get(Job, 1)
        record = job.runtime_metadata_json[claim.KEY]
        assert record["pending_calls"] == 0
        assert not record["pending_receipt_ids"]
        assert len(record[RECEIPTS]) == 1
        assert record[RECEIPTS][0][PRIVATE_PAYLOAD]["content"] == response().content
        assert PRIVATE_PAYLOAD not in public_value(record)[RECEIPTS][0]
        assert job.response is None  # never publish raw response as an accepted result
        assert session.get(Job, 2).response == "sibling"
        # An expired delivery with a recorded paid response never calls again.
        assert claim.admit(session, 1, "after-restart", now=record["expires_at"] + 1) is None
        assert session.get(Job, 1).runtime_metadata_json[claim.KEY]["state"] == "reconciliation_needed"
    assert calls == (1 if commit_after_write else 2)


def test_missing_or_conflicting_receipt_blocks_owner(db):
    _, sessions = db
    with sessions() as session:
        token = claim.admit(session, 1, "delivery")
    owner = claim.ExecutionOwnership(sessions, 1, token)
    owner.before_call(receipt_id="call-1")
    with pytest.raises(claim.LostExecutionOwner):
        owner.after_call(response=response(), receipt_id="not-admitted")
    assert owner.lost_event.is_set()
    with sessions() as session:
        record = session.get(Job, 1).runtime_metadata_json[claim.KEY]
        assert record["pending_calls"] == 1
        assert not record.get(RECEIPTS)


@pytest.mark.parametrize("commit_after_write", [False, True])
def test_terminal_write_disconnect_exact_operation(db, commit_after_write, monkeypatch):
    _, sessions = db
    with sessions() as s:
        token = claim.admit(s, 1, "delivery")
        repo = SyncJobRepository(s)
        repo.execution_token = token
        owner = claim.ExecutionOwnership(sessions, 1, token)
        owner.before_call(receipt_id="call-1")
        owner.after_call(response=response(), receipt_id="call-1")
        commit = s.commit
        calls = 0
        def faulty_commit():
            nonlocal calls
            calls += 1
            if calls == 1:
                if commit_after_write:
                    commit()
                raise disconnect()
            commit()
        monkeypatch.setattr(s, "commit", faulty_commit)
        repo.update_status(s.get(Job, 1), JobStatus.COMPLETED,
                           response="validated", tokens_in=100, tokens_out=200, estimated_cost=.02)
        s.expire_all()
        saved = s.get(Job, 1)
        assert saved.status == JobStatus.COMPLETED
        assert saved.response == "validated"
        assert saved.tokens_in == 100 and saved.tokens_out == 200 and saved.estimated_cost == .02
        assert saved.runtime_metadata_json[FINAL_WRITE]
        assert PRIVATE_PAYLOAD not in saved.runtime_metadata_json[claim.KEY][RECEIPTS][0]
        assert s.get(Job, 2).estimated_cost == .01
        assert calls == (1 if commit_after_write else 2)


def test_mid_read_disconnect_and_stale_pool_use_reconnect(db):
    engine, sessions = db
    with sessions() as s:
        token = claim.admit(s, 1, "delivery")
        repo = SyncJobRepository(s)
        repo.execution_token = token
        initial = s.connection()
        initial.invalidate()
        s.rollback()
        # Actual invalidated pool checkout, followed by an injected mid-read disconnect.
        calls = 0
        @event.listens_for(engine, "before_cursor_execute")
        def interrupt(conn, cursor, statement, params, context, executemany):
            nonlocal calls
            if "SELECT" in statement and calls == 0:
                calls += 1
                conn.invalidate()
                raise disconnect()
        assert repo.get_fresh(1).id == 1
        assert calls == 1
        event.remove(engine, "before_cursor_execute", interrupt)


def test_bounded_retry_does_not_retry_non_disconnect():
    calls = []
    def fail():
        calls.append(1)
        raise disconnect()
    with pytest.raises(OperationalError):
        retry_db(fail, pause=lambda _: None)
    assert len(calls) == 3
    calls.clear()
    def semantic_error():
        calls.append(1)
        raise OperationalError("SELECT", {}, Exception("arbitrary"), connection_invalidated=False)
    with pytest.raises(OperationalError):
        retry_db(semantic_error, pause=lambda _: None)
    assert len(calls) == 1


@pytest.mark.parametrize("market,label", [("india","India"),("indmoney_us","IndMoney US")])
def test_historical_saved_response_visible_without_status_promotion(market, label):
    content = "persisted normalized response"
    job = SimpleNamespace(status=JobStatus.FAILED, prompt="Swing Scan",
        auto_rebalance_portfolio=market, auto_rebalance_label=f"{label} Run #1 (Swing Scan)",
        error_message="SSL connection has been closed unexpectedly", response=content,
        runtime_metadata_json={
            "execution_claim": {"state":"finished", "progress":{"provider_call_returned_at":100}},
            "deterministic_output": {"response_hash": source_hash(content), "safe_to_render":False,
                "coverage":{"validated_rows":12,"source_rows":20}}})
    result = paid_recovery_projection(job)
    assert result["state"] == "saved_response_review_required"
    assert result["validated_rows"] == 12 and result["source_rows"] == 20
    assert result["automatic_replay"] is False and job.status == JobStatus.FAILED
    job.response = "changed"
    assert paid_recovery_projection(job)["state"] == "receipt_unverified"


@pytest.mark.parametrize("market,venue", [("india","NSE"),("indmoney_us","NASDAQ")])
def test_swing_worker_reconnect_does_not_repeat_paid_generation(db, market, venue, monkeypatch):
    from app.domains.jobs import tasks
    from app.domains.runs.models import Run, RunJob
    from app.domains.ai_providers.factory import ProviderFactory
    from app.domains.jobs.output_contracts import SWING_COLUMNS
    from test_output_contracts import swing_row, table

    engine, sessions = db
    for model in (Run, RunJob):
        model.__table__.create(engine)
    header = table(SWING_COLUMNS, [])
    prompt = "Swing Scan\nChoose exactly 5 stocks.\n" + header
    with sessions() as session:
        job = session.get(Job, 1)
        job.prompt = prompt
        job.auto_rebalance_portfolio = market
        job.auto_rebalance_label = ("India" if market == "india" else "IndMoney US") + " Run #1 (Swing Scan)"
        session.commit()
    calls = []
    fault = [False]
    class FakeProvider:
        def generate(self, **kwargs):
            calls.append(kwargs["model"])
            fault[0] = True
            return AIProviderResponse(
                table(SWING_COLUMNS,[swing_row(f"T{i}", exchange_symbol=venue) for i in range(5)]),
                101, 202, .02, "fixture", "model")
    @event.listens_for(engine, "before_cursor_execute")
    def interrupt(conn, cursor, statement, params, context, executemany):
        if fault[0] and "SELECT" in statement and "jobs" in statement:
            fault[0] = False
            conn.invalidate()
            raise disconnect()
    monkeypatch.setattr(ProviderFactory, "create", lambda *args: FakeProvider())
    monkeypatch.setattr(tasks, "SyncSessionLocal", sessions)
    monkeypatch.setattr(tasks, "_publish_job_update", lambda *_: None)
    monkeypatch.setattr(tasks, "_refresh_run_status", lambda *_: None)
    monkeypatch.setattr(tasks, "register_job_task_sync", lambda *_: None)
    tasks.execute_ai_job.run(1)
    tasks.execute_ai_job.run(1)  # redelivery must not generate again
    with sessions() as s:
        job = s.get(Job, 1)
        assert calls == ["model"]
        assert job.status == JobStatus.COMPLETED, job.error_message
        assert job.tokens_in == 101 and job.tokens_out == 202 and job.estimated_cost == .02
        assert len(job.runtime_metadata_json[claim.KEY][RECEIPTS]) == 1
        assert s.get(Job, 2).response == "sibling"


def test_paid_return_does_not_replace_independently_committed_cancellation(db):
    _, sessions = db
    with sessions() as worker:
        token = claim.admit(worker, 1, "delivery")
        owner = claim.ExecutionOwnership(sessions, 1, token)
        owner.before_call(receipt_id="call-1")
        with sessions() as api:
            job = api.get(Job, 1)
            job.status = JobStatus.FAILED
            job.error_message = "Cancelled by user"
            api.commit()
        with pytest.raises(claim.LostExecutionOwner):
            owner.after_call(response=response(), receipt_id="call-1")
        claim.reconcile(worker, 1, token, evidence={"response": response().content})
    with sessions() as verify:
        job = verify.get(Job, 1)
        assert job.status == JobStatus.FAILED
        assert job.error_message == "Cancelled by user"
        assert job.response is None
        assert claim.admit(verify, 1, "redelivery") is None
