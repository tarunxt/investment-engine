import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.domains.auth.models import ActivityLog
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.scorecards import bottom_us, screener_runs, storage, us_bfs
from test_auto_rebalance_audit_durability import audit_db, anyio_backend


CUTOFF = "2026-11-25T16:00:00-05:00"
OWNER = SimpleNamespace(id=7)


def match(symbol, cik):
    return {"exchange": "NASDAQ", "symbol": symbol, "name": f"Company {symbol}", "identity": {
        "instrument": f"NASDAQ:{symbol}", "symbol": symbol, "listing_mic": "XNAS",
        "security_id": f"SEC:{cik}:{symbol}", "share_class": symbol,
    }}


def screen_record(*stocks, **report):
    return ActivityLog(user_id=OWNER.id, action=screener_runs.FINISHED, resource_type="us-bottom", details=json.dumps({
        "status": "completed", "market_as_of": CUTOFF, "report": {"rows": list(stocks), **report},
    }))


def request():
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(us_bfs_wake=asyncio.Event(), screener_wake=asyncio.Event())))


@pytest.fixture
async def paper_db(audit_db):
    async with audit_db.engine.begin() as connection:
        await connection.run_sync(IndMoneyUsPortfolioSnapshot.__table__.create)
    async with audit_db.sessions() as db:
        stamp = datetime.fromisoformat(CUTOFF)
        db.add(IndMoneyUsPortfolioSnapshot(id=10, user_id=OWNER.id, captured_at=stamp, snapshot_date=stamp.date(),
                                          raw_text="fixture", holdings_count=2))
        await db.commit()
    return audit_db


def test_stage_two_identity_and_row_coverage():
    stocks = [match("TEST", 1), match("TEST", 1), {"exchange": "US", "symbol": "UNKNOWN"}, match("DUP", 2), match("DUP", 3)]
    candidates = us_bfs.candidates({"rows": stocks})
    assert [row["listing"] for row in candidates] == ["NASDAQ:TEST", "unresolved:3", "NASDAQ:DUP"]
    assert bottom_us.expected_issuer_ids(candidates) == {"NASDAQ:TEST": 1}
    assert all("unresolved" in row for row in candidates[1:])


def test_paper_preview_requires_a_verified_entry_and_limits_whole_share_risk():
    rows = [{"listing": "NASDAQ:A", "score": 90, "entry_state": "qualified",
             "evidence": {"score_close": 20, "stop": 19.8, "target": 22}},
            {"listing": "NASDAQ:B", "score": 89, "entry_state": "qualified",
             "evidence": {"score_close": 20, "stop": 17, "target": 22}},
            {"listing": "NASDAQ:C", "score": None, "entry_state": "ineligible", "output": {"Reason": "Missing evidence"}},
            {"listing": "NASDAQ:D", "score": 80, "entry_state": "qualified", "evidence": {"score_close": 20}}]
    decisions, summary = us_bfs.paper_preview(rows, 1000, 100)
    assert [row["quantity"] for row in decisions] == [4, 0, 0, 0]
    assert decisions[1]["decision"] == "Net reward/risk below 2"
    assert decisions[2]["decision"] == "Missing verified paper entry or risk levels"
    assert decisions[3]["decision"] == "Missing evidence"
    assert summary["entries"] == 1
    assert summary["remaining_cash_usd"] == pytest.approx(919.84)
    assert summary["planned_risk_usd"] == pytest.approx(1.1184)


@pytest.mark.anyio
async def test_standalone_screen_start_is_independent_of_og_membership(audit_db):
    async with audit_db.sessions() as db:
        req = request()
        first = await us_bfs.start_screen(req, db, OWNER)
        second = await us_bfs.start_screen(req, db, OWNER)
        assert first["status"] == "queued" and first["id"] == second["id"]
        assert req.app.state.screener_wake.is_set()


@pytest.mark.anyio
async def test_paper_receipt_matches_screen_and_can_recover_missing_rows(paper_db, monkeypatch):
    compute = AsyncMock(side_effect=[
        ([bottom_us.row("NASDAQ:A", "scored", "Qualified", 85, evidence={"score_close": 20, "stop": 19.8, "target": 22})], CUTOFF),
        ([bottom_us.row("NASDAQ:B", "no_setup", "No qualifying setup")], CUTOFF),
    ])
    monkeypatch.setattr(bottom_us, "evaluate_shared", compute)
    async with paper_db.sessions() as db:
        source = screen_record(match("A", 1), match("B", 2))
        db.add(source)
        await db.commit()
        run = us_bfs.Launch(screen_record=source.id)
        req = request()
        pending = await us_bfs.launch(run, req, db, OWNER)
        assert pending["input_count"] == pending["assessment"]["pending"] == 2
        assert pending["portfolio"]["id"] == 10 and pending["portfolio"]["holdings_count"] == 2
        assert req.app.state.us_bfs_wake.is_set()
        assert (await us_bfs.launch(run, req, db, OWNER))["id"] == pending["id"]
        with pytest.raises(HTTPException, match="unavailable"):
            await us_bfs.saved_output(pending["id"], db, SimpleNamespace(id=8))
    await us_bfs.finish(paper_db.sessions, *await us_bfs.claim(paper_db.sessions))
    async with paper_db.sessions() as db:
        first = await us_bfs.saved_output(pending["id"], db, OWNER)
        assert first["status"] == "partial" and [row["listing"] for row in first["rows"]] == ["NASDAQ:A", "NASDAQ:B"]
        assert first["as_of"] == CUTOFF and first["screen"]["id"] == run.screen_record
        assert first["paper_state"]["entries"] == 1 and len(first["paper_rows"]) == 2
        retry = await us_bfs.launch(run, req, db, OWNER)
        assert retry["id"] != first["id"] and retry["assessment"]["scored"] == 1
    await us_bfs.finish(paper_db.sessions, *await us_bfs.claim(paper_db.sessions))
    async with paper_db.sessions() as db:
        second = await us_bfs.saved_output(retry["id"], db, OWNER)
        assert second["status"] == "completed" and second["assessment"]["no_setup"] == 1
        assert second["rows"][0] == first["rows"][0]
        assert (await us_bfs.launch(run, req, db, OWNER))["id"] == second["id"]
        assert (await us_bfs.saved_output(first["id"], db, OWNER))["status"] == "partial"
    assert [stock["listing"] for stock in compute.await_args.args[0]] == ["NASDAQ:B"]


@pytest.mark.anyio
async def test_expired_claim_restarts_without_late_write_or_lost_rows(paper_db, monkeypatch):
    monkeypatch.setattr(bottom_us, "evaluate_shared", AsyncMock(side_effect=TimeoutError))
    async with paper_db.sessions() as db:
        source = screen_record(match("A", 1))
        db.add(source)
        await db.commit()
        run = await us_bfs.launch(us_bfs.Launch(screen_record=source.id), request(), db, OWNER)
    old_claim = await us_bfs.claim(paper_db.sessions)
    monkeypatch.setattr(us_bfs, "now", lambda: datetime.now(timezone.utc) + timedelta(minutes=6))
    new_claim = await us_bfs.claim(paper_db.sessions)
    assert new_claim[0] == old_claim[0] and new_claim[2]["token"] != old_claim[2]["token"]
    await us_bfs.finish(paper_db.sessions, *old_claim)
    async with paper_db.sessions() as db:
        assert (await us_bfs.saved_output(run["id"], db, OWNER))["status"] == "running"
    await us_bfs.finish(paper_db.sessions, *new_claim)
    async with paper_db.sessions() as db:
        result = await us_bfs.saved_output(run["id"], db, OWNER)
    assert result["status"] == "failed" and result["input_count"] == len(result["rows"]) == 1
    assert result["rows"][0]["setup_state"] == "failed" and result["paper_rows"][0]["quantity"] == 0


@pytest.mark.anyio
async def test_stale_screen_is_never_used_and_og_links_pin_the_exact_receipt(audit_db):
    async with audit_db.sessions() as db:
        workflow = await db.get(storage.Workflow, 7001)
        workflow.portfolio = "indmoney_us"
        screen = screen_record(match("A", 1), stale=True)
        screen.resource_type, screen.resource_id = "bottom", workflow.id
        db.add(screen)
        await db.flush()
        pinned = await storage.append(db, workflow.id, "revision", "bfs-source", {"digest": "a", "manifest": {
            "screener_runs": {f"bottom:{screen.id}": {}},
        }})
        descendant = await storage.append(db, workflow.id, "attempt", "bfs-output", {"card": "bottom", "result": {"rows": []}}, revision_id=pinned.id)
        descendant.row.status = "completed"
        other = await storage.append(db, workflow.id, "revision", "other-source", {"digest": "b", "manifest": {"screener_runs": {}}})
        not_related = await storage.append(db, workflow.id, "attempt", "other-output", {"card": "bottom"}, revision_id=other.id)
        not_related.row.status = "completed"
        await db.commit()
        result = await us_bfs.screen_output(screen.id, db, OWNER)
        assert result["og_attempt"] == descendant.id and result["screen"]["sequence"] == workflow.sequence
        with pytest.raises(HTTPException, match="Choose a saved screen"):
            await us_bfs.launch(us_bfs.Launch(screen_record=screen.id), request(), db, OWNER)
