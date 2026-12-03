from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fakeredis import FakeServer
from fakeredis.aioredis import FakeRedis

from app.domains.scorecards import bottom_us, financials_us, market_archive, us_market, us_technical
from test_us_bottom_scorecard import LISTING, OTHER, sessions_and_prices

CUTOFF = datetime.fromisoformat("2026-11-27T18:00:00+00:00")
IDENTITY = 'us:["SEC:10:TEST","XNAS","TEST"]'


@pytest.fixture
def price_cache(monkeypatch):
    server = FakeServer()

    def cache():
        return FakeRedis(server=server, decode_responses=True)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            observed = CUTOFF + timedelta(minutes=20)
            return observed.astimezone(tz) if tz else observed.replace(tzinfo=None)

    monkeypatch.setattr(us_market, "redis_client", cache)
    monkeypatch.setattr(us_market, "datetime", Clock)
    return cache


def daily_window(key, schedule, *, feed="yahoo"):
    ticker = key.split(":")[1]
    return {day: {"listing": key, "as_of": close, "basis": "provider-split-adjusted",
                  "feed": feed, "url": f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}",
                  "open": 10, "high": 12, "low": 9, "close": 11, "volume": 100_000}
            for day, close in schedule.items()}


@pytest.mark.asyncio
async def test_bottom_reuses_known_closed_window_across_runs_without_lookahead(monkeypatch, price_cache):
    async def load(_client, key, _cutoff, schedule):
        return daily_window(key, schedule)

    download = AsyncMock(side_effect=load)
    monkeypatch.setattr(us_market, "history", download)
    opts = {"bottom_identities": {LISTING: IDENTITY}}
    initial = await us_market.histories([LISTING], CUTOFF + timedelta(minutes=15), 2, **opts)
    later = await us_market.histories([LISTING], CUTOFF + timedelta(minutes=30), 2, **opts)
    assert later == initial and download.await_count == 1
    await us_market.histories([LISTING], CUTOFF + timedelta(minutes=10), 2, **opts)
    await us_market.histories([LISTING], CUTOFF + timedelta(minutes=30), 2,
                              bottom_identities={LISTING: 'us:["SEC:11:TEST","XNAS","TEST"]'})
    assert download.await_count == 3
    async with price_cache() as cache:
        assert len(await cache.keys("bottom:us-daily:v1:*")) == 2


@pytest.mark.asyncio
async def test_bottom_bypasses_unverified_identities_and_non_public_feeds(monkeypatch, price_cache):
    async def load(_client, key, _cutoff, schedule):
        return daily_window(key, schedule, feed="iex" if key == LISTING else "yahoo")

    monkeypatch.setattr(us_market, "history", AsyncMock(side_effect=load))
    _, rows = await us_market.histories([LISTING, OTHER], CUTOFF + timedelta(minutes=30), 2,
                                       bottom_identities={LISTING: IDENTITY, OTHER: "unresolved:NYSE:OTHER:?"})
    assert rows[LISTING] and rows[OTHER]
    async with price_cache() as cache:
        assert not await cache.keys("bottom:us-daily:v1:*")


@pytest.mark.asyncio
async def test_bottom_history_cache_failure_preserves_quotes(monkeypatch):
    def unavailable():
        raise RuntimeError("synthetic cache unavailable")

    async def load(_client, key, _cutoff, schedule):
        return daily_window(key, schedule)

    monkeypatch.setattr(us_market, "redis_client", unavailable)
    monkeypatch.setattr(us_market, "history", AsyncMock(side_effect=load))
    schedule, data = await us_market.histories([LISTING], CUTOFF, 2, bottom_identities={LISTING: IDENTITY})
    assert data[LISTING].keys() == schedule.keys()


@pytest.mark.asyncio
async def test_us_history_and_fallback_failures_preserve_other_listings(monkeypatch):
    async def load(_client, key, _cutoff, schedule):
        if key == OTHER:
            raise RuntimeError("synthetic worker error")
        return {day: {"as_of": close} for day, close in schedule.items()}

    monkeypatch.setattr(us_market, "history", load)
    monkeypatch.setattr(us_technical, "alpaca_history", AsyncMock(side_effect=RuntimeError("synthetic fallback error")))
    schedule, data = await us_market.histories([LISTING, OTHER], CUTOFF, 2, owner=7)
    assert set(data[LISTING]) == set(schedule)
    assert data[OTHER] == {}


@pytest.mark.asyncio
async def test_repair_does_not_mix_historical_feed_bases(monkeypatch):
    schedule = us_market.sessions(CUTOFF, 3)
    first, middle, latest = schedule

    def candle(day, feed):
        return dict(as_of=schedule[day], listing=LISTING, basis="provider-split-adjusted", feed=feed,
                    open=20, high=25, low=19, close=22, volume=100_000)

    previous = {"listings": {LISTING: [candle(first, "iex"), candle(middle, "iex")]}}
    monkeypatch.setattr(us_market, "history", AsyncMock(return_value={
        middle: candle(middle, "yahoo"), latest: candle(latest, "yahoo")}))
    _, data = await us_market.histories([LISTING], CUTOFF, 3, previous)
    assert set(data[LISTING]) == {middle, latest}
    assert all(bar["feed"] == "yahoo" for bar in data[LISTING].values())


@pytest.mark.asyncio
async def test_us_bad_candles_never_remove_other_rows(monkeypatch):
    days, candles, _ = sessions_and_prices()
    schedule = {day.isoformat(): day.isoformat() for day in days}
    good = {day.isoformat(): bar for day, bar in candles.items()}
    malformed = {**good, days[-1].isoformat(): {"close": "bad input"}}
    keys = [LISTING, OTHER, "NASDAQ:NOHISTORY"]
    history = AsyncMock(return_value=(schedule, {LISTING: good, OTHER: malformed}))
    monkeypatch.setattr(us_market, "histories", history)
    issuer = AsyncMock()
    monkeypatch.setattr(us_market, "issuer_packets", issuer)
    weights = {key: 100 if key == "bounce" else 0 for key in bottom_us.SHARED_WEIGHTS}

    rows, _ = await bottom_us.evaluate_shared([{"listing": key} for key in keys], CUTOFF, weights=weights)
    assert [row["listing"] for row in rows] == keys
    assert rows[0]["score"] is not None
    assert rows[1]["reason_code"] == "market_evidence_error"
    assert rows[2]["reason_code"] == "market_history_unavailable"
    assert list(rows[0]["output"]) == list(rows[2]["output"])
    assert history.call_args.args[0] == keys
    issuer.assert_not_awaited()


@pytest.mark.asyncio
async def test_us_bottom_scorecard_uses_exact_archive_and_recovers_when_storage_is_down(monkeypatch, price_cache):
    attempted = []

    @asynccontextmanager
    async def unavailable(operation):
        attempted.append(operation)
        raise OSError("archive unavailable")
        yield  # pragma: no cover - the context fails to open

    class UnavailableArchive:
        def __call__(self):
            return unavailable("read")

        def begin(self):
            return unavailable("write")

    async def fetch(_client, listing, _cutoff, schedule, *, telemetry):
        assert listing == LISTING and telemetry["exact_listings"] == 1
        return daily_window(listing, schedule, feed="yahoo-venue-chart")

    monkeypatch.setattr(market_archive, "AsyncSessionLocal", UnavailableArchive())
    download = AsyncMock(side_effect=fetch)
    monkeypatch.setattr(us_market, "history", download)
    weights = {key: 100 if key == "bounce" else 0 for key in bottom_us.SHARED_WEIGHTS}

    rows, close = await bottom_us.evaluate_shared([{"listing": LISTING, "identity": IDENTITY}], CUTOFF, weights=weights)

    assert attempted == ["read", "write"]
    download.assert_awaited_once()
    assert close == CUTOFF.astimezone(us_market.NEW_YORK).isoformat()
    assert rows[0]["evidence"]["score_close"] == 11
    assert rows[0]["evidence"]["listing_feed"] == "yahoo-venue-chart"


def test_missing_spy_keeps_partial_factors_and_exact_sessions():
    days, candles, benchmark = sessions_and_prices()
    schedule = [day.isoformat() for day in days]
    bars = {day.isoformat(): bar for day, bar in candles.items()}
    spy = {day.isoformat(): bar for day, bar in benchmark.items() if day != days[-1]}
    result = bottom_us.shared_score(LISTING, schedule, bars, spy,
                                    {"roce": 18, "sales": 20, "profit": 12, "leverage": .1})
    assert result["score"] is None and result["reason_code"] == "benchmark_unavailable"
    assert result["evidence"]["benchmark_missing_sessions"] == [days[-1].isoformat()]
    assert "strength" not in result["points"] and "roce" in result["points"]


@pytest.mark.asyncio
async def test_frozen_cik_mismatch_never_fetches_incorrect_issuer(monkeypatch):
    @asynccontextmanager
    async def cache():
        yield object()

    monkeypatch.setattr(us_market, "redis_client", cache)
    monkeypatch.setattr(us_market, "sec_directory", AsyncMock(return_value={LISTING: 4}))
    download = AsyncMock()
    monkeypatch.setattr(us_market, "sec_download", download)
    expected = bottom_us.expected_issuer_ids([
        {"listing": LISTING, "identity": 'us:["SEC:10:TEST","XNAS","TEST"]'},
        {"listing": OTHER, "identity": 'us:["NO_CIK","XNYS","OTHER"]'},
    ])
    assert expected == {LISTING: 10}
    packets = await us_market.issuer_packets([LISTING], CUTOFF, facts=True, expected_ciks=expected)
    assert "identity differs" in packets[LISTING]["issue"]
    download.assert_not_awaited()


@pytest.fixture
def amended_filing():
    def fact(start, end, filed, value, accession, form="10-Q"):
        return dict(start=start, end=end, filed=filed, val=value, form=form, accn=accession)

    rows = [
        fact("2025-07-01", "2025-09-30", "2025-10-22", 100, "prior"),
        fact("2026-07-01", "2026-09-30", "2026-10-22", 112, "original"),
        fact("2026-07-01", "2026-09-30", "2026-11-27", 125, "amended", "10-Q/A"),
        fact("2026-07-01", "2026-09-30", "2026-11-27", 150, "future", "10-Q/A"),
    ]
    return {"facts": {"us-gaap": {"Revenues": {"units": {"USD": rows}}}},
            "fact_acceptances": {"amended": "2026-11-27T17:55:00+00:00", "future": "2026-11-27T19:00:00+00:00"}}


def test_versioned_sec_facts_accept_amendments_with_cutoff_and_freshness(amended_filing):
    existing = financials_us.bottom_facts(amended_filing, CUTOFF)
    revised = financials_us.bottom_facts(amended_filing, CUTOFF, evidence_version=2)
    stale = financials_us.bottom_facts(amended_filing, datetime.fromisoformat("2027-05-01T21:00:00+00:00"),
                                      evidence_version=2)
    assert round(existing["sales"]) == 12
    assert revised["sales"] == 25
    assert revised["accessions"]["sales"] == ["amended", "prior"]
    assert "sales" not in stale and stale["stale_factors"] == ["sales"]


@pytest.mark.asyncio
async def test_us_financial_shadow_reuses_one_fetch_and_preserves_active_score(monkeypatch, amended_filing):
    days, candles, _ = sessions_and_prices()
    schedule = {day.isoformat(): day.isoformat() for day in days}
    history = AsyncMock(return_value=(schedule, {LISTING: {day.isoformat(): bar for day, bar in candles.items()}}))
    issuer = AsyncMock(return_value={LISTING: amended_filing})
    monkeypatch.setattr(us_market, "histories", history)
    monkeypatch.setattr(us_market, "issuer_packets", issuer)
    weights = {key: 100 if key == "sales" else 0 for key in bottom_us.SHARED_WEIGHTS}
    rows, _ = await bottom_us.evaluate_shared([{"listing": LISTING}], CUTOFF, weights=weights, financial_shadow=True)
    live = rows[0]
    assert live["score"] == 48
    shadow = live["evidence"]["financial_shadow"]
    assert shadow["score"] == 100 and shadow["accessions"]["sales"] == ["amended", "prior"]
    issuer.assert_awaited_once()
    history.assert_awaited_once()


@pytest.mark.asyncio
async def test_alpaca_pagination_retains_good_pages_and_listings(monkeypatch):
    monkeypatch.setattr(us_technical.alpaca_quotes, "configured_for", lambda *_: True)
    monkeypatch.setattr(us_technical.alpaca_quotes, "read_verified_listings",
                        lambda *_: {"listings": [{"instrument": LISTING, "vendor_symbol": "TEST"},
                                                {"instrument": OTHER, "vendor_symbol": "OTHER"}]})
    monkeypatch.setenv("ALPACA_DATA_KEY_ID", "testing-key-id")
    monkeypatch.setenv("ALPACA_DATA_SECRET_KEY", "testing-secret")
    schedule = us_market.sessions(CUTOFF, 2)
    closes = {datetime.fromisoformat(close).date(): datetime.fromisoformat(close) for close in schedule.values()}
    first, last = closes

    def candle(day):
        return dict(t=f"{day.isoformat()}T05:00:00Z", o=10, h=11, l=9, c=10, v=1000)

    provider = Mock()
    provider.get = AsyncMock(side_effect=[
        Mock(json=lambda: {"bars": {"TEST": [candle(first)]}, "next_page_token": "page-two"}),
        Mock(json=lambda: {"bars": {"TEST": [candle(last)], "OTHER": [candle(first)]}, "next_page_token": "page-three"}),
        httpx.ReadTimeout("synthetic worker timeout"),
    ])
    result = await us_technical.alpaca_history(provider, 7, [LISTING, OTHER], CUTOFF, closes)
    assert list(result[LISTING]) == [first, last]
    assert list(result[OTHER]) == [first]
    assert [call.kwargs["params"].get("page_token") for call in provider.get.call_args_list] == [None, "page-two", "page-three"]
