import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.domains.scorecards import router, storage, technical_attempt, technical_recovery
from test_auto_rebalance_audit_durability import anyio_backend, audit_db


USER = SimpleNamespace(id=7, username="fixture")
TARGET = {"provider": "deepseek", "model": "deepseek-v4-flash"}


async def setup_revision(db, portfolio):
    india = portfolio == "india"
    market = "india" if india else "us"
    listing = "NSE:EXAMPLE" if india else "NASDAQ:EXAMPLE"
    workflow_id, sequence = (7001, 42) if india else (7002, 43)
    if not india:
        db.add(storage.Workflow(id=workflow_id, user_id=USER.id, portfolio=portfolio, sequence=sequence, label="US fixture"))
        await db.flush()
    stamp = "2026-11-30T23:00:00+00:00"
    stock = {"listing": listing, "origin": "contender", "units": 0, "settled": 0}
    revision = await storage.append(db, workflow_id, "revision", f"fixture/{market}", {
        "manifest": {"stocks": [stock], "market": market, "as_of": stamp, "owner_id": USER.id}, "digest": market,
    })
    await db.commit()
    ledger = {"version": 3, "listing": listing, "score": 0, "coverage": "Complete", "coverage_pct": 100,
              "input_hash": "market-evidence", "as_of": stamp, "sources": {}, "reason": "", "factors": {}, "readiness": {}}
    packet = {"version": 3, "technical": {listing: ledger}, "listings": {}, "calendars": {}, "notices": []}
    return revision, sequence, packet


@pytest.mark.anyio
@pytest.mark.parametrize(("portfolio", "provided_targets", "evidence_only"), [
    ("india", [], True),
    ("india", [TARGET], False),
    ("indmoney_us", [], False),
    ("indmoney_us", [TARGET], False),
])
async def test_deterministic_table_accepts_zero_targets(audit_db, monkeypatch, portfolio, provided_targets, evidence_only):
    dispatch = AsyncMock()
    monkeypatch.setattr(router.CreateRunUseCase, "execute", dispatch)
    monkeypatch.delenv("CREDX_INDIA_TECHNICAL_STAGE4", raising=False)
    monkeypatch.setenv("CREDX_US_SHARED_SCORECARDS", "technical")
    monkeypatch.setenv("CREDX_US_TECHNICAL_STAGE4", "true")
    async with audit_db.sessions() as db:
        revision, sequence, packet = await setup_revision(db, portfolio)
        monkeypatch.setattr(router, "shared_history", AsyncMock(return_value=packet))
        request = router.Start(request_key="evidence", sequence=sequence, targets=provided_targets,
                               evidence_only=evidence_only, technical_mode="auto")
        queued = await router.start(portfolio, revision.id, "technical", request, db, USER)
        assert queued["run_id"] is None
        assert await router.start(portfolio, revision.id, "technical", request, db, USER) == queued
        result = await router.attempt_result(portfolio, queued["id"], db, USER)
        assert result["status"] == "completed"
        assert result["rows"][0]["score"] == 0
        assert result["technical_counts"]["stage4_scored"] == 1
        assert result["stage4_method"] == "v3"
        assert result["recovery"]["state"] == "completed"
        assert result["attempt_cost_inr"] == 0
        final = await router.finalize(portfolio, revision.id, router.Finalize(
            sequence=sequence, attempts={"technical": result["id"]},
            weights={"technical": 100, "rebalance": 0, "threats": 0, "pairwise": 0},
            formula_version="coverage-adjusted-v1", redistribute_unavailable=True,
        ), db, USER)
        row = final["rows"][0]
        assert row["technical_method"] == "v3"
        assert row["scores"]["technical"] == row["score_details"]["technical"]["used"] == 0
        dispatch.assert_not_awaited()


@pytest.mark.anyio
async def test_provider_failure_leaves_previous_committed_rows(audit_db, monkeypatch):
    async with audit_db.sessions() as db:
        revision, sequence, packet = await setup_revision(db, "india")
        monkeypatch.delenv("CREDX_TECHNICAL_COMPACT_LEGACY", raising=False)
        monkeypatch.setattr(router, "shared_history", AsyncMock(return_value=packet))

        async def fail_dispatch(_self, cmd):
            assert "[TECHNICAL_V3]" in cmd.prompt
            assert "technical_v3" in cmd.scorecard_batches[0]["scorecard_batch"]
            async with audit_db.sessions() as other:
                child = await storage.lookup(other, USER.id, "india", "attempt", cmd.scorecard_attempt_id)
                root = await storage.lookup(other, USER.id, "india", "attempt", child.data["technical_evidence_id"])
                assert root.result_json["rows"][0]["score"] == 0
                assert root.result_json["commentary_status"] == "pending"
            raise RuntimeError("transport failure")

        monkeypatch.setattr(router.CreateRunUseCase, "execute", fail_dispatch)
        # The mocked Redis object only needs safe cleanup in this route.
        monkeypatch.setattr(router, "_get_redis", lambda: SimpleNamespace(aclose=AsyncMock()))
        request = router.Start(request_key="dispatch-failure", sequence=sequence, targets=[TARGET], technical_mode="commentary")
        queued = await router.start("india", revision.id, "technical", request, db, USER)
        assert queued["run_id"] is None
        assert await router.start("india", revision.id, "technical", request, db, USER) == queued
        saved = await router.attempt_result("india", queued["id"], db, USER)
        assert saved["rows"][0]["score"] == 0
        assert saved["commentary_status"] == "unavailable"


@pytest.mark.anyio
async def test_duplicate_and_interrupted_collection_keep_recoverable_shell(audit_db, monkeypatch):
    started, blocked = asyncio.Event(), asyncio.Event()

    async def stalled(*_):
        started.set()
        await blocked.wait()

    source = AsyncMock(side_effect=stalled)
    monkeypatch.setattr(router, "shared_history", source)
    async with audit_db.sessions() as db:
        revision, sequence, packet = await setup_revision(db, "india")
        request = router.Start(request_key="interrupted", sequence=sequence, evidence_only=True)
        original = asyncio.create_task(router.start("india", revision.id, "technical", request, db, USER))
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            async with audit_db.sessions() as other:
                duplicate = await router.start("india", revision.id, "technical", request, other, USER)
                pending = await router.attempt_result("india", duplicate["id"], other, USER)
                assert pending["status"] == "processing"
                assert pending["rows"][0]["coverage"] == "Insufficient data"
                assert pending["recovery"]["state"] == "scheduled"
        finally:
            original.cancel()
            with pytest.raises(asyncio.CancelledError):
                await original
        source.assert_awaited_once()
        monkeypatch.setattr(technical_recovery, "collect", AsyncMock(return_value=packet))
        result = await router.recover_pairs("india", duplicate["id"], db, USER)
        assert result["id"] != duplicate["id"]
        assert result["scored"] == 1
        assert result["recovery"]["state"] == "completed"


def test_commentary_budget_prioritizes_incomplete_then_conflicting_evidence():
    rows = {str(i): {"coverage": "Complete", "factors": {}} for i in range(20)}
    rows["18"]["factors"] = {"a": {"points": 2}, "b": {"points": -3}}
    rows["19"]["coverage"] = "Provisional"
    candidates = technical_attempt.commentary_candidates(rows, rows)
    assert len(candidates) == 12
    assert {"18", "19"}.issubset(candidates)
