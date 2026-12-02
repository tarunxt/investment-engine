from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import BackgroundTasks

from app.domains.scorecards import board, bottom, bottom_rows, bottom_work, custom, router, storage, tasks
from app.infrastructure.database import session
from test_auto_rebalance_audit_durability import audit_db, anyio_backend


def test_invalid_numeric_and_unresolved_rows_cannot_be_actionable():
    stock = {"listing": "NSE:ONE", "name": "One"}
    bad = {"listing": "NSE:ONE", "score": float("nan"), "setup_state": "scored",
           "output": {"Reason": "Qualified"}}
    [row] = bottom_rows.reconcile([stock], [bad])
    assert row["score"] is None and row["reason_code"] == "invalid_score"
    assert row["entry_state"] == "ineligible"
    [good] = bottom_rows.reconcile([stock], [{**bad, "score": 70}])
    assert good["entry_state"] == "qualified"


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio,first,second", [
    ("india", "NSE:ONE", "NSE:TWO"),
    ("indmoney_us", "NASDAQ:ONE", "NYSE:TWO"),
])
async def test_queue_and_evidence_failures_preserve_rows_then_recover_same_manifest(
        audit_db, monkeypatch, portfolio, first, second):
    from app.domains.scorecards import bottom_us

    owner = SimpleNamespace(id=7, username="fixture")
    monkeypatch.setattr(session, "AsyncSessionLocal", audit_db.sessions)
    monkeypatch.setattr(bottom, "equity_analysis_configured_for", lambda *_: True)
    monkeypatch.setenv("CREDX_US_SHARED_SCORECARDS", "")
    task = tasks.run_india_bottom_scorecard if portfolio == "india" else tasks.run_us_bottom_scorecard
    dispatch = Mock(side_effect=[OSError("synthetic queue unavailable"), None, None])
    monkeypatch.setattr(task, "apply_async", dispatch)
    success_row = {"listing": first, "score": 85, "setup_state": "scored", "output": {"Reason": "Qualified"}}
    now = 100.0
    monkeypatch.setattr(bottom_work.time, "time", lambda: now)
    stamp = "2026-12-02T21:00:00+00:00"
    if portfolio == "india":
        data = {"market_as_of": stamp, "rows": [{"symbol": first, "score": 85, "reason": "Qualified"}]}
        evaluate = AsyncMock(side_effect=[TimeoutError(), data])
        monkeypatch.setattr(bottom, "evaluate", evaluate)
    else:
        evaluate = AsyncMock(side_effect=[TimeoutError(), ([success_row], stamp)])
        monkeypatch.setattr(bottom_us, "evaluate", evaluate)
    async with audit_db.sessions() as db:
        workflow_id = 7001
        if portfolio == "indmoney_us":
            workflow_id = 7009
            db.add(storage.Workflow(id=workflow_id, user_id=7, portfolio=portfolio, sequence=42, label="US Run #42"))
            await db.commit()
        stocks = [{"listing": key, "origin": "holding", "units": 0, "settled": 0} for key in (first, second)]
        rev = await storage.append(db, workflow_id, "revision", "source",
                                   {"digest": "hash", "manifest": {"as_of": stamp, "stocks": stocks}})
        rev_id = rev.id
        await db.commit()
        current = await board.read_board(db, 7, portfolio)
        launched = await bottom.start(db, owner, rev_id, custom.Launch(sequence=42, board_version=current["version"]),
                                      BackgroundTasks(), portfolio)
        attempt_id = launched["id"]
        pending = await router.attempt_result(portfolio, attempt_id, db, owner)
        assert pending["input_count"] == 2 and pending["assessment"]["pending"] == 2
        await db.rollback()
        now += 31
        await bottom_work.dispatch(db, 7, portfolio, attempt_id)
        await bottom.execute(*dispatch.call_args.args[0], portfolio=portfolio)
        db.expire_all()
        original = await router.attempt_result(portfolio, attempt_id, db, owner)
        assert original["status"] == "failed"
        assert [row["listing"] for row in original["rows"]] == [first, second]
        assert original["assessment"]["failed"] == 2 and original["jobs"] == 0
        retry = await storage.by_key(db, "attempt", f"bottom/recovery-{attempt_id}", workflow_id=workflow_id, revision_id=rev_id)
        retry_id = retry.id
        await db.rollback()
        now += 91
        await bottom_work.dispatch(db, 7, portfolio, retry_id)
        await bottom.execute(*dispatch.call_args.args[0], portfolio=portfolio)
        db.expire_all()
        repaired = await router.attempt_result(portfolio, retry_id, db, owner)
        assert repaired["status"] == "partial"
        assert [row["score"] for row in repaired["rows"]] == [85, None]
        assert (await router.attempt_result(portfolio, attempt_id, db, owner)) == original


@pytest.mark.anyio
async def test_checkpointed_rejection_is_visible_and_survives_later_failure(audit_db, monkeypatch):
    owner = SimpleNamespace(id=7, username="fixture")
    monkeypatch.setattr(session, "AsyncSessionLocal", audit_db.sessions)
    monkeypatch.setattr(bottom, "equity_analysis_configured_for", lambda *_: True)
    dispatch = Mock()
    monkeypatch.setattr(tasks.run_india_bottom_scorecard, "apply_async", dispatch)
    seen = []

    async def evidence(*_):
        await bottom_work.publish_progress([{"listing": "NSE:REJECT", "setup_state": "no_setup",
                                             "output": {"Reason": "No qualifying support setup"}}])
        async with audit_db.sessions() as db:
            seen.extend((await router.attempt_result("india", attempt_id, db, owner))["rows"])
        raise TimeoutError

    monkeypatch.setattr(bottom, "evaluate", evidence)
    async with audit_db.sessions() as db:
        source = await storage.append(db, 7001, "revision", "bottom-progress",
            {"digest": "test", "manifest": {"as_of": "2026-12-02T10:00:00+00:00",
             "stocks": [{"listing": "NSE:REJECT"}, {"listing": "NSE:WAIT"}]}})
        await db.commit()
        current = await board.read_board(db, owner.id)
        started = await bottom.start(db, owner, source.id,
            custom.Launch(sequence=42, board_version=current["version"]), BackgroundTasks())
        attempt_id = started["id"]
        await bottom.execute(*dispatch.call_args.args[0])
        db.expire_all()
        done = await router.attempt_result("india", attempt_id, db, owner)
    assert [row["setup_state"] for row in seen] == ["no_setup", "pending"]
    assert [row["setup_state"] for row in done["rows"]] == ["no_setup", "failed"]
    assert done["telemetry"]["first_table_ready_ms"] >= 0
