import io
import json
import zipfile
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fakeredis.aioredis import FakeRedis
from sqlalchemy import delete, select

from app.domains.auth.models import ActivityLog, User
from app.domains.bottom_fishing import closing_edition as edition, cloud_screen, market, store, worker
from app.domains.bottom_fishing.actionables import screen_review_only
from app.domains.bottom_fishing.closing_inputs import ClosingInputs, archive_revisions, get_session
from app.domains.scorecards import market_archive
from app.domains.scorecards.market_archive_models import MarketDailyBar
from test_auto_rebalance_audit_durability import anyio_backend, audit_db

STAMP = datetime.fromisoformat("2026-11-26T15:30:00+05:30")
PREVIOUS = STAMP - timedelta(days=1)
CALENDAR = {stamp.date().isoformat(): stamp.isoformat() for stamp in (PREVIOUS, STAMP)}
MASTER = {
    "NSE:A": {"isin": "INE179A01014", "series": "EQ", "name": "A"},
    "NSE:B": {"isin": "INE018A01030", "series": "EQ", "name": "B"},
}
IDENTITIES = {key: record["isin"] for key, record in MASTER.items()}


def exchange_zip(price=110, *, high=150, truncated=False, comment=b""):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.comment = comment
        lines = ["TradDt,SctySrs,TckrSymb,ISIN,OpnPric,HghPric,LwPric,ClsPric,PrvsClsgPric,TtlTradgVol"]
        for listing, isin in IDENTITIES.items():
            symbol = listing.split(":")[1]
            if truncated and symbol == "B":
                continue
            close = price if symbol == "A" else 70
            lines.append(f"{STAMP.date()},EQ,{symbol},{isin},75,{high},50,{close},70,1000")
        archive.writestr("close.csv", "\n".join(lines))
    return data.getvalue()


@pytest.fixture
async def archive_db(audit_db):
    async with audit_db.engine.begin() as connection:
        await connection.run_sync(MarketDailyBar.__table__.create)
    return audit_db


@pytest.mark.anyio
async def test_recheck_throttles_repack_and_ignores_incomplete_archive(archive_db, monkeypatch):
    exchange = AsyncMock(side_effect=[exchange_zip(), exchange_zip(comment=b"repacked"),
                                      exchange_zip(truncated=True), exchange_zip(high=170), exchange_zip()])
    monkeypatch.setattr(market, "archive_download", exchange)
    inputs = ClosingInputs(archive_db.sessions, STAMP, CALENDAR)
    async with FakeRedis(decode_responses=True) as cache:
        assert await inputs.venue(None, "NSE", IDENTITIES)
        async with archive_db.sessions() as db:
            first = await get_session(db, STAMP.date(), "close:NSE")
            assert first.payload["bar_rows"] == 2
            original = await market_archive.read_bars(
                db, "india", IDENTITIES, CALENDAR, market_archive.utc_stamp(first.observed_at),
            )
        assert original["NSE:A"][STAMP.date().isoformat()]["high"] == 150
        assert not await inputs.revalidate(None, cache, "NSE", IDENTITIES)
        assert not await inputs.revalidate(None, cache, "NSE", IDENTITIES)
        assert exchange.await_count == 2
        await cache.flushall()
        assert not await inputs.revalidate(None, cache, "NSE", IDENTITIES)
        await cache.flushall()
        assert await inputs.revalidate(None, cache, "NSE", IDENTITIES)
        async with archive_db.sessions() as db:
            corrected = await get_session(db, STAMP.date(), "close:NSE")
            assert corrected.payload["supersedes"] == first.revision
            assert corrected.payload["quotes"] == first.payload["quotes"]
        await cache.flushall()
        assert await inputs.revalidate(None, cache, "NSE", IDENTITIES)
        async with archive_db.sessions() as db:
            reverted = await get_session(db, STAMP.date(), "close:NSE")
            assert reverted.payload["archive_sha256"] == first.payload["archive_sha256"]
            assert reverted.revision != first.revision
            assert reverted.payload["supersedes"] == corrected.revision


@pytest.mark.anyio
async def test_historical_replay_switches_complete_edition_atomically(archive_db, monkeypatch):
    settings = store.Settings(screen_query="Current price > 100").model_dump()
    signature = edition.discovery_key(settings)
    async with archive_db.sessions.begin() as db:
        (await db.get(User, 7)).email = store.OWNER_EMAIL
    master_load = AsyncMock(return_value=MASTER)
    monkeypatch.setattr(cloud_screen, "technical_instruments", master_load)
    exchange = AsyncMock(side_effect=[exchange_zip(), exchange_zip(80)])
    monkeypatch.setattr(market, "archive_download", exchange)
    monkeypatch.setattr(worker, "owners", AsyncMock(return_value=set()))
    monkeypatch.setattr(edition, "equity_analysis_configured_for", lambda *_: False)

    async def projected(*args, **kwargs):
        report = args[7]
        return dict(original_results=report, screen_status="completed", status="completed",
                    market_as_of=STAMP.isoformat())

    monkeypatch.setattr(edition, "finish_screen", projected)
    key = edition.ledger_key(STAMP, settings)
    async with FakeRedis(decode_responses=True) as cache:
        assert await edition.publish(archive_db.sessions, None, cache, 7, STAMP, CALENDAR,
                                     {signature: settings}, STAMP + edition.DELAY)
        async with archive_db.sessions() as db:
            original = await edition.read(db, settings, STAMP)
            assert [row["symbol"] for row in original["report"]["rows"]] == ["A"]
            assert await archive_revisions(db, STAMP.date()) == original["archive_revisions"]
        inputs = ClosingInputs(archive_db.sessions, STAMP, CALENDAR)
        assert await inputs.revalidate(None, cache, "NSE", IDENTITIES)
        async with archive_db.sessions() as db:
            waiting = await edition.read_with_review(db, settings, STAMP)
            state = edition.state_for(settings, STAMP, waiting)
            assert state["screen_status"] == "partial"
            assert screen_review_only(state["original_results"])
            assert state["original_results"]["rows"] == []
            assert state["original_results"]["last_verified"]["rows"][0]["symbol"] == "A"
            correction = state["original_results"]["edition"]["correction_id"]
            assert state["original_results"]["edition"]["replaying"]
        async with archive_db.sessions.begin() as db:
            await db.execute(delete(ActivityLog).where(
                ActivityLog.action == edition.verification_key(settings, signature),
            ))
        async with archive_db.sessions() as db:
            legacy = await edition.read_with_review(db, settings, STAMP)
            assert legacy["last_verified"]["rows"][0]["symbol"] == "A"
        await edition.reconcile_session(archive_db.sessions, None, cache, STAMP, CALENDAR,
                                        STAMP + timedelta(days=1), correction_only=True)
        async with archive_db.sessions() as db:
            revised = await edition.read(db, settings, STAMP)
            receipts = list(await db.scalars(select(ActivityLog.details).where(ActivityLog.action == key)
                                             .order_by(ActivityLog.id)))
        assert len(receipts) == 2 and "\"A\"" in receipts[0]
        assert revised["report"]["rows"] == []
        assert revised["report"]["complete"] and revised["revision"] == original["revision"] + 1
        assert revised["report"]["manifest_revision"] == original["report"]["manifest_revision"]
        assert revised["archive_revisions"] != original["archive_revisions"]
        assert revised["supersedes_revision"] == original["revision"]
        assert edition.describe(revised, True)["correction_id"] == correction
        assert not edition.describe(revised, True)["replaying"]
        master_load.assert_awaited_once()


@pytest.mark.anyio
async def test_discovery_replay_uses_only_recorded_original_evidence(archive_db, monkeypatch):
    original = ClosingInputs(archive_db.sessions, STAMP, CALENDAR)
    await original.universe(AsyncMock(return_value=MASTER))
    cutoff = datetime.now(market.INDIA)
    replay = ClosingInputs(archive_db.sessions, STAMP, CALENDAR, replay={"finished_at": cutoff.isoformat()})
    provider = AsyncMock(side_effect=AssertionError("historical replay attempted to contact a provider"))
    monkeypatch.setattr(market, "technical_instruments", provider)
    monkeypatch.setattr(market, "archive_download", provider)
    async with FakeRedis(decode_responses=True) as cache:
        with pytest.raises(ValueError, match="original closing discovery evidence"):
            await market.daily(None, cache, STAMP, [dict(symbol="A", exchange="NSE")], closing_inputs=replay)
        instrument = "NSE_EQ|INE179A01014"
        key = f"upstox:five-minute:v1:{instrument}:{STAMP.date()}"
        end = STAMP.isoformat()
        previous = (STAMP - timedelta(minutes=5)).isoformat()
        guard = SimpleNamespace(redis=cache, admit=provider)
        await cache.set(key, json.dumps({
            end: dict(end=end, close=100, received_at=(cutoff + timedelta(seconds=1)).isoformat()),
            previous: dict(end=previous, close=99, received_at=cutoff.isoformat()),
        }))
        assert not await market.candles(None, instrument, STAMP, guard, replay_at=cutoff)
        provider.assert_not_awaited()
