import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.domains.jobs.models import Job
from app.domains.runs.models import AutoRebalanceWorkflow, Run, RunJob
from app.domains.scorecards import router, storage, tasks, threat_replay, threat_workflow
from app.shared.types import JobStatus
from scripts.replay_threats import evaluate
from test_auto_rebalance_audit_durability import anyio_backend, audit_db  # noqa: F401
from test_threat_protocol import CUTOFF, _inconclusive_fillers, encode, event, packet


@pytest.mark.anyio
@pytest.mark.parametrize(("portfolio", "market", "venue"), [
    ("india", "india", "NSE"), ("indmoney_us", "us", "NASDAQ"),
])
async def test_rechecks_failed_archived_json_without_provider_calls(audit_db, monkeypatch, portfolio, market, venue):
    broker = Mock()
    dispatch = AsyncMock()
    monkeypatch.setattr(tasks.process_threat_work, "apply_async", broker)
    monkeypatch.setattr(threat_workflow.CreateRunUseCase, "execute", dispatch)
    workflow_id = 7001 if market == "india" else 7002
    keys = [f"{venue}:S{i:02}" for i in range(74)]
    manifest = {"market": market, "as_of": CUTOFF, "stocks": [{"listing": key} for key in keys]}
    assigned = {key: ["C6"] for key in keys[:10]}
    bundle = packet(keys[0], "C6")
    bundle.update(targets=assigned, matrix={key: {"C6": ["filing"]} for key in assigned})
    async with audit_db.sessions() as db:
        if market == "us":
            db.add(AutoRebalanceWorkflow(id=workflow_id, user_id=7, portfolio=portfolio, sequence=42, label="US Run"))
            await db.flush()
        revision = await storage.append(db, workflow_id, "revision", "frozen", {"manifest": manifest})
        research = await storage.append(db, workflow_id, "packet", "packet", {"research": bundle}, revision_id=revision.id)
        run = Run(user_id=7, prompt="archived", prompt_preview="archived")
        db.add(run)
        await db.flush()
        response = encode([_inconclusive_fillers(key, "C6") for key in assigned])
        job = Job(user_id=7, provider="deepseek", model="deepseek-v4-flash", prompt="archived",
                  status=JobStatus.FAILED, response=response, error_message="returned invalid output contract",
                  request_context_json={"scorecard_batch": {"threat_batch": 0}})
        db.add(job)
        await db.flush()
        db.add(RunJob(run_id=run.id, job_id=job.id, stage=1))
        target = {"provider": "deepseek", "model": "deepseek-v4-flash"}
        saved = await storage.append(db, workflow_id, "attempt", "source", {
            "card": "threats", "settings": {"threat_protocol": 1, "packet_id": research.id, "threat_batches": [assigned]},
            "threat_work": {"phase": "done"},
            "result": {"assessment_version": 3, "threat_counts": {"returned_cells": 0}, "threat_target": target},
        }, revision_id=revision.id)
        saved.row.run_id = run.id
        saved.row.status = "unassessed"
        await storage.append(db, workflow_id, "attempt", f"threats/replay-v4/{saved.id}", {
            "card": "threats", "result": {"threat_counts": {"returned_cells": 0}},
        }, revision_id=revision.id)
        await db.commit()

        actor = SimpleNamespace(id=7)
        replay = await router.recover_pairs(portfolio, saved.id, db, actor)
        repeated = await router.recover_pairs(portfolio, saved.id, db, actor)
        assert replay == repeated and replay["id"] != saved.id
        assert [row["listing"] for row in replay["rows"]] == keys
        assert replay["threat_counts"]["returned_cells"] == 10
        assert replay["threat_counts"]["scored"] == 0
        assert replay["threat_replay"] == {
            "version": threat_replay.VERSION, "source_attempt_id": saved.id, "archived_jobs": 1,
            "provider_calls": 0, "model_cost_usd": 0, "reprojected": True,
        }
        assert job.status == JobStatus.FAILED and job.response == response
        broker.assert_not_called()
        dispatch.assert_not_awaited()
        owned = router.owned
        reads = []

        async def unlocked_read(db, owner, market, kind, record_id, **kwargs):
            reads.append((kind, record_id, kwargs.get("lock", False)))
            assert not kwargs.get("lock"), "Terminal saved replay must use a lock-free read"
            return await owned(db, owner, market, kind, record_id, **kwargs)

        monkeypatch.setattr(router, "owned", unlocked_read)
        reconcile = AsyncMock(side_effect=AssertionError("Terminal replay should not be reconciled"))
        monkeypatch.setattr(threat_workflow, "reconcile", reconcile)
        async with audit_db.sessions() as reader:
            persisted = await router.attempt_result(portfolio, replay["id"], reader, actor)
            assert persisted == replay
            assert persisted["threat_target"] == target
        assert reads == [("attempt", replay["id"], False)]
        reconcile.assert_not_awaited()


@pytest.mark.anyio
async def test_active_threats_read_still_locks_before_reconciliation(audit_db, monkeypatch):
    async with audit_db.sessions() as db:
        revision = await storage.append(db, 7001, "revision", "active", {"manifest": {"stocks": []}})
        active = await storage.append(db, 7001, "attempt", "active", {
            "card": "threats", "threat_work": {"phase": "collecting"}, "result": {"status": "processing"},
        }, revision_id=revision.id)
        await db.commit()
        owned = router.owned
        reads = []

        async def observe_read(db, owner, market, kind, record_id, **kwargs):
            reads.append((kind, record_id, kwargs.get("lock", False)))
            return await owned(db, owner, market, kind, record_id, **kwargs)

        monkeypatch.setattr(router, "owned", observe_read)
        reconcile = AsyncMock(return_value={"status": "processing"})
        monkeypatch.setattr(threat_workflow, "reconcile", reconcile)
        assert (await router.attempt_result("india", active.id, db, SimpleNamespace(id=7)))["status"] == "processing"
        assert reads == [("attempt", active.id, False), ("attempt", active.id, True), ("revision", revision.id, False)]
        reconcile.assert_awaited_once()


@pytest.mark.parametrize(("market", "venue", "size"), [("india", "NSE", 74), ("us", "NASDAQ", 205)])
def test_offline_replay_separates_coverage_recall_and_unmetered_cost(market, venue, size):
    keys = [f"{venue}:S{i:02}" for i in range(size)]
    listing = keys[0]
    bundle = packet(listing, "C6", "C7")
    case = {
        "name": "supplier outage", "split": "holdout",
        "manifest": {"market": market, "as_of": CUTOFF, "stocks": [{"listing": key} for key in keys]},
        "packet": bundle,
        "labels": [
            {"listing": listing, "category": "C7", "status": "material", "critical": True},
            {"listing": listing, "category": "C6", "status": "unknown"},
        ],
        "variants": {
            "deterministic": {"jobs": []},
            "structured": {"jobs": [{"id": 7, "status": "completed", "response": json.dumps({
                "records": [event(listing, "C7"), _inconclusive_fillers(listing, "C6")],
            })}]},
        },
    }
    deterministic, structured = evaluate([case])
    assert deterministic["critical_misses"] == [[case["name"], listing, "C7"]]
    assert deterministic["material_precision"] is None and deterministic["full_recorded_cost_usd"] == 0
    assert structured["critical_misses"] == [] and structured["material_recall"] == 1
    assert structured["full_recorded_cost_usd"] is None and structured["false_clear"] == 0
    assert structured["returned_cells"] == 2 and structured["verified_cells"] == 1 and structured["scored_rows"] == 0
    for result in (deterministic, structured):
        assert result["displayed_rows"] == size and result["row_order_mismatches"] == 0
        assert result["provider_calls_during_replay"] == 0
