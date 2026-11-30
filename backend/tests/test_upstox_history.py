"""Offline request-count and coverage checks for shared Upstox daily history."""
import asyncio
from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from fakeredis import FakeServer
from fakeredis.aioredis import FakeRedis

from app.domains.bottom_fishing import columns, market, query_evidence
from app.domains.scorecards.research import supplement_indian_bars
from app.domains.zerodha import upstox_quote_guard, upstox_quotes
from app.domains.zerodha.upstox_history import INDIA, daily_history

NSE = "NSE_EQ|INE154A01025"
BSE = "BSE_EQ|INE154A01025"
FRIDAY, MONDAY, TUESDAY = "2026-11-27", "2026-11-30", "2026-12-01"


def candle(day):
    return [day + "T00:00:00+05:30", 100, 103, 99, 102, 500]


def response(days):
    return httpx.Response(200, json={"status": "success", "data": {"candles": [candle(day) for day in days]}})


@pytest.mark.asyncio
async def test_scorecard_and_screener_share_history_without_refetching_saved_dates(monkeypatch):
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "test")
    calls = []
    guard = AsyncMock()
    guard.admit.return_value = True

    def serve(request):
        calls.append(request.url.path)
        end, start = request.url.path.split("/")[-2:]
        return response(d for d in (FRIDAY, MONDAY, TUESDAY) if start <= d <= end)

    async with FakeRedis(decode_responses=True) as cache, httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        first = await daily_history(client, cache, guard, NSE, FRIDAY, MONDAY, sessions=(FRIDAY, MONDAY))
        assert set(first.candles) == {FRIDAY, MONDAY}
        close = await query_evidence.closing_quote(client, cache, guard, NSE, TUESDAY, MONDAY)
        assert close == {"price": 102, "quote_volume": 500, "day_return": 0}
        warm = await daily_history(client, cache, guard, NSE, FRIDAY, TUESDAY, sessions=(FRIDAY, MONDAY, TUESDAY))
        # Preserve the actual source receipt as the candle travels across workflows.
        assert warm.candles[MONDAY] == first.candles[MONDAY]
        assert len(calls) == 2
        assert calls[-1].endswith(f"/{TUESDAY}/{TUESDAY}")
        assert guard.admit.await_count == 2

        bse = await daily_history(client, cache, guard, BSE, MONDAY, MONDAY, sessions=(MONDAY,))
        assert MONDAY in bse.candles
        assert len(calls) == 3
        assert "/BSE_EQ|" in calls[-1]


@pytest.mark.asyncio
async def test_rolling_screener_columns_only_append_the_new_session(monkeypatch):
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "test")
    calls = []
    guard = AsyncMock()
    guard.admit.return_value = True
    end_stamp = datetime.fromisoformat(TUESDAY + "T15:30:00+05:30")
    calendar = {day: day + "T15:30:00+05:30" for day in (FRIDAY, MONDAY, TUESDAY)}

    def serve(request):
        end, start = request.url.path.split("/")[-2:]
        calls.append((start, end))
        day = date.fromisoformat(start)
        dates = []
        while day <= date.fromisoformat(end):
            if day.weekday() < 5:
                dates.append(day.isoformat())
            day += timedelta(days=1)
        return response(dates)

    async with FakeRedis(decode_responses=True) as cache, httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        first = await columns.price_facts(client, cache, guard, NSE, end_stamp - timedelta(days=1), calendar)
        assert first["DMA 200"] == 102
        history = await query_evidence.daily_closes(client, cache, guard, NSE, end_stamp, MONDAY, calendar)
        assert len(history) >= 200
        latest = await columns.price_facts(client, cache, guard, NSE, end_stamp, calendar)
        assert latest["DMA 200"] == 102
        assert latest["Volume 1year average"] == 500
        assert calls == [((date.fromisoformat(MONDAY) - timedelta(days=380)).isoformat(), MONDAY), (TUESDAY, TUESDAY)]


@pytest.mark.asyncio
async def test_same_listing_concurrent_cold_requests_share_one_fetch():
    server = FakeServer()
    calls = 0

    async def serve(request):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.04)
        return response([MONDAY])

    async with (FakeRedis(server=server, decode_responses=True) as first,
                FakeRedis(server=server, decode_responses=True) as second,
                httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client):
        results = await asyncio.gather(*(daily_history(client, cache, None, NSE, MONDAY, MONDAY, sessions=(MONDAY,))
                                         for cache in (first, second)))
        assert all(MONDAY in result.candles for result in results)
        assert calls == 1


@pytest.mark.asyncio
async def test_saved_and_exchange_days_survive_quota_and_only_gaps_are_fetched(monkeypatch):
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "test")
    calls = []
    guard = AsyncMock()
    guard.admit.return_value = True

    def serve(request):
        calls.append(request.url.path)
        end, _ = request.url.path.split("/")[-2:]
        if end == TUESDAY:
            return httpx.Response(429, headers={"Retry-After": "90"})
        return response([FRIDAY])

    async with FakeRedis(decode_responses=True) as cache, httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        await daily_history(client, cache, guard, NSE, FRIDAY, FRIDAY, sessions=(FRIDAY,))
        limited = await daily_history(client, cache, guard, NSE, FRIDAY, TUESDAY,
                                      sessions=(FRIDAY, MONDAY, TUESDAY), known={MONDAY})
        assert set(limited.candles) == {FRIDAY}
        assert (limited.reason, limited.retry_after) == ("Upstox HTTP 429", 90)
        assert calls[-1].endswith(f"/{TUESDAY}/{TUESDAY}")
        assert len(calls) == 2
        guard.backoff.assert_awaited_once_with("90")


@pytest.mark.asyncio
async def test_known_session_without_data_is_rechecked():
    calls = []

    def serve(request):
        calls.append(request.url.path)
        return response([FRIDAY] if len(calls) == 1 else [MONDAY])

    async with FakeRedis(decode_responses=True) as cache, httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        initial = await daily_history(client, cache, None, NSE, FRIDAY, MONDAY)
        assert set(initial.candles) == {FRIDAY}
        ready = await daily_history(client, cache, None, NSE, FRIDAY, MONDAY, sessions=(FRIDAY, MONDAY))
        assert set(ready.candles) == {FRIDAY, MONDAY}
        assert calls[-1].endswith(f"/{MONDAY}/{MONDAY}")


@pytest.mark.asyncio
async def test_scorecard_history_uses_exchange_dates_and_saves_broker_receipts(monkeypatch):
    server = FakeServer()
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "test")
    monkeypatch.setattr(upstox_quote_guard, "redis_client", lambda: FakeRedis(server=server, decode_responses=True))
    monkeypatch.setattr(upstox_quote_guard.QuoteGuard, "admit", AsyncMock(return_value=True))
    monkeypatch.setattr(upstox_quotes, "load_instruments", AsyncMock(return_value={"NSE:HAL": NSE}))
    close = {day: day + "T15:30:00+05:30" for day in (FRIDAY, MONDAY, TUESDAY)}
    calls = []

    def serve(request):
        calls.append(request.url.path)
        return response([TUESDAY])

    data = {"NSE:HAL": []}
    cutoff = datetime.fromisoformat(close[TUESDAY])
    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        await supplement_indian_bars(client, data, cutoff, [], 1, sessions=3, calendars={"NSE": close},
                                     known_days={"NSE:HAL": {FRIDAY, MONDAY}})
        assert data["NSE:HAL"][0]["as_of"] == close[TUESDAY]
        assert calls == [f"/v3/historical-candle/{NSE}/days/1/{TUESDAY}/{TUESDAY}"]
        async with FakeRedis(server=server, decode_responses=True) as cache:
            guard = upstox_quote_guard.QuoteGuard(cache, 1, "history", [])
            warm = await daily_history(client, cache, guard, NSE, TUESDAY, TUESDAY, sessions=(TUESDAY,))
            assert warm.candles[TUESDAY].received_at == data["NSE:HAL"][0]["received_at"]
            assert len(calls) == 1
            await daily_history(client, cache, None, NSE, TUESDAY, TUESDAY, sessions=(TUESDAY,))
            assert len(calls) == 2


@pytest.mark.asyncio
async def test_five_minute_history_is_reused_and_cut_off_at_the_requested_time(monkeypatch):
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "test")
    day = (datetime.now(INDIA).date() - timedelta(days=1)).isoformat()
    first = datetime.fromisoformat(day + "T09:20:00+05:30")
    last = first + timedelta(minutes=5)
    guard = AsyncMock()
    guard.admit.return_value = True

    def serve(request):
        assert request.url.path.endswith(f"/minutes/5/{day}/{day}")
        bars = [[(cutoff - timedelta(minutes=5)).isoformat(), 100, 103, 99, 102, 500] for cutoff in (first, last)]
        return httpx.Response(200, json={"data": {"candles": bars}})

    async with FakeRedis(decode_responses=True) as cache, httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        guard.redis = cache
        earlier = await market.candles(client, NSE, first, guard)
        later = await market.candles(client, NSE, last, guard)
        assert [item["end"] for item in earlier] == [first.isoformat()]
        assert [item["end"] for item in later] == [first.isoformat(), last.isoformat()]
        guard.admit.assert_awaited_once()
