from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fakeredis.aioredis import FakeRedis

from app.domains.auth.models import User
from app.domains.bottom_fishing import closing_edition as edition, cloud_screen, store
from test_auto_rebalance_audit_durability import audit_db, anyio_backend


STAMP = datetime.fromisoformat("2026-11-26T15:30:00+05:30")
CALENDAR = {STAMP.date().isoformat(): STAMP.isoformat()}


@pytest.mark.anyio
async def test_publication_fetches_once_and_projects_discovery_without_sharing_account_state(audit_db, monkeypatch):
    settings = store.Settings(screen_query="Current price > 100", capital=8000).model_dump()
    other = store.Settings(screen_query="current price > 100", capital=250000, discovery={"minimum": 4}).model_dump()
    assert edition.query_key(settings) == edition.query_key(other)
    assert edition.query_key(settings) != edition.query_key({**settings, "latest_results": True})
    async with audit_db.sessions() as db:
        (await db.get(User, 7)).email = store.OWNER_EMAIL
        await db.commit()
    data = dict(rows=[dict(exchange="NSE", symbol="EXAMPLE", isin="INE179A01014")], source="Cred-X cloud",
                complete=False, unknown=2, at=STAMP.isoformat(), total=1)
    fetch = AsyncMock(return_value=(data, {}, None))
    monkeypatch.setattr(cloud_screen, "query_matches", fetch)

    async def filter_screen(_client, _cache, _guard, _instruments, filters, _stamp, _calendar, report, _previous, *, screen_only):
        assert screen_only
        report["minimum"] = filters["discovery"]["minimum"]
        return dict(original_results=report, market_as_of=STAMP.isoformat(), screen_query={}, screen_status="partial", status="partial")

    monkeypatch.setattr(edition, "finish_screen", filter_screen)
    groups = {edition.discovery_key(item): item for item in (settings, other)}
    async with FakeRedis(decode_responses=True) as cache:
        for _ in range(2):
            assert await edition.publish(audit_db.sessions, None, cache, 7, STAMP, CALENDAR, groups, STAMP + edition.DELAY)
        fetch.assert_awaited_once()
        async with audit_db.sessions() as db:
            publication = await edition.read(db, settings, STAMP)
            assert publication == await edition.read(db, other, STAMP)
            assert await edition.read(db, settings, STAMP + timedelta(days=1)) is None
        first = await cloud_screen.scan(None, cache, 7, settings, STAMP, CALENDAR, screen_only=True, edition=publication)
        second = await cloud_screen.scan(None, cache, 8, other, STAMP, CALENDAR, screen_only=True, edition=publication)
        assert first["original_results"]["minimum"] == 5 and second["original_results"]["minimum"] == 4
        assert first["original_results"]["rows"] == second["original_results"]["rows"]
        assert first["screen_status"] == "partial" and second["original_results"]["unknown"] == 2
        assert set(fetch.await_args.args[3]) == {"screen_query", "latest_results"}
        missing = await cloud_screen.scan(None, cache, 8, other, STAMP, CALENDAR, screen_only=True)
        assert missing["screen_status"] == "partial" and "not available yet" in missing["original_results"]["error"]
        fetch.assert_awaited_once()


@pytest.mark.anyio
async def test_scheduler_never_adds_a_query_saved_after_close_and_publishes_only_at_the_delay(audit_db, monkeypatch):
    from contextlib import asynccontextmanager
    from app.domains.bottom_fishing import market, review, worker

    before = STAMP.astimezone(timezone.utc).replace(tzinfo=None) - timedelta(minutes=20)
    original = store.Settings(screen_query="Current price > 10").model_dump()
    async with audit_db.sessions() as db:
        (await db.get(User, 7)).email = store.OWNER_EMAIL
        first = store.append(db, 7, store.CONFIG, original)
        first.created_at = before
        later = store.append(db, 8, store.CONFIG, store.Settings(screen_query="Current price > 500").model_dump())
        later.created_at = before + timedelta(hours=1)
        await db.commit()
    async with FakeRedis(decode_responses=True) as cache:
        @asynccontextmanager
        async def shared_cache():
            yield cache

        monkeypatch.setattr(edition, "redis_client", shared_cache)
        monkeypatch.setattr(edition, "equity_analysis_configured_for", lambda *_: True)
        monkeypatch.setattr(worker, "owners", AsyncMock(return_value={7, 8}))
        monkeypatch.setattr(market, "calendar", AsyncMock(return_value=[]))
        monkeypatch.setattr(review, "candle_cutoff", lambda *_: (STAMP, CALENDAR))
        publish = AsyncMock(return_value=True)
        monkeypatch.setattr(edition, "publish", publish)
        await edition.tick(audit_db.sessions, STAMP + timedelta(minutes=1))
        await edition.tick(audit_db.sessions, STAMP + timedelta(days=1, hours=2))
        publish.assert_not_awaited()
        await edition.tick(audit_db.sessions, STAMP + edition.DELAY)
        await edition.tick(audit_db.sessions, STAMP + edition.DELAY + timedelta(minutes=1))
        publish.assert_awaited_once()
        assert [item["screen_query"] for item in publish.await_args.args[6].values()] == [original["screen_query"]]


def test_missing_discovery_variant_keeps_only_frozen_query_matches():
    settings = store.Settings(screen_query="Current price > 10").model_dump()
    raw = dict(rows=[dict(symbol="A")], source="Cred-X cloud", closing_edition=True)
    publication = dict(status="published", report=raw, variants={})
    expected = deepcopy(publication)
    view = edition.state_for(settings, STAMP, publication)
    assert view["original_results"]["rows"] == raw["rows"]
    assert view["screen_status"] == "partial" and "next close" in view["original_results"]["error"]
    assert publication == expected
