import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from app.domains.scorecards import rebalance_evidence, rebalance_readiness, rebalance_us, us_market


CUTOFF = datetime(2026, 8, 14, 12, tzinfo=timezone.utc)
LISTING = "NSE:EXAMPLE"
INSTRUMENT = "INE012345678"


def price_history():
    stamps = [CUTOFF - timedelta(days=offset) for offset in range(19, -1, -1)]
    schedule = {stamp.date().isoformat(): stamp.isoformat() for stamp in stamps}
    bars = [{"kind": "daily_bar", "url": "https://example.test/history", "basis": "venue-raw",
             "as_of": stamp, "open": 99, "high": 105, "low": 97, "close": 100, "volume": 800}
            for stamp in schedule.values()]
    return {
        "calendars": {"NSE": schedule}, "listings": {LISTING: bars},
        "technical": {LISTING: {"sources": {"stock": {"instrument": INSTRUMENT,
                                                      "action_url": "https://example.test/actions"}}}},
    }


def build_packet(history, *, recovery_as_of=None):
    stock = {"listing": LISTING, "exchange": "NSE", "units": 1, "settled": 1}
    return rebalance_evidence.build([stock], history, {}, {}, {}, CUTOFF.isoformat(), {},
                                    recovery_as_of=recovery_as_of)[LISTING]


def test_bad_timestamps_are_isolated_and_conflicting_candles_disable_the_window():
    history = price_history()
    rows = history["listings"][LISTING]
    rows.extend([{**rows[-1], "as_of": "bad timestamp"},
                 {**rows[-1], "as_of": CUTOFF.replace(tzinfo=None).isoformat()},
                 {**rows[-1], "as_of": (CUTOFF - timedelta(minutes=10)).isoformat(), "close": 102},
                 {**rows[-1], "as_of": (CUTOFF + timedelta(days=1)).isoformat()}])

    assert build_packet(history)["price"] == 100

    rows.append({**rows[19], "close": 102, "url": "https://example.test/conflict"})
    packet = build_packet(history)
    assert packet["price"] is None
    assert packet["source_gaps"]["technical-short"] == "Conflicting daily observations"


def test_latest_close_observed_after_cutoff_requires_a_separate_recovery():
    history = price_history()
    observed = CUTOFF + timedelta(minutes=30)
    history["listings"][LISTING][-1]["received_at"] = observed.isoformat()

    original = build_packet(history)
    assert original["price"] is None
    assert "decision cutoff" in original["source_gaps"]["technical-short"]

    recovered = build_packet(history, recovery_as_of=observed)
    assert recovered["price"] == 100
    assert recovered["refs"]["technical-short"]["close_recovered_at"] == observed.isoformat()
    assert original["price"] is None


@pytest.mark.parametrize("change", [{"last_session": "2026-08-17"}, {"instrument_id": "INE000000000"},
                                    {"verified_listing": "BSE:OTHER"}])
def test_carry_does_not_reuse_a_close_from_a_different_session_or_instrument(change):
    old = build_packet(price_history())
    current = build_packet({**price_history(), "listings": {}})
    current.update(change)
    research = {"as_of": CUTOFF.isoformat(), "packets": {LISTING: current}}
    rebalance_readiness.merge_sources({"packets": {LISTING: old}}, research)
    assert current["price"] is None
    assert not current["allowed"]["technical-short"]


def test_same_instrument_and_session_preserve_provenance_on_carry_forward():
    old = build_packet(price_history())
    current = build_packet({**price_history(), "listings": {}})
    research = {"as_of": CUTOFF.isoformat(), "packets": {LISTING: current}}
    rebalance_readiness.merge_sources({"as_of": CUTOFF.isoformat(), "packets": {LISTING: old}}, research)
    assert current["price"] == 100
    assert current["carried_sources"]["technical-short"] == ["technical-short"]


def test_carry_does_not_hide_a_new_same_session_price_conflict():
    history = price_history()
    old = build_packet(history)
    rows = history["listings"][LISTING]
    rows.append({**rows[-1], "close": 102, "url": "https://example.test/conflict"})
    current = build_packet(history)
    research = {"as_of": CUTOFF.isoformat(), "packets": {LISTING: current}}

    rebalance_readiness.merge_sources({"as_of": CUTOFF.isoformat(), "packets": {LISTING: old}}, research)

    assert current["price"] is None
    assert current["allowed"]["technical-short"] == []
    assert current["allowed"]["cruxx"] == []


def test_us_collection_continues_and_returns_a_row_when_price_provider_fails(monkeypatch):
    listing = "NASDAQ:EXAMPLE"
    monkeypatch.setattr(us_market, "histories", AsyncMock(side_effect=httpx.ReadTimeout("timeout")))
    monkeypatch.setattr(us_market, "issuer_packets", AsyncMock(return_value={listing: {"documents": [{
        "as_of": CUTOFF.isoformat(), "url": "https://example.test/8k", "excerpt": "A dated filing."
    }]}}))
    manifest = {"as_of": CUTOFF.isoformat(), "stocks": [{"listing": listing, "exchange": "NASDAQ", "units": 0.125}]}

    result = asyncio.run(rebalance_us.collect(manifest))["packets"][listing]

    assert result["units"] == 0.125
    assert result["price"] is None
    assert result["allowed"]["cruxx"] == ["notice1"]


def test_completed_us_source_error_does_not_discard_healthy_listings():
    async def load(available):
        if not available:
            raise ValueError("Malformed provider record")
        return {"close": 10}

    async def results():
        tasks = {key: asyncio.create_task(load(key == "healthy")) for key in ("broken", "healthy")}
        return await us_market.source_results(tasks, timeout=1)

    assert asyncio.run(results()) == {"healthy": {"close": 10}}
