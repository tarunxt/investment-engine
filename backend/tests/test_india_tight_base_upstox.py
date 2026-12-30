from unittest.mock import AsyncMock
import asyncio

import pytest
from fakeredis.aioredis import FakeRedis

from app.domains.scorecards import india_tight_base_upstox as recovery

LISTING = "NSE:TEST"
ISIN = "INE000A01018"
SCHEDULE = {f"2026-12-{day:02d}": f"2026-12-{day:02d}T15:30:00+05:30" for day in range(1, 5)}


def candle(price=100.0, volume=500):
    return dict(open=price, high=price + 2, low=price - 1, close=price + 1, volume=volume)


def test_upstox_split_adjusted_or_conflicting_candles_cannot_fill_venue_raw_gaps():
    official = {"2026-12-02": candle(200, 250), "2026-12-04": candle()}
    provider = {**official, "2026-12-01": candle(200, 250), "2026-12-03": candle()}
    dates = ["2026-12-03"]
    assert set(recovery.compatible_daily_bars(official, provider, SCHEDULE, dates)) == {
        "2026-12-01", "2026-12-03",
    }
    assert not recovery.compatible_daily_bars(official, {**provider, "2026-12-02": candle()}, SCHEDULE, dates)
    assert not recovery.compatible_daily_bars({"2026-12-04": candle()}, provider, SCHEDULE, dates)
    assert not recovery.compatible_daily_bars(official, provider, SCHEDULE, ["2026-12-02"])
    assert not recovery.compatible_daily_bars({}, provider, SCHEDULE, [])


def test_upstox_ledger_preserves_dates_to_check_the_candle_basis():
    payload = [
        {"name": "Dividend", "expiry_date": "02 Dec 2026"},
        {"name": "Bonus", "expiry_date": "03 Dec 2026", "ratio": "1:1"},
        {"name": "Split", "expiry_date": "06 Dec 2026"},
    ]
    result = recovery.ledger(payload, "2026-12-01", "2026-12-04")
    assert result["ex_dates"] == ["2026-12-02", "2026-12-03", "2026-12-06"]
    assert result["actions"] == [{"date": "2026-12-03", "kind": "bonus", "multiplier": 2, "ratio": "1:1"}]
    assert result["missing_cash_date"] is False
    with pytest.raises(ValueError):
        recovery.ledger([{"name": "Split"}], "2026-12-01", "2026-12-04")
    result = recovery.ledger([
        {"name": "Dividend"},
        {"name": "Bonus", "ratio": "1:1", "event_details": [{"name": "Ex-date", "value": "03 Dec 2026"}]},
    ], "2026-12-01", "2026-12-04")
    assert result["actions"][0]["date"] == "2026-12-03"
    assert result["missing_cash_date"] is True


@pytest.mark.asyncio
async def test_known_bse_split_uses_dated_isin_to_fill_a_raw_candle(monkeypatch):
    from app.domains.scorecards.india_tight_base_identity import SPLITS

    split = SPLITS["BSE:JOJO"]
    days = ("2026-08-06", "2026-08-07", "2026-09-18", "2026-12-11")
    schedule = {day: f"{day}T15:30:00+05:30" for day in days}

    async def history(_client, _guard, _token, instrument, first, last):
        price, volume = (200, 250) if instrument.endswith(split.previous_isin) else (40, 1250)
        return ({day: [schedule[day], price, price + 2, price - 1, price + 1, volume]
                 for day in days if first <= day <= last}, "https://api.upstox.com/dated-exact-history")

    get_prices = AsyncMock(side_effect=history)
    monkeypatch.setattr(recovery.upstox_data, "corporate_actions", AsyncMock(return_value=[]))
    monkeypatch.setattr(recovery.upstox_data, "daily_candles", get_prices)
    archive = {"BSE:JOJO": {days[0]: candle(400, 125), days[1]: candle(200, 250), days[3]: candle(40, 1250)}}
    async with FakeRedis(decode_responses=True) as cache:
        worker = recovery.PrivateRecovery(None, cache, 42, "private-token")
        await worker.fill({"BSE:JOJO": split.new_isin}, schedule, archive, {}, splits={"BSE:JOJO": split})
    assert archive["BSE:JOJO"][days[2]]["provider_verified"]
    assert archive["BSE:JOJO"][days[2]]["close"] == 201
    assert get_prices.await_args_list[-1].args[3:] == (f"BSE_EQ|{split.previous_isin}", days[1], days[2])


@pytest.mark.asyncio
async def test_private_recovery_can_reuse_verified_evidence_only_for_the_same_owner(monkeypatch):
    data = recovery.upstox_data
    events = AsyncMock(return_value=[])
    history = AsyncMock(return_value=(
        {day: [stamp, 100, 102, 99, 101, 500] for day, stamp in SCHEDULE.items()},
        "https://api.upstox.com/v3/historical-candle/NSE_EQ%7CINE000A01018/days/1/2026-12-04/2026-12-01",
    ))
    monkeypatch.setattr(data, "corporate_actions", events)
    monkeypatch.setattr(data, "daily_candles", history)
    identities = {LISTING: ISIN}
    async with FakeRedis(decode_responses=True) as cache:
        for owner, expected in ((42, 2), (42, 0), (77, 2)):
            provider = recovery.PrivateRecovery(None, cache, owner, "private-token")
            bars, actions = {LISTING: {"2026-12-04": candle()}}, {}
            await provider.fill(identities, SCHEDULE, bars, actions)
            assert provider.calls == expected
            assert actions[LISTING]["actions"] == []
            assert all(bars[LISTING][day]["provider_verified"] for day in list(SCHEDULE)[:3])
            assert provider.stats["private_candle_windows"] == 1
    assert events.await_count == history.await_count == 2


@pytest.mark.asyncio
async def test_upstox_fetch_budget_remains_bounded_after_provider_rejections(monkeypatch):
    events = AsyncMock(side_effect=recovery.upstox_data.UpstoxUnavailable("unavailable"))
    monkeypatch.setattr(recovery.upstox_data, "corporate_actions", events)
    monkeypatch.setattr(recovery, "MAX_REQUESTS", 2)
    identities = {f"NSE:TEST{n}": f"INE000A0101{n}" for n in range(5)}
    async with FakeRedis(decode_responses=True) as cache:
        provider = recovery.PrivateRecovery(None, cache, 42, "private-token")
        bars, actions = {}, {}
        await provider.fill(identities, SCHEDULE, bars, actions)
        assert not actions and not bars
        assert provider.calls == events.await_count == 2


@pytest.mark.asyncio
async def test_upstox_recovery_paces_new_reads_and_retries_unspent_quota(monkeypatch):
    spacing = 0.01
    monkeypatch.setattr(recovery, "REQUEST_SPACING", spacing)
    calls = []

    async def fetch():
        calls.append(asyncio.get_running_loop().time())
        return []

    async with FakeRedis(decode_responses=True) as cache:
        provider = recovery.PrivateRecovery(None, cache, 42, "private-token")
        results = await asyncio.gather(*(provider.load(f"action:{index}", fetch) for index in range(8)))
        assert results == [([], None)] * 8
        assert all(b - a >= spacing - 0.001 for a, b in zip(calls, calls[1:]))
        blocked = AsyncMock(side_effect=recovery.upstox_data.UpstoxUnavailable("budget"))
        assert await provider.load("quota", blocked) == (None, "budget")
        later = recovery.PrivateRecovery(None, cache, 42, "private-token")
        assert await later.load("quota", fetch) == ([], None)
