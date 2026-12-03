"""India calendar fallback for the same equity session in every screener path."""

from contextlib import asynccontextmanager
from datetime import datetime

import httpx
import pytest
from fakeredis.aioredis import FakeRedis

from app.domains.bottom_fishing import closing_edition, market
from app.domains.bottom_fishing.closing_inputs import save_session
from app.domains.bottom_fishing.review import candle_cutoff
from test_auto_rebalance_audit_durability import anyio_backend, audit_db


def holiday(day):
    return {"date": day, "closed_exchanges": ["NSE", "BSE"], "open_exchanges": []}


def unavailable(request):
    return httpx.Response(503, request=request)


@pytest.mark.anyio
async def test_india_calendar_recovers_corrupt_cache_and_provider_outage_with_reviewed_dates():
    stamp = datetime.fromisoformat("2026-11-08T16:00:00+05:30")
    key = "bottom:calendar:2026"
    async with FakeRedis(decode_responses=True) as cache, httpx.AsyncClient(
        transport=httpx.MockTransport(unavailable)
    ) as client:
        await cache.set(key, "{")
        events = await market.calendar(client, cache, stamp)
        cutoff, _ = candle_cutoff(stamp, events)
        assert cutoff.isoformat() == "2026-11-08T15:35:00+05:30"
        assert 0 < await cache.ttl(key) <= 300


@pytest.mark.anyio
async def test_india_calendar_uses_most_recent_valid_exact_year_receipt(audit_db):
    stamp = datetime.fromisoformat("2027-07-12T17:00:00+05:30")
    retained = [holiday("2027-07-12")]
    async with audit_db.sessions.begin() as db:
        for day, events in [
            ("2027-06-01", retained),
            ("2027-07-09", [holiday("2026-12-25")]),
            ("2027-07-13", [holiday("2027-07-13")]),
        ]:
            observed = datetime.fromisoformat(f"{day}T19:00:00+05:30")
            await save_session(db, observed.date(), "calendar", {"events": events}, observed)
    async with FakeRedis(decode_responses=True) as cache, httpx.AsyncClient(
        transport=httpx.MockTransport(unavailable)
    ) as client:
        events = await market.calendar(client, cache, stamp, sessions=audit_db.sessions)
    cutoff, _ = candle_cutoff(stamp, events)
    assert events == retained
    assert cutoff.isoformat() == "2027-07-09T15:30:00+05:30"


@pytest.mark.anyio
async def test_india_calendar_keeps_valid_live_overrides_and_rejects_unknown_year():
    actual = [holiday("2027-07-12")]

    def provider(request):
        return httpx.Response(200, json={"data": actual}, request=request)

    stamp = datetime.fromisoformat("2027-07-12T17:00:00+05:30")
    async with FakeRedis(decode_responses=True) as cache, httpx.AsyncClient(
        transport=httpx.MockTransport(provider)
    ) as client:
        assert await market.calendar(client, cache, stamp) == actual
        assert await cache.ttl("bottom:calendar:2027") > 300
        with pytest.raises(ValueError, match="2028"):
            await market.calendar(client, cache, stamp.replace(year=2028))
        assert await cache.get("bottom:calendar:2028") is None


@pytest.mark.anyio
async def test_india_saved_close_remains_visible_when_calendar_cache_is_corrupt(monkeypatch):
    stamp = datetime.fromisoformat("2026-11-08T16:00:00+05:30")

    class AtClose(datetime):
        @classmethod
        def now(cls, tz=None):
            return stamp.astimezone(tz) if tz else stamp.replace(tzinfo=None)

    async with FakeRedis(decode_responses=True) as cache:
        await cache.set("bottom:calendar:2026", "{")

        @asynccontextmanager
        async def redis_client():
            yield cache

        monkeypatch.setattr(closing_edition, "datetime", AtClose)
        monkeypatch.setattr(closing_edition, "redis_client", redis_client)
        close = await closing_edition.closed_market_stamp()
        assert close.isoformat() == "2026-11-08T15:35:00+05:30"
