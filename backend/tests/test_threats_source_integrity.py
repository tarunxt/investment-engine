from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from app.domains.scorecards import threat_sources, threat_us, us_market
from app.domains.scorecards.threat_recovery import session_document, verified_session


def completed_bars(key, schedule):
    return {
        day: {"kind": "daily_bar", "listing": key, "as_of": close, "url": "https://example.com/chart",
              "basis": "provider-split-adjusted", "open": 100, "high": 108, "low": 95,
              "close": 104, "volume": 3000}
        for day, close in schedule.items()
    }


@pytest.mark.asyncio
async def test_india_year_rollover_uses_supplied_venue_calendar(monkeypatch):
    cutoff = datetime.fromisoformat("2027-01-05T17:00:00+05:30")

    class DownCache:
        async def __aenter__(self):
            raise OSError("cache unavailable")

        async def __aexit__(self, *_):
            pass

    monkeypatch.setattr(threat_sources, "redis_client", DownCache)
    raw = b'{"data":[{"date":"2027-01-04","closed_exchanges":["NSE"],"open_exchanges":[]}]}'
    fetch = AsyncMock(return_value=raw)
    monkeypatch.setattr(threat_sources, "download", fetch)
    rows = await threat_sources.holiday_rows(object(), cutoff)
    nse = threat_sources.session_calendar(cutoff, "NSE", rows, 5)
    bse = threat_sources.session_calendar(cutoff, "BSE", rows, 5)
    assert len(nse) == len(bse) == 5
    assert "2027-01-04" not in nse and "2027-01-04" in bse
    assert nse["2027-01-05"] == "2027-01-05T15:30:00+05:30"
    assert not await threat_sources.holiday_rows(object(), cutoff.replace(year=2028))
    assert fetch.await_args.args[1] == threat_sources.HOLIDAYS


def test_bars_require_exact_venue_cutoff_and_consistent_price_basis():
    key = "NASDAQ:ABC"
    cutoff = datetime.fromisoformat("2026-11-27T19:00:00Z")
    schedule = us_market.sessions(cutoff, 5)
    rows = completed_bars(key, schedule)
    last = next(reversed(schedule))
    row = rows[last]
    assert verified_session(row, key, schedule, cutoff, threat_us.BASES) == last
    assert not verified_session({**row, "listing": "NYSE:ABC"}, key, schedule, cutoff, threat_us.BASES)
    assert not verified_session({**row, "received_at": "2026-11-27T19:00:01Z"}, key, schedule, cutoff, threat_us.BASES)
    assert not verified_session({**row, "close": 900}, key, schedule, cutoff, threat_us.BASES)
    assert not verified_session(row, key, schedule, cutoff, threat_us.BASES, isin="INE066F01020")
    assert session_document(key, schedule, rows)["observations"]["latest_volume_ratio"] == 1
    rows[last] = {**row, "basis": "nasdaq-continuous"}
    assert session_document(key, schedule, rows) is None


@pytest.mark.asyncio
async def test_us_partial_source_failure_retains_prices_and_ignores_stale_c8(monkeypatch):
    cutoff = datetime.fromisoformat("2026-11-27T19:00:00Z")
    key, stale = "NASDAQ:ABC", "NYSE:XYZ"
    schedule = us_market.sessions(cutoff, 5)
    stale_rows = completed_bars(stale, us_market.sessions(cutoff.replace(day=24), 5))
    prior = {"matrix": {stale: {"C8": ["old"]}}, "sources": {
        "old": {"kind": "venue_sessions", "listing": stale, "sessions": list(stale_rows.values())},
    }}
    monkeypatch.setattr(us_market, "issuer_packets", AsyncMock(side_effect=RuntimeError("SEC unavailable")))
    monkeypatch.setattr(threat_us, "fed_releases", AsyncMock(return_value=[]))
    monkeypatch.setattr(threat_us, "independent_releases", AsyncMock(return_value=[]))
    prices = AsyncMock(return_value=(schedule, {key: completed_bars(key, schedule), stale: {}}))
    monkeypatch.setattr(us_market, "histories", prices)
    result = await threat_us.collect({"as_of": cutoff.isoformat(), "stocks": [{"listing": key}, {"listing": stale}]},
                                     previous=prior)
    assert result["matrix"][key]["C8"]
    assert not result["matrix"][stale]["C8"] and stale in result["history_gaps"]
    assert prices.await_args.args[3] == {"listings": {}}
    assert "SEC issuer evidence unavailable" in result["notices"]


@pytest.mark.asyncio
async def test_us_reuses_verified_technical_and_exact_accession_financial_facts(monkeypatch):
    cutoff = datetime.fromisoformat("2026-11-27T19:00:00Z")
    key = "NASDAQ:ABC"
    schedule = us_market.sessions(cutoff, 5)
    records = [(row, {"instrument": key}, key) for row in completed_bars(key, schedule).values()]
    monkeypatch.setattr(threat_us, "fed_releases", AsyncMock(return_value=[]))
    monkeypatch.setattr(threat_us, "independent_releases", AsyncMock(return_value=[]))
    history = AsyncMock(return_value=(schedule, {}))
    monkeypatch.setattr(us_market, "histories", history)
    valid, future = "confirmed", "future"
    filing = {"accession": valid, "url": "https://www.sec.gov/Archives/form.htm", "form": "10-Q",
              "as_of": "2026-10-29T18:00:00Z"}
    facts = {"us-gaap": {"Assets": {"units": {"USD": [
        {"end": "2026-09-30", "filed": "2026-10-29", "val": 1100, "form": "10-Q", "accn": valid},
        {"end": "2026-11-27", "filed": "2026-11-27", "val": 9000, "form": "10-Q", "accn": future},
    ]}}}}
    issuer = {"cik": 7, "index": [filing], "facts": facts}
    company = AsyncMock(return_value={key: issuer})
    monkeypatch.setattr(us_market, "issuer_packets", company)
    result = await threat_us.collect({"as_of": cutoff.isoformat(), "stocks": [{"listing": key}]},
                                     venue_history={"listings": {key: records}})
    assert len(history.await_args.args[3]["listings"][key]) == 5
    assert result["matrix"][key]["C8"]
    source = result["sources"][result["matrix"][key]["C6"][0]]
    assert "Assets as of 2026-09-30: 1100 USD" in source["excerpt"] and "9000" not in source["excerpt"]
    assert source["financial_facts"] == [{"concept":"assets", "value":1100, "unit":"USD", "period_end":"2026-09-30"}]
    assert company.await_args.kwargs["facts"]
    assert company.await_args.kwargs["ranked_passages"]
