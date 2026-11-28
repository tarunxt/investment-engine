from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

import app.models  # Register ORM relationships.
from app.domains.auth.models import ActivityLog, User
from app.domains.bottom_fishing import closing_export, cloud_screen, store


def source(**changes):
    fields = dict(session="2026-11-27", version=7, total=2, query="Current price > 100",
                  latest=False, csv_text='NSE Code,Name\nA,"A, Ltd"\nB,B Ltd')
    return closing_export.Import(**{**fields, **changes})


def test_import_rejects_partial_and_duplicate_rows_and_supports_empty_screens():
    for changes in ({"total": 3}, {"csv_text": "NSE Code,Name\nA,One\na,Two"}, {"csv_text": "Name\nA\nB"}):
        with pytest.raises(ValueError):
            closing_export.parse(source(**changes))
    assert closing_export.parse(source(total=0, csv_text="NSE Code,Name"))["companies"] == {}


@pytest.mark.asyncio
async def test_import_is_idempotent_and_scoped_to_owner_query_quarter_and_close():
    db_engine = create_async_engine("sqlite+aiosqlite://")
    async with db_engine.begin() as conn:
        for table in (User.__table__, ActivityLog.__table__):
            await conn.run_sync(table.create)
    sessions = async_sessionmaker(db_engine, expire_on_commit=False)
    stamp = datetime(2026, 11, 27, 15, 30, tzinfo=cloud_screen.INDIA)
    calendar = {"2026-11-27": stamp.isoformat()}
    settings = {"screen_query": "Current price > 100", "latest_results": False}
    async with sessions() as db:
        owner = SimpleNamespace(id=9)
        row = store.append(db, owner.id, store.CONFIG, settings)
        store.append(db, owner.id, store.LIVE, dict(state=dict(market_as_of=stamp.isoformat()),final_candle_attempt=True))
        await db.commit()
        args = dict(version=row.id)
        result = await store.import_closing_export(source(**args), db, owner)
        assert await store.import_closing_export(source(**args), db, owner) == result
        for changes in ({"query": "Current price > 50"}, {"latest": True}, {"session": "2026-11-26"}):
            with pytest.raises(HTTPException) as failure:
                await store.import_closing_export(source(**args, **changes), db, owner)
            assert failure.value.status_code == 409
        assert (await store.closing_input(db, 9, settings, stamp, calendar))[0] == result["id"]
        for user, cfg, cutoff in [(10, settings, stamp), (9, {**settings, "latest_results":True}, stamp),
                                   (9, settings, stamp.replace(hour=12))]:
            assert await store.closing_input(db, user, cfg, cutoff, calendar) == (0, None)
    await db_engine.dispose()


@pytest.mark.asyncio
async def test_query_uses_native_export_only_at_exact_close_and_keeps_identity_gaps(monkeypatch):
    stamp = datetime(2026, 11, 27, 15, 30, tzinfo=cloud_screen.INDIA)
    cfg = store.Settings(screen_query="Current price > 100").model_dump()
    exp = closing_export.parse(source(total=4, csv_text='NSE Code,Name\nA,A\nB,B\nSME,SME\nMISSING,Missing'))
    cfg["closing_export"] = exp
    master = {key: dict(isin=isin, series=series, name=key) for key, isin, series in [
        ("NSE:A","INE179A01014","EQ"),("BSE:A","INE179A01014","A"),
        ("BSE:B","INE121A01024","A"),("NSE:SME","INE121B01024","SM")]}
    monkeypatch.setattr(cloud_screen, "technical_instruments", AsyncMock(return_value=master))
    prior = {"rows":[dict(exchange="NSE",symbol="A",isin="INE179A01014",columns={"Current price":110})]}
    report, _, _ = await cloud_screen.query_matches(None, None, 1, cfg, stamp, {"2026-11-27":stamp.isoformat()}, prior)
    assert [(r["exchange"],r["symbol"]) for r in report["rows"]] == [("NSE","A"),("BSE","B")]
    assert report["rows"][0]["columns"] == {"Current price":110}
    assert report["closing_export"] == dict(session="2026-11-27",total=4,excluded=["SME"],unresolved=["MISSING"])
    assert not report["complete"] and report["unknown"] == 1
