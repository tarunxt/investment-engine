"""Verify the private watchlist through HTTP and the closing worker, with no sockets."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.domains.auth.models import ActivityLog, UserRole
from app.domains.bottom_fishing import bulk_screen_routes as routes, private_screen
from app.domains.scorecards import screener_inputs, workflow_screeners
from test_auto_rebalance_audit_durability import anyio_backend, audit_db


OWNER = SimpleNamespace(id=7, email=private_screen.OWNER_EMAIL, is_active=True, role=UserRole.USER)
OTHER_ADMIN = SimpleNamespace(id=8, email="other@example.test", is_active=True, role=UserRole.ADMIN)
INDIA = "/runs/scorecards/india/screeners/bottom-bulk"
US = "/runs/scorecards/indmoney_us/screeners/bottom-bulk"
CLOSE = datetime(2026, 12, 2, 21, tzinfo=timezone.utc)
INDIA_CLOSE = datetime(2026, 12, 2, 10, 5, tzinfo=timezone.utc)


@pytest.fixture
def private_app(audit_db, monkeypatch):
    monkeypatch.delenv("BOTTOM_FISHING_BULK_ROOT", raising=False)
    for collector in private_screen.MARKETS.values():
        monkeypatch.setattr(collector, "configured_for", lambda owner: owner == OWNER.id)
        monkeypatch.setattr(collector, "evaluate", AsyncMock(side_effect=AssertionError("provider call not configured for this test")))
    monkeypatch.setattr(private_screen.private_us, "available_symbols", lambda owner: [])
    clock = SimpleNamespace(now=CLOSE + timedelta(minutes=21))
    monkeypatch.setattr(private_screen, "now_utc", lambda: clock.now)
    app = FastAPI()
    app.include_router(routes.router)
    actor = SimpleNamespace(user=OWNER)

    async def db():
        async with audit_db.sessions() as session:
            yield session

    app.dependency_overrides[routes.get_current_user] = lambda: actor.user
    app.dependency_overrides[routes.get_async_db] = db
    app.state.private_bfs_wake = asyncio.Event()
    return SimpleNamespace(app=app, actor=actor, clock=clock)


@pytest.fixture
async def client(private_app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=private_app.app), base_url="http://test") as test_client:
        yield test_client


def report(size, *, unresolved=0, rows=()):
    return dict(complete=unresolved == 0, rows=list(rows), source="Test closing prices", query_coverage={
        "universe": size, "unresolved": unresolved, "matched": len(rows), "rejected": size - unresolved - len(rows),
        "accounted": size - unresolved,
    })


@pytest.mark.anyio
async def test_exact_owner_only_watchlist_with_no_provider_call_for_other_accounts(client, private_app):
    result = await client.get(f"{US}/result")
    assert result.status_code == 200 and result.headers["cache-control"] == "private, no-store"
    assert result.json()["private"]["symbols"] == []
    for actor in (OTHER_ADMIN, SimpleNamespace(**{**vars(OWNER), "email": OWNER.email.upper()}),
                  SimpleNamespace(**{**vars(OWNER), "is_active": False})):
        private_app.actor.user = actor
        assert "private" not in (await client.get(f"{US}/result")).json()
        assert "private" not in (await client.post(f"{US}/run")).json()
        assert (await client.put(f"{US}/watchlist", json={"symbols": ["NASDAQ:AAA"]})).status_code == 404
    for collector in private_screen.MARKETS.values():
        collector.evaluate.assert_not_awaited()


@pytest.mark.anyio
async def test_owner_receipts_are_market_bound_and_excluded_from_og(client, audit_db, private_app, monkeypatch):
    monkeypatch.setattr(private_screen.private_india, "evaluate", AsyncMock(return_value=report(1)))
    monkeypatch.setattr(private_screen.private_us, "evaluate", AsyncMock(return_value=report(1)))
    for path, market, symbol in ((INDIA, "india", "nse:EXAMPLE"), (US, "us", "NASDAQ:EXAMPLE")):
        edited = await client.put(f"{path}/watchlist", json={"symbols": [symbol]})
        assert edited.status_code == 200 and private_app.app.state.private_bfs_wake.is_set()
        await private_screen.work(audit_db.sessions, OWNER.id, market, private_app.clock.now)
    india_history = await client.get(f"{INDIA}/history")
    us_history = await client.get(f"{US}/history")
    assert india_history.headers["cache-control"] == us_history.headers["cache-control"] == "private, no-store"
    india_receipt, = india_history.json()["items"]
    us_receipt, = us_history.json()["items"]
    assert india_receipt["total"] == us_receipt["total"] == 0
    assert (await client.get(f"{INDIA}/result", params={"record": us_receipt["id"]})).status_code == 404
    assert (await client.get(f"{US}/result", params={"record": india_receipt["id"]})).status_code == 404
    assert (await client.get(f"{INDIA}/result", params={"record": india_receipt["id"], "sequence": 42})).status_code == 404

    async with audit_db.sessions.begin() as db:
        db.add(ActivityLog(user_id=OWNER.id, resource_id=7001, resource_type=routes.bulk_screen.SOURCE_ID,
                           action=routes.FINISHED, details=json.dumps({"status": "completed", "report": {"total": 99}})))
    og = (await client.get(f"{INDIA}/result", params={"sequence": 42})).json()
    assert "private" not in og and og["report"]["total"] == 99
    async with audit_db.sessions() as db:
        assert not await screener_inputs.history(db, OWNER.id, routes.bulk_screen.SOURCE_ID, [india_receipt["id"]])
        assert (await workflow_screeners.outputs(db, OWNER.id, 7001))[routes.bulk_screen.SOURCE_ID]["id"] == og["id"]

    private_app.actor.user = OTHER_ADMIN
    assert (await client.get(f"{INDIA}/history")).json()["items"] == []
    assert (await client.get(f"{INDIA}/result", params={"record": india_receipt["id"]})).status_code == 404
    assert (await client.get(f"{US}/result", params={"record": us_receipt["id"]})).status_code == 404


@pytest.mark.anyio
async def test_pending_close_then_verified_zero_reuses_same_receipt_and_becomes_dated_fallback(
    client, audit_db, private_app, monkeypatch,
):
    provider = AsyncMock(side_effect=[report(2), report(2, unresolved=1, rows=[{"exchange": "NASDAQ", "symbol": "AAA"}])])
    monkeypatch.setattr(private_screen.private_us, "evaluate", provider)
    private_app.clock.now = CLOSE + timedelta(minutes=19)
    edited = await client.put(f"{US}/watchlist", json={"symbols": ["nasdaq:bbb", "nasdaq:aaa"]})
    assert edited.json()["private"]["symbols"] == ["NASDAQ:AAA", "NASDAQ:BBB"]
    assert edited.json()["market_as_of"] and not edited.json()["private"]["can_run"]
    assert (await client.post(f"{US}/run")).json()["status"] == "awaiting_data"
    await private_screen.work(audit_db.sessions, OWNER.id, "us", private_app.clock.now)
    provider.assert_not_awaited()

    private_app.clock.now = CLOSE + timedelta(minutes=21)
    queued = (await client.post(f"{US}/run")).json()
    assert queued["status"] == "queued"
    assert (await client.post(f"{US}/run")).json()["id"] == queued["id"]
    await private_screen.work(audit_db.sessions, OWNER.id, "us", private_app.clock.now)
    provider.assert_awaited_once_with(audit_db.sessions, OWNER.id, CLOSE, ["NASDAQ:AAA", "NASDAQ:BBB"])
    complete = (await client.get(f"{US}/result")).json()
    assert complete["id"] == queued["id"] and complete["status"] == "completed"
    assert complete["report"]["total"] == 0 and complete["report"]["edition"]["ready"]
    await private_screen.work(audit_db.sessions, OWNER.id, "us", private_app.clock.now)
    assert provider.await_count == 1

    private_app.clock.now += timedelta(days=1)
    await private_screen.work(audit_db.sessions, OWNER.id, "us", private_app.clock.now)
    partial = (await client.get(f"{US}/result")).json()
    assert provider.await_count == 2 and partial["status"] == "partial"
    assert partial["report"]["total"] is None and partial["report"]["rows"] == []
    assert not partial["report"]["edition"]["ready"]
    fallback = partial["report"]["last_verified"]
    assert fallback["market_as_of"] == complete["market_as_of"] and fallback["total"] == 0


@pytest.mark.anyio
async def test_running_receipt_preserves_frozen_list_when_owner_edits_watchlist(client, audit_db, private_app, monkeypatch):
    provider_started = asyncio.Event()
    edited = asyncio.Event()

    async def verify(sessions, owner, close, symbols):
        assert (owner, close, symbols) == (OWNER.id, INDIA_CLOSE, ["NSE:AAA"])
        provider_started.set()
        await edited.wait()
        return report(1, rows=[{"exchange": "NSE", "symbol": "AAA", "close": 100, "provider_payload": "discard"}])

    monkeypatch.setattr(private_screen.private_india, "evaluate", verify)
    bad = await client.put(f"{INDIA}/watchlist", json={"symbols": ["aaa", "NSE:AAA"]})
    assert bad.status_code == 422
    await client.put(f"{INDIA}/watchlist", json={"symbols": ["NSE:AAA"]})
    task = asyncio.create_task(private_screen.work(audit_db.sessions, OWNER.id, "india", private_app.clock.now))
    try:
        await asyncio.wait_for(provider_started.wait(), timeout=4)
        await client.put(f"{INDIA}/watchlist", json={"symbols": ["BSE:BBB"]})
    finally:
        edited.set()
        await task
    current = (await client.get(f"{INDIA}/result")).json()
    assert current["private"]["symbols"] == ["BSE:BBB"] and current["status"] == "awaiting_data"
    assert "report" not in current
    async with audit_db.sessions() as db:
        row = await db.scalar(select(ActivityLog).where(ActivityLog.user_id == OWNER.id, ActivityLog.action == private_screen.JOB))
    frozen = (await client.get(f"{INDIA}/result", params={"record": row.id})).json()
    assert frozen["private"]["symbols"] == ["NSE:AAA"]
    assert frozen["report"]["rows"] == [{"exchange": "NSE", "symbol": "AAA", "qualified": True}]
