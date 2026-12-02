from datetime import datetime, timedelta

import pytest

from app.domains.scorecards import rebalance_identity, technical_sources, technical_us, technical_v3, us_market


def test_siemens_short_swing_alias_requires_corresponding_security_and_cash_series():
    alias = rebalance_identity.SIEMENS_SHORT_ALIAS
    listing, isin, _ = rebalance_identity.SIEMENS_IDENTITY
    stock = {"listing": alias, "origin": "contender", "name": "Siemens Energy India Limited"}
    master = {listing: {"isin": isin, "series": "EQ", "name": "Siemens Energy India Ltd"}}
    assert technical_sources.resolve_aliases([alias], master, [stock]) == {alias: listing}
    assert technical_sources.resolve_history_instruments([stock], master, {}) == {alias: listing}
    assert rebalance_identity.documented_alias({**stock, "name": alias, "isin": isin}, master) == listing
    assert rebalance_identity.documented_alias({**stock, "name": "Siemens Ltd"}, master) is None
    assert rebalance_identity.documented_alias({**stock, "isin": "OTHER"}, master) is None
    assert rebalance_identity.documented_alias({**stock, "origin": "holding"}, master) is None
    assert technical_sources.resolve_history_instruments(
        [{**stock, "isin": isin}], {listing: {**master[listing], "series": "BE"}}, {}
    ) == {}


def india_bar(stamp):
    return {"kind": "daily_bar", "as_of": stamp, "open": 101, "high": 103, "low": 100,
            "close": 102, "volume": 30, "basis": "venue-raw", "url": "https://example.test"}


def test_malformed_cached_observations_cannot_discard_other_sessions():
    dates = ["2026-12-01", "2026-12-02"]
    good = india_bar(dates[0] + "T15:30:00+05:30")
    incomplete = {"kind": "daily_bar"}
    invalid_time = india_bar(dates[1] + "Tmissing")
    bad_volume = {**good, "volume": "?"}
    cutoff = "2026-12-03T09:00:00+05:30"
    bars, faults = technical_v3.normalise([None, incomplete, invalid_time, good], dates, (), cutoff)
    assert bars == {dates[0]: (101., 103., 100., 102., 30.)}
    assert set(faults) == {dates[1]}
    assert technical_sources.dated_bars([None, incomplete, invalid_time, good]) == [good]
    assert technical_v3.normalise([bad_volume], dates, (), cutoff)[0][dates[0]][4] is None
    assert technical_v3.normalise([good], dates, [{"date": dates[1], "multiplier": -2}], cutoff)[0] == {}


def test_india_session_window_rolls_across_verified_calendar_years():
    cutoff = datetime.fromisoformat("2027-01-04T15:40:00+05:30")
    holidays = [None, {"date": 3}, {"date": "2027-01-01", "closed_exchanges": ["NSE"],
                                  "open_exchanges": [None, {"exchange": "NSE", "end_time": "invalid"}]}]
    assert list(technical_sources.session_calendar(cutoff, "NSE", holidays, 3)) == [
        "2026-12-30", "2026-12-31", "2027-01-04",
    ]
    assert list(technical_sources.session_calendar(cutoff, "BSE", holidays, 3)) == [
        "2026-12-31", "2027-01-01", "2027-01-04",
    ]
    assert technical_sources.session_calendar(cutoff, "NSE", [], 3) == {}


def us_bar(key, stamp):
    return {**india_bar(stamp), "listing": key, "basis": "provider-split-adjusted", "feed": "yahoo-venue-chart"}


@pytest.mark.asyncio
async def test_us_history_keeps_healthy_listing_when_peer_and_its_archive_fail(monkeypatch):
    cutoff = datetime.fromisoformat("2026-12-01T20:00:00-05:00")
    bad, good = "NYSE:BAD", "NASDAQ:GOOD"
    identity = 'us:["stable-id","XNAS","Common"]'
    schedule = us_market.sessions(cutoff, 2)
    previous = {"listings": {bad: [{"listing": bad}], good: [
        {**us_bar(good, stamp), "security_identity": "retired-ticker-identity"} for stamp in schedule.values()
    ]}}
    requested = []

    async def history(_client, key, _cutoff, days):
        requested.append(key)
        if key == bad:
            raise KeyError("corrupt fixture")
        return {day: us_bar(key, stamp) for day, stamp in days.items()}

    monkeypatch.setattr(us_market, "history", history)
    _, history = await us_market.histories((bad, good), cutoff, 2, previous, identities={good: identity})
    assert history[bad] == {}
    assert set(history[good]) == set(schedule)
    assert {bar["security_identity"] for bar in history[good].values()} == {identity}
    assert all(bar.get("received_at") for bar in history[good].values())
    assert set(requested) == {bad, good}


def test_us_vintage_uses_actual_receipts_and_next_new_york_open():
    cutoff = datetime.fromisoformat("2026-11-27T15:00:00-05:00")
    observed = cutoff + timedelta(seconds=30)
    days = {"2026-11-27": {"received_at": observed.isoformat()}}
    assert technical_us.observation_vintage(cutoff, observed, "2026-11-27", days, days) == "prospective"
    assert technical_us.observation_vintage(cutoff, observed, "2026-11-27", days, {"2026-11-27": {}}) == "later reconstruction"
    assert technical_us.observation_vintage(cutoff, observed + timedelta(days=1), "2026-11-27", days, days) == "later reconstruction"
    late = datetime.fromisoformat("2026-11-30T09:30:00-05:00")
    assert technical_us.observation_vintage(late, late, "2026-11-27", days, days) == "later reconstruction"
