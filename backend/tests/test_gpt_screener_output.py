import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Response
from sqlalchemy import Column, Integer, JSON, MetaData, Table, insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # Register the application table mappings.
from app.domains.bottom_fishing import gpt_output as api, us_gpt_output as us_api
from app.domains.bottom_fishing.closing_inputs import save_session


@pytest.mark.asyncio
async def test_hourly_archive_waits_for_matching_candle_and_keeps_results_private(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 3, 12, 27, tzinfo=api.INDIA).astimezone(tz)

    async def tickets(day):
        return ["scheduled-1220"]

    async def regular_session(when):
        assert api.scheduled_slot(when)

    async def publisher(db):
        return 1

    async def settings(db, owner, before=None):
        assert owner == 1 and before == api.utc_naive(api.parse_timestamp("202612031220"))
        return 7, {}

    monkeypatch.setattr(api, "datetime", Clock)
    monkeypatch.setattr(api, "authorized_tickets", tickets)
    monkeypatch.setattr(api, "require_regular_session", regular_session)
    monkeypatch.setattr(api, "publisher", publisher)
    monkeypatch.setattr(api.store, "read_settings", settings)

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    metadata = MetaData()
    for name in ("jobs", "users"):
        Table(name, metadata, Column("id", Integer, primary_key=True))
    ledger = api.OutboxMessage.__table__.to_metadata(metadata)
    ledger.c.payload.type = JSON()
    logs = api.ActivityLog.__table__.to_metadata(metadata)

    async def save_scan(db, stamp, *, version=7, owner=1):
        at = api.parse_timestamp(stamp)
        report = dict(source="Cred-X cloud", at=at.isoformat(), minimum=4, universe_size=100, unknown=2,
                      rows=[dict(name="Example Ltd", exchange="NSE", symbol="EXAMPLE", qualified=True,
                                 universe=True, liquidity=True, touches=True, rebound=True,
                                 columns={"Current price": 230.25})])
        payload = dict(version=version, state=dict(original_results=report, market_as_of=at.isoformat(), screen_status="partial"))
        await db.execute(insert(logs).values(user_id=owner, action=api.store.LIVE, details=json.dumps(payload),
                                             created_at=api.utc_naive(at)))
        await db.commit()

    try:
        async with engine.begin() as connection:
            await connection.run_sync(metadata.create_all)
        async with async_sessionmaker(engine)() as db:
            await save_scan(db, "202612031215")
            await save_scan(db, "202612031225", version=6)
            await save_scan(db, "202612031225", owner=2)
            with pytest.raises(HTTPException) as waiting:
                await api.publish("scheduled", "202612031220", Response(), db)
            assert waiting.value.status_code == 503
            with pytest.raises(HTTPException) as unauthorized:
                await api.publish("manual", "202612031227", Response(), db)
            assert unauthorized.value.status_code == 403

            await save_scan(db, "202612031220")
            result = await api.publish("scheduled", "202612031220", Response(), db)
            assert result == await api.receipt("scheduled", "202612031220", Response(), db)
            assert result == await api.publish("scheduled", "202612031220", Response(), db)
            assert result["status"] == "partial"
            assert result["market_as_of"] == "2026-12-03T12:20:00+05:30"
            assert set(result) == {"mode", "requested_at", "published_at", "market_as_of", "status"}

            owner = SimpleNamespace(id=1, email=api.OWNER_EMAIL)
            summaries = await api.list_runs(Response(), db, owner)
            assert len(summaries) == 1
            key = api.publication_id("scheduled", api.parse_timestamp("202612031220"))
            detail = await api.get_run(key, Response(), db, owner)
            assert detail["header"]["qualified"] == 1
            assert detail["rows"][0]["symbol"] == "EXAMPLE"
            assert detail["rows"][0]["flags"] == [True, True, True, True, None]
            with pytest.raises(HTTPException) as other_user:
                await api.get_run(key, Response(), db, SimpleNamespace(id=2, email="another@example.test"))
            assert other_user.value.status_code == 404
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_us_archive_serves_only_pinned_us_closing_editions(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 3, 16, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(us_api, "datetime", Clock)
    day = date(2026, 12, 2)
    closes = dict(us_api.session_schedule(day + timedelta(days=1)))
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine)
    owner = SimpleNamespace(id=1, email=api.OWNER_EMAIL)
    app = FastAPI()
    app.include_router(us_api.router)

    async def database():
        async with sessions() as db:
            yield db

    app.dependency_overrides[us_api.get_async_db] = database
    app.dependency_overrides[us_api.get_current_user] = lambda: owner

    async def save(session, *, rows, rejected, unresolved, minute, kind=us_api.EDITION_KIND):
        close = closes[session]
        finished = close + timedelta(minutes=minute)
        output = {
            "status": "partial" if unresolved else "completed", "market_as_of": close.isoformat(),
            "finished_at": finished.isoformat(), "report": {
                "rows": rows, "query_coverage": {"matched": len(rows), "rejected": rejected,
                "unresolved": unresolved, "accounted": 100, "universe": 100},
            },
        }
        async with sessions.begin() as db:
            return await save_session(db, session, kind, output, finished)

    stock = {"exchange": "NYSE", "symbol": "PM", "name": "Philip Morris",
             "close": 185.55, "drawdown_percent": 14.25, "day_change_percent": 2.5, "prior_average": 184.97}
    try:
        async with engine.begin() as conn:
            await conn.run_sync(us_api.BottomFishingSessionInput.__table__.create)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            path = us_api.router.prefix
            previous = day - timedelta(days=1)
            await save(previous, rows=[], rejected=100, unresolved=0, minute=15)
            india = await save(day, rows=[stock], rejected=99, unresolved=0, minute=15, kind="india-edition-v1")
            future_day = day + timedelta(days=1)
            future = await save(future_day, rows=[stock], rejected=99, unresolved=0, minute=15)
            pending = (await client.get(path)).json()
            assert [(entry["id"], entry["status"]) for entry in pending] == [
                (day.isoformat(), "unavailable"), (previous.isoformat(), "complete"),
            ]
            assert pending[1]["matches"] == 0
            assert (await client.get(f"{path}/{day}", params={"revision": india})).status_code == 404
            assert (await client.get(f"{path}/{future_day}", params={"revision": future})).status_code == 404

            first = await save(day, rows=[stock], rejected=84, unresolved=15, minute=15)
            latest = await save(day, rows=[stock], rejected=90, unresolved=9, minute=20)
            response = await client.get(path)
            assert response.headers["Cache-Control"] == "private, no-store"
            history = response.json()
            assert len(history) == 2 and history[0]["revision"] == latest
            assert history[0]["status"] == "partial" and history[0]["awaiting_evidence"] == 9
            assert history[0]["market_as_of"] == "2026-12-02T16:00:00-05:00"
            detail = await client.get(f"{path}/{day}", params={"revision": first})
            assert detail.json()["header"]["revision"] == first
            assert detail.json()["rows"] == [{"company": "Philip Morris", "exchange": "NYSE", "symbol": "PM",
                                               "price": 185.55, "drawdown": 14.25, "day_change": 2.5,
                                               "prior_average": 184.97}]
            assert (await client.get(f"{path}/{day}", params={"revision": "0" * 64})).status_code == 404
            owner.email = "another@example.test"
            assert (await client.get(path)).status_code == 404
            assert (await client.get(f"{path}/{day}", params={"revision": first})).status_code == 404
    finally:
        await engine.dispose()
