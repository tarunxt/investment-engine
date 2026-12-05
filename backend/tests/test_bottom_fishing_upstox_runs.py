import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from app.core.recovery import RecoveryMiddleware
from app.domains.auth.models import User
from app.domains.bottom_fishing import store, upstox_routes, upstox_runs, upstox_screen
from test_auto_rebalance_audit_durability import anyio_backend, audit_db


@pytest.mark.anyio
async def test_owner_route_reuses_active_job_and_worker_fences_stale_delivery(audit_db, monkeypatch):
    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    monkeypatch.setattr(upstox_runs, "OWNER_EMAIL", "owner@example.test")
    monkeypatch.setattr(upstox_runs.private_india, "configured_for", lambda owner: owner == 7)
    app = FastAPI()
    app.add_middleware(RecoveryMiddleware)
    app.include_router(upstox_routes.router)
    app.state.upstox_screen_wake = asyncio.Event()
    actor = SimpleNamespace(id=7, email="owner@example.test", is_active=True)

    async def db():
        async with audit_db.sessions() as session:
            yield session

    app.dependency_overrides[upstox_routes.get_current_user] = lambda: actor
    app.dependency_overrides[upstox_routes.get_async_db] = db
    report = {"as_of": "2026-12-03T10:00:00+00:00", "universe": 3, "matched": 0, "rejected": 2,
              "unresolved": 1, "evidence_gaps": {"ROCE": 1}, "rows": []}
    started, resume = asyncio.Event(), asyncio.Event()

    async def scan_with_pause(*args, **kwargs):
        started.set()
        await resume.wait()
        return report

    scan = AsyncMock(side_effect=scan_with_pause)
    monkeypatch.setattr(upstox_screen, "scan", scan)
    endpoint = upstox_routes.router.prefix

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post(f"{endpoint}/orders")).status_code == 503
        assert (await client.get(endpoint)).json()["status"] == "idle"
        assert (await client.post(endpoint, json={"codes": ["not a code"]})).status_code == 422
        first = await client.post(endpoint, json={"codes": ["test", "543363"]})
        saved = first.json()
        assert first.status_code == 202 and saved["status"] == "queued"
        history = await client.get(f"{endpoint}/history")
        assert [item["id"] for item in history.json()["items"]] == [saved["id"]]
        assert history.headers["Cache-Control"] == "private, no-store"
        assert saved["codes"] == ["TEST", "543363"]
        assert app.state.upstox_screen_wake.is_set()
        assert (await client.post(endpoint)).json()["id"] == saved["id"]
        scan.assert_not_awaited()

        worker = asyncio.create_task(upstox_runs.serve(audit_db.sessions, app.state.upstox_screen_wake))
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            assert (await client.get(endpoint)).json()["status"] == "running"
            await upstox_runs.dispatch(audit_db.sessions, 7, saved["id"])
            await upstox_runs.execute(audit_db.sessions, 7, saved["id"], "stale")
            resume.set()
            async with asyncio.timeout(3):
                while (await client.get(endpoint)).json()["status"] == "running":
                    await asyncio.sleep(0.01)
        finally:
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker
        scan.assert_awaited_once()
        assert scan.call_args.kwargs["query_text"] == store.DEFAULT_SCREEN_QUERY
        assert scan.call_args.kwargs["codes"] == ["TEST", "543363"]
        done = await client.get(endpoint)
        assert done.headers["cache-control"] == "private, no-store"
        assert done.json()["status"] == "partial" and done.json()["report"] == report
        assert "lease" not in done.json()

        second = (await client.post(endpoint)).json()
        assert second["id"] > saved["id"] and second["status"] == "queued"
        assert "codes" not in second
        actor.id, actor.email = 8, "other@example.test"
        assert (await client.get(endpoint)).json()["status"] == "unavailable"
        assert (await client.post(endpoint)).json()["status"] == "unavailable"


@pytest.mark.anyio
async def test_worker_rechecks_owner_and_sweep_bounds_redelivery(audit_db, monkeypatch):
    monkeypatch.setattr(upstox_runs, "OWNER_EMAIL", "owner@example.test")
    monkeypatch.setattr(upstox_runs.private_india, "configured_for", lambda owner: owner == 7)
    scan = AsyncMock(side_effect=AssertionError("Do not call provider for a disabled owner"))
    monkeypatch.setattr(upstox_screen, "scan", scan)
    async with audit_db.sessions.begin() as db:
        user = await db.get(User, 7)
        user.is_active = False
        row = store.append(db, 7, upstox_runs.JOB, {"status": "queued", "lease": "current",
                                                 "lease_until": time.time() + 20})
        await db.flush()
        run_id = row.id
    await upstox_runs.execute(audit_db.sessions, 7, run_id, "current")
    async with audit_db.sessions.begin() as db:
        row = await upstox_runs.locked(db, 7, run_id)
        assert json.loads(row.details)["status"] == "unavailable"
        upstox_runs.save(row, {"status": "running", "lease_until": 0, "dispatches": upstox_runs.MAX_DISPATCHES})
    await upstox_runs.dispatch(audit_db.sessions, 7, run_id)
    async with audit_db.sessions() as db:
        assert upstox_runs.public(await upstox_runs.latest(db, 7))["status"] == "failed"
    scan.assert_not_awaited()
