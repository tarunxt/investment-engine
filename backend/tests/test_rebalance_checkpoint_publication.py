from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.domains.auth.models import User
from app.domains.runs.models import AutoRebalanceWorkflow
from app.domains.scorecards import rebalance_output, rebalance_progress, router, storage
from test_auto_rebalance_audit_durability import anyio_backend, audit_db


AS_OF = "2026-08-14T12:00:00+00:00"


async def source(db, portfolio):
    market, venue = ("india", "NSE") if portfolio == "india" else ("us", "NASDAQ")
    workflow_id = 7001 if market == "india" else 7002
    if market == "us":
        db.add(AutoRebalanceWorkflow(id=workflow_id, user_id=7, portfolio=portfolio, sequence=42, label="US Run #42"))
        await db.flush()
    stocks = [{"listing": f"{venue}:{symbol}", "units": 0, "settled": 0} for symbol in ("A", "B")]
    manifest = {"market": market, "as_of": AS_OF, "stocks": stocks, "swing_job_ids": [], "screener_runs": {},
                "snapshot_id": None, "snapshot_at": AS_OF}
    return await storage.append(db, workflow_id, "revision", "source", {"manifest": manifest, "digest": "source-hash"})


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
async def test_pending_rebalance_is_reconciled_by_exact_workflow_revision(audit_db, portfolio):
    weights = {"technical": 40, "rebalance": 60, "pairwise": 0, "threats": 0}
    async with audit_db.sessions() as db:
        user = await db.get(User, 7)
        revision = await source(db, portfolio)
        workflow = revision.row.workflow_id
        rows = [{"listing": stock["listing"], "score": 60, "coverage": "Complete"} for stock in revision.manifest["stocks"]]
        technical = await storage.append(db, workflow, "attempt", "technical", {
            "card": "technical", "result": {"rows": rows},
        }, revision_id=revision.id)
        technical.row.status = "completed"
        request = router.Finalize(sequence=42, weights=weights, attempts={"technical": technical.id},
                                  pending_cards=["rebalance"], redistribute_unavailable=True)
        prior = await router.finalize(portfolio, revision.id, request, db, user)
        ignored = await storage.append(db, workflow, "attempt", "other-revision", {
            "card": "rebalance", "result": {"rows": rows, "scored": 2, "rebalance_version": 2},
        }, revision_id=revision.id + 300)
        ignored.row.status = "completed"
        assert prior["pending_cards"] == ["rebalance"]
        assert await rebalance_progress.reconcile_pending_final(db, user, portfolio, workflow, revision.id) is None
        rebalance = await storage.append(db, workflow, "attempt", "rebalance", {
            "card": "rebalance", "result": {"rows": rows, "scored": 2, "rebalance_version": 2},
        }, revision_id=revision.id)
        rebalance.row.status = "partial"
        await db.flush()
        final = await rebalance_progress.reconcile_pending_final(db, user, portfolio, workflow, revision.id)
        await db.commit()
        assert final["id"] != prior["id"]
        assert final["attempts"] == {"technical": technical.id, "rebalance": rebalance.id}
        assert final["pending_cards"] == []
        saved = await storage.lookup(db, user.id, portfolio, "final", prior["id"])
        assert saved.result_json["pending_cards"] == ["rebalance"]
        assert (await router.finalize(portfolio, revision.id, request, db, user))["id"] == final["id"]
        assert await rebalance_progress.reconcile_pending_final(db, user, portfolio, workflow, revision.id) is None
        explicit = request.model_copy(update={"pending_cards": []})
        assert (await router.finalize(portfolio, revision.id, explicit, db, user))["attempts"] == {"technical": technical.id}


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
async def test_active_coverage_and_failed_checkpoint_recovery(audit_db, monkeypatch, portfolio):
    async with audit_db.sessions() as db:
        user = await db.get(User, 7)
        revision = await source(db, portfolio)
        first, second = [stock["listing"] for stock in revision.manifest["stocks"]]
        document = await storage.append(db, revision.row.workflow_id, "attempt", "rebalance", {
            "card": "rebalance", "settings": {"rebalance_protocol": 2, "shared_scorecard": portfolio == "indmoney_us"},
        }, revision_id=revision.id)
        await db.commit()
        packet = {"units": 0, "settled": 0, "price": 100, "allowed": {f: [f] for f in rebalance_output.FACTORS},
                  "refs": {f: {"url": "https://example.test/fact", "as_of": AS_OF} for f in rebalance_output.FACTORS}}
        research = {"version": 4, "readiness_version": 1, "packets": {first: packet, second: packet}}
        record = {"action": "Hold", **{f: {"score": 0, "why": "Neutral", "ref": f} for f in rebalance_output.FACTORS}}
        job = SimpleNamespace(id=11, status="processing", model="fixture", error_message=None,
                              runtime_metadata_json={"rebalance_records": {"rows": {first: record}}})
        monkeypatch.setattr(router, "observations", AsyncMock(return_value=[(job, 0, [first, second], [], research)]))

        active = await router.attempt_result(portfolio, document.id, db, user)
        assert active["status"] == "processing" and active["scored"] == 1
        assert [row["listing"] for row in active["rows"]] == [first, second]
        assert active["rebalance_audit"]["coverage"]["unassessed"] == 1
        assert not active["errors"]
        assert document.result_json is None

        job.status = "failed"
        final = await router.attempt_result(portfolio, document.id, db, user)
        assert final["status"] == "partial" and final["scored"] == 1
        assert final["errors"][0]["job_id"] == job.id
        assert (await db.scalar(select(storage.Stage).where(storage.Stage.id == document.id))).status == "partial"
