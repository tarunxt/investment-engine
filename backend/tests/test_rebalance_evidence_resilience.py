import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from app.domains.scorecards import rebalance_evidence, rebalance_filings, rebalance_readiness, rebalance_us, us_market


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
    assert recovered["price_evidence"]["vintage"] == "later_recovery"
    assert recovered["price_evidence"]["observed_at"] == observed.isoformat()
    assert original["price"] is None


def test_verified_close_can_be_shown_without_sufficient_trend_history():
    history = price_history()
    bar = {**history["listings"][LISTING][-1], "listing": LISTING, "isin": INSTRUMENT,
           "published_at": CUTOFF.isoformat()}
    history["listings"][LISTING] = [bar]

    packet = build_packet(history)

    assert packet["price"] is None
    assert not packet["allowed"]["technical-short"]
    assert packet["price_evidence"] == {"kind": "verified-close", "listing": LISTING, "instrument_id": INSTRUMENT,
        "market": "india", "currency": "INR", "as_of": CUTOFF.isoformat(), "session": str(CUTOFF.date()),
        "source_url": bar["url"], "adjustment_basis": "venue-raw", "price": 100.0,
        "observed_at": CUTOFF.isoformat(), "vintage": "point_in_time"}


@pytest.mark.parametrize("overrides", [{"listing": "BSE:EXAMPLE"}, {"isin": "INE000000000"},
    {"basis": "unverified-provider"}, {"published_at": (CUTOFF - timedelta(seconds=1)).isoformat()}])
def test_mismatched_identity_unverified_basis_and_premature_candles_have_no_receipt(overrides):
    history = price_history()
    history["listings"][LISTING][-1].update({"published_at": CUTOFF.isoformat(), **overrides})

    assert build_packet(history)["price_evidence"] is None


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


def test_us_rebalance_uses_verified_security_identity_for_bars_and_sec_issuer(monkeypatch):
    listing = "NASDAQ:EXAMPLE"
    identity = 'us:["SEC:1234:EXAMPLE","XNAS","common"]'
    schedule = {str(CUTOFF.date()): CUTOFF.isoformat()}
    candle = {**price_history()["listings"][LISTING][-1], "listing": listing, "security_identity": identity,
              "received_at": CUTOFF.isoformat(), "basis": "provider-split-adjusted"}
    history = AsyncMock(return_value=(schedule, {listing: {str(CUTOFF.date()): candle}}))
    issuers = AsyncMock(return_value={})
    monkeypatch.setattr(us_market, "histories", history)
    monkeypatch.setattr(us_market, "issuer_packets", issuers)
    manifest = {"as_of": CUTOFF.isoformat(), "stocks": [{"listing": listing, "identity": identity,
                                                        "exchange": "NASDAQ", "units": 0.125}]}

    packet = asyncio.run(rebalance_us.collect(manifest))["packets"][listing]

    assert history.await_args.kwargs["bottom_identities"] == {listing: identity}
    assert issuers.await_args.kwargs["expected_ciks"] == {listing: 1234}
    assert packet["price_evidence"]["instrument_id"] == identity
    assert packet["price_evidence"]["currency"] == "USD"


@pytest.mark.asyncio
async def test_filing_provider_rate_limit_is_reused_across_verified_issuers(monkeypatch):
    cache, state = AsyncMock(), {}
    cache.get.side_effect = state.get
    cache.set.side_effect = lambda key, value, **options: state.setdefault(key, value)
    request = httpx.Request("GET", "https://www.nseindia.com")
    response = httpx.Response(429, headers={"Retry-After": "90"}, request=request)
    nse = AsyncMock(side_effect=httpx.HTTPStatusError("rate limited", request=request, response=response))
    monkeypatch.setattr(rebalance_evidence, "filings", nse)

    _, first = await rebalance_filings.issuer_results(None, cache, INSTRUMENT, "FIRST", None, CUTOFF)
    _, second = await rebalance_filings.issuer_results(None, cache, "INE000000000", "SECOND", None, CUTOFF)

    assert "NSE HTTP 429" in first
    assert "NSE filing source is cooling down after a transient failure" in second
    nse.assert_awaited_once()
    cache.set.assert_any_await("rebalance:filing-pause:v1:NSE:429", "1", ex=90, nx=True)


@pytest.mark.asyncio
async def test_india_deadline_retains_archive_evidence_and_other_listings(monkeypatch):
    slow_key, slow_isin = "NSE:SLOW", "INE000000000"
    master = {LISTING: {"isin": INSTRUMENT}, slow_key: {"isin": slow_isin}}
    doc = {"kind": "results", "as_of": CUTOFF.isoformat(), "url": "https://example.test/statement", "facts": []}

    async def archive(cache, isin, ticker, cutoff):
        return ([doc] if isin == INSTRUMENT else []), False, "day", "history"

    async def stalled(*args, **kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(rebalance_evidence, "FILING_DEADLINE_SECONDS", 0.01)
    monkeypatch.setattr(rebalance_evidence, "technical_instruments", AsyncMock(return_value=master))
    monkeypatch.setattr(rebalance_evidence, "collect_history", AsyncMock(return_value={"notices": [], "calendars": {}}))
    monkeypatch.setattr(rebalance_evidence, "collect_news", AsyncMock(return_value={}))
    monkeypatch.setattr(rebalance_evidence, "archived_results", archive)
    monkeypatch.setattr(rebalance_evidence, "issuer_results", stalled)
    monkeypatch.setattr(rebalance_evidence, "redis_client", lambda: None)
    manifest = {"as_of": CUTOFF.isoformat(), "stocks": [{"listing": key, "exchange": "NSE", "units": 1} for key in master]}

    packets = (await rebalance_evidence.collect(manifest, "test"))["packets"]

    assert set(packets) == {LISTING, slow_key}
    assert packets[LISTING]["refs"]["filing1"] == doc
    assert "collection deadline" in packets[slow_key]["source_gaps"]["fundamentals-short"]


@pytest.mark.asyncio
async def test_us_long_public_history_can_prime_and_reuse_the_exact_short_window(monkeypatch):
    key = "NASDAQ:EXAMPLE"
    identity = 'us:["SEC:1234:EXAMPLE","XNAS","common"]'
    schedule = us_market.sessions(CUTOFF, 200)
    public = {day: {"kind": "daily_bar", "listing": key, "as_of": stamp, "open": 100,
                    "close": 100, "low": 98, "high": 102, "volume": 800, "feed": "yahoo-venue-chart",
                    "basis": "provider-split-adjusted",
                    "url": "https://query2.finance.yahoo.com/v8/finance/chart/EXAMPLE"}
              for day, stamp in schedule.items()}
    provider = AsyncMock(return_value=public)
    shared = {}

    async def read(keys, schedule, cutoff):
        return {listing: shared[name] for listing, name in keys.items() if name in shared}

    async def save(keys, schedule, fetched, cutoff):
        for listing, rows in fetched.items():
            if us_market.complete_public_window(listing, schedule, rows, cutoff):
                shared[keys[listing]] = rows

    monkeypatch.setattr(us_market, "read_bottom_prices", read)
    monkeypatch.setattr(us_market, "save_bottom_prices", save)
    monkeypatch.setattr(us_market, "history", provider)

    await us_market.histories([key], CUTOFF, 200, bottom_identities={key: identity})
    _, short = await us_market.histories([key], CUTOFF, 21, bottom_identities={key: identity})
    assert list(short[key]) == list(schedule)[-21:]
    provider.assert_awaited_once()

    short_key = us_market.bottom_price_cache_keys({key: identity}, us_market.sessions(CUTOFF, 21))[key]
    shared = {short_key: shared[short_key]}
    provider.return_value = {}
    _, still_known = await us_market.histories([key], CUTOFF, 200, bottom_identities={key: identity})
    assert still_known[key] == short[key]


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
