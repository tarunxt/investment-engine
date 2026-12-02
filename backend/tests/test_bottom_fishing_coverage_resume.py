import io
import json
import zipfile
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from app.domains.bottom_fishing import cloud_screen, discovery, display_worker, issuer, query_evidence, store


@pytest.mark.asyncio
async def test_resume_rotates_only_unknown_listings_and_keeps_cutoff_decisions(monkeypatch):
    stamp = datetime(2026, 11, 27, 12, tzinfo=cloud_screen.INDIA)
    keys = ["NSE:A", "NSE:B", "NSE:C", "NSE:D"]
    isins = ["INE179A01014", "INE121A01024", "INE121B01024", "INE121C01024"]
    master = {k: dict(isin=i, series="EQ", name=k) for k, i in zip(keys, isins)}
    monkeypatch.setattr(cloud_screen, "technical_instruments", AsyncMock(return_value=master))
    monkeypatch.setattr(cloud_screen.query_coverage, "BATCH_SIZE", 1)
    token = lambda i: "NSE_EQ|" + isins[i]
    quotes = AsyncMock(side_effect=[{token(0): {"price": 110}, token(3): {"price": 80}},
                                    {}, {token(2): {"price": 111}}])
    monkeypatch.setattr(cloud_screen, "quotes", quotes)
    args = (None, AsyncMock(), 1, store.Settings(screen_query="Current price > 100").model_dump(),
            stamp, {"2026-11-26": ""})
    first, *_ = await cloud_screen.query_matches(*args)
    assert first["missing_counts"] == {"Current price": 2}
    second, *_ = await cloud_screen.query_matches(*args, first)
    assert list(second["pending_inputs"]) == ["NSE:C", "NSE:B"]
    second["pending_inputs"] = dict(sorted(second["pending_inputs"].items()))
    final, *_ = await cloud_screen.query_matches(*args, second)
    assert quotes.await_args_list[1].args[2] == [token(1)]
    assert quotes.await_args_list[2].args[2] == [token(2)]
    assert [r["symbol"] for r in final["rows"]] == ["A", "C"]
    assert final["universe_size"] == 4 and final["unknown"] == 1
    # The stored first result remains intact when a later batch runs.
    assert first["unknown"] == 2 and [r["symbol"] for r in first["rows"]] == ["A"]


def test_only_discovery_evidence_that_can_change_decision_is_required():
    flags = dict(universe=False, liquidity=False, touches=True, rebound=True)
    assert not discovery.undecided(flags, 4)
    flags["universe"] = True
    assert discovery.undecided(flags, 4)
    flags["liquidity"] = True
    assert not discovery.undecided(flags, 4)


def test_official_close_requires_exact_session_venue_series_and_unique_isin():
    day = "2026-11-27"
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as z:
        z.writestr("bhav.csv", "TradDt,SctySrs,ISIN,ClsPric,PrvsClsgPric,TtlTradgVol\n"
                   "2026-11-26,EQ,OLD,1,1,1\n2026-11-27,BE,SERIES,2,1,1\n"
                   "2026-11-27,EQ,ONE,110,100,0\n2026-11-27,EQ,DUP,1,1,1\n2026-11-27,EQ,DUP,2,1,1\n")
    quotes = query_evidence.archive_quotes(raw.getvalue(), "NSE", day)
    assert set(quotes) == {"NSE_EQ|ONE"}
    assert quotes["NSE_EQ|ONE"] == dict(price=110, day_return=pytest.approx(10), quote_volume=0)


@pytest.mark.asyncio
async def test_history_retries_missing_dma_without_losing_volume():
    from fakeredis.aioredis import FakeRedis
    cache = FakeRedis(decode_responses=True)
    cache.eval = AsyncMock(side_effect=lambda *args: None)
    fetch = AsyncMock(side_effect=[({"Volume": 25}, None), TimeoutError(), ({"DMA 200": 100}, None)])
    key, day = "listing", "2026-11-27"
    async def run():
        await display_worker.resolve_history(cache, key, fetch, ["Volume", "CMP by 200 DMA"], None, day)
        await cache.delete(key + ":lock")  # release normally uses Redis Lua
        return json.loads(await cache.get(key))
    result = await run()
    assert result["values"] == {"Volume": 25} and result["metric_status"]["DMA 200"] == "retry"
    await run()
    assert fetch.await_count == 1
    await cache.delete(key + ":retry")
    assert (await run())["values"] == {"Volume": 25}
    await cache.delete(key + ":retry")
    assert (await run())["values"] == {"Volume": 25, "DMA 200": 100}
    assert display_worker.history_too_short("DMA 200", "2026-11-01", day)
    assert not display_worker.history_too_short("DMA 200", None, day)
    await cache.aclose()


@pytest.mark.asyncio
async def test_cold_issuer_budget_goes_to_quoted_listing_and_records_provider_error(monkeypatch):
    import httpx

    stamp = datetime.now(cloud_screen.INDIA).replace(second=0, microsecond=0)
    master = {
        "NSE:A": dict(isin="INE179A01014", series="EQ", name="A"),
        "NSE:B": dict(isin="INE121A01024", series="EQ", name="B"),
    }
    monkeypatch.setattr(cloud_screen, "technical_instruments", AsyncMock(return_value=master))
    monkeypatch.setattr(cloud_screen, "quotes", AsyncMock(return_value={"NSE_EQ|INE121A01024": {"price": 100}}))
    monkeypatch.setattr(cloud_screen.query_coverage, "BATCH_SIZE", 1)
    response = httpx.Response(503, request=httpx.Request("GET", "https://example.org"))
    fetch = AsyncMock(side_effect=httpx.HTTPStatusError("unavailable", request=response.request, response=response))
    monkeypatch.setattr(cloud_screen, "issuer", fetch)
    cache = AsyncMock()
    cache.mget.return_value = [None, None]
    settings = store.Settings(screen_query="Current price > 10 AND Market Capitalization > 100").model_dump()
    report, *_ = await cloud_screen.query_matches(None, cache, 1, settings, stamp, {(stamp.date() - timedelta(days=1)).isoformat(): ""})
    fetch.assert_awaited_once_with(None, cache, "NSE:B", isin=master["NSE:B"]["isin"])
    assert report["unknown"] == 2 and not report["complete"]
    assert "HTTP 503 (1)" in report["error"]
    assert cache.set.await_args.kwargs["ex"] == 300


@pytest.mark.asyncio
async def test_issuer_throttle_is_shared_and_honors_retry_after():
    import httpx
    from fakeredis.aioredis import FakeRedis

    sent = []
    def send(request):
        sent.append(request.url)
        return httpx.Response(429, headers={"Retry-After": "480"})

    async with FakeRedis(decode_responses=True) as cache, httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
        for listing in ("NSE:ONE", "BSE:123456"):
            with pytest.raises(issuer.IssuerRateLimited, match="provider rate limit"):
                await issuer.issuer(client, cache, listing)
        assert 470 <= await cache.ttl(issuer.COOLDOWN) <= 480
    assert len(sent) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("location", ["/company/NEW/consolidated/", "/company/ONE/", "https://other.test/company/ONE/consolidated/"])
async def test_issuer_redirects_require_same_host_and_consolidated_basis(location):
    import httpx
    from fakeredis.aioredis import FakeRedis

    sent = []
    def send(request):
        sent.append(str(request.url))
        if len(sent) == 1:
            return httpx.Response(301, headers={"Location": location})
        return httpx.Response(200, text="<a href='/company/ONE/'>ONE</a>")

    async with FakeRedis(decode_responses=True) as cache, httpx.AsyncClient(
            transport=httpx.MockTransport(send), follow_redirects=True) as client:
        if location == "/company/NEW/consolidated/":
            _, facts = await issuer.issuer(client, cache, "NSE:ONE")
            assert facts["source"] == "https://www.screener.in" + location
            assert len(sent) == 2
        else:
            with pytest.raises(issuer.IssuerRedirect, match="consolidated"):
                await issuer.issuer(client, cache, "NSE:ONE")
            assert len(sent) == 1


@pytest.mark.asyncio
async def test_closing_recovery_fetches_issuer_evidence_after_midnight_at_the_original_market_close(monkeypatch):
    from fakeredis.aioredis import FakeRedis

    stamp = datetime(2026, 11, 27, 15, 30, tzinfo=cloud_screen.INDIA)
    after_midnight = stamp + timedelta(hours=9)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return after_midnight.astimezone(tz)

    isin = "INE179A01014"
    monkeypatch.setattr(cloud_screen, "datetime", Clock)
    monkeypatch.setattr(cloud_screen, "technical_instruments", AsyncMock(return_value={
        "NSE:A": dict(isin=isin, series="EQ", name="A"),
    }))
    monkeypatch.setattr(cloud_screen, "exchange_close", AsyncMock(return_value={f"NSE_EQ|{isin}": {"price": 20}}))
    fetch = AsyncMock(return_value=({"cap": 200}, {}))
    monkeypatch.setattr(cloud_screen, "issuer", fetch)
    calendar = {"2026-11-26": "", stamp.date().isoformat(): stamp.isoformat()}
    settings = store.Settings(screen_query="Current price > 10 AND Market Capitalization > 100").model_dump()

    async with FakeRedis(decode_responses=True) as cache:
        args = (None, cache, 1, settings, stamp, calendar)
        partial, *_ = await cloud_screen.query_matches(*args)
        assert partial["unknown"] == 1
        fetch.assert_not_awaited()
        full, *_ = await cloud_screen.query_matches(*args, partial, closing_publication=True)
        fetch.assert_awaited_once_with(None, cache, "NSE:A", isin=isin)
        assert full["complete"] and full["rows"][0]["columns"]["Current price"] == 20
        assert full["issuer_evidence_as_of"] == after_midnight.isoformat()


@pytest.mark.asyncio
async def test_throttled_scan_keeps_known_matches_without_blasting_pending_issuers(monkeypatch):
    stamp = datetime.now(cloud_screen.INDIA).replace(second=0, microsecond=0)
    isins = ["INE179A01014", "INE121A01024", "INE121B01024"]
    master = {f"NSE:{key}": dict(isin=isin, series="EQ", name=key) for key, isin in zip("ABC", isins)}
    monkeypatch.setattr(cloud_screen, "technical_instruments", AsyncMock(return_value=master))
    monkeypatch.setattr(cloud_screen, "quotes", AsyncMock(return_value={f"NSE_EQ|{i}": {"price": 20} for i in isins}))
    request = AsyncMock(side_effect=issuer.IssuerRateLimited("Screener.in provider rate limit"))
    monkeypatch.setattr(cloud_screen, "issuer", request)
    cache = AsyncMock()
    cache.mget.return_value = [None, None]
    settings = store.Settings(screen_query="Current price > 10 AND Market Capitalization > 100").model_dump()
    prior = dict(rows=[dict(exchange="NSE", symbol="A", isin=isins[0])], universe_size=3, pending_inputs={
        key: dict(isin=master[key]["isin"], missing=["Market Capitalization"]) for key in ("NSE:B", "NSE:C")})
    report, *_ = await cloud_screen.query_matches(None, cache, 1, settings, stamp,
                                                   {(stamp.date() - timedelta(days=1)).isoformat(): ""}, prior)
    assert [row["symbol"] for row in report["rows"]] == ["A"] and report["unknown"] == 2
    assert "provider rate limit" in report["error"]
    request.assert_awaited_once()
    cache.set.assert_not_awaited()
