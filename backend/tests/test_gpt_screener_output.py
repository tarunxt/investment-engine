import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import Column, Integer, JSON, MetaData, Table, insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # Register the application table mappings.
from app.domains.bottom_fishing import gpt_output as api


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
