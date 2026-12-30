import asyncio
from datetime import datetime, timedelta, timezone
import json
from statistics import mean
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Response

from app.core.recovery import RecoveryMiddleware
from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing import store
from app.domains.dashboard.distribution_us import common_equity
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.runs.models import AutoRebalanceWorkflow
from app.domains.scorecards import board, router, screener_parameters_routes, screener_queries
from app.domains.scorecards import csv_import_identity, csv_scorecard, screener_manifest, universe
from app.domains.scorecards import screener_runs, storage, us_market, us_rule_screeners, workflow_screeners
from app.domains.scorecards import us_rule_recovery, us_technical
from app.domains.scorecards.csv_scorecard_themes import US_OG_CARDS
from app.domains.scorecards.discovery_provenance import row_provenance, saved_native_tiers
from app.domains.scorecards.final import SCORECARD_MEAN
from app.domains.scorecards.og_chart_advice import CHANNEL_HISTORY_SESSIONS, CHANNEL_POSITION_FIELD
from app.domains.scorecards.us_bottom_screener import eligible_listings
from app.domains.scorecards.us_rule_metrics import channel_metrics, price_metrics
from app.infrastructure.database.session import get_async_db
from test_auto_rebalance_audit_durability import anyio_backend, audit_db


@pytest.mark.anyio
async def test_partial_us_archive_reuses_only_same_session_exact_technical_inputs(monkeypatch):
    from app.domains.scorecards import market_archive, us_run_parameters
    from app.domains.scorecards.csv_scorecard_schema import US_INPUTS
    from app.domains.scorecards.run_parameter_coverage import missing_keys

    at = datetime.fromisoformat("2026-12-30T03:55:23+00:00")
    published = datetime.fromisoformat("2026-12-30T04:21:49+00:00")
    replay = datetime.fromisoformat("2026-12-30T08:55:23+00:00")
    listing = "NASDAQ:HELD"
    stock = {"listing": listing, "identity": 'us:["SEC:7:HELD","XNAS","HELD"]', "origin": "holding", "units": 1}
    fields = {"current price": (100, "USD"), "dma 50": (90, "USD"), "rsi": (65, "number"),
              "market capitalization": (1234567890, "USD")}
    cells = [fields.get(key, (None, None)) for key, _, _ in US_INPUTS]
    prior_rows = {listing: {"as_of": published.isoformat(), "reported_listing": listing,
                            "values": [value for value, _ in cells], "units": [unit for _, unit in cells]}}
    manifest = {"market": "us", "stocks": [stock], "run_parameters": {"sources": {}, "rows": {}}}
    previous = SimpleNamespace(id=11, manifest={**manifest, "run_parameters": {
        "rows": prior_rows, "csv": {"data_as_of": published.isoformat()}}})
    archive = AsyncMock(return_value={})
    monkeypatch.setattr(market_archive, "read_us_coherent_captures", archive)
    monkeypatch.setattr(market_archive, "read_bars", archive)

    recovered = (await us_run_parameters.recover_archived(None, manifest, {}, at, replay, [previous]))[listing]
    assert not missing_keys(recovered)
    assert recovered["technical_backfill"]["revision_id"] == previous.id
    assert recovered["technical_backfill"]["observed_at"] == published.isoformat()
    assert recovered["values"][1] is None
    archive.assert_not_awaited()

    previous.manifest["stocks"] = [{**stock, "identity": 'us:["SEC:8:HELD","XNAS","HELD"]'}]
    rejected = await us_run_parameters.recover_archived(None, manifest, {}, at, replay, [previous])
    assert missing_keys(rejected[listing])


@pytest.mark.anyio
async def test_legacy_basket_recovers_tier_only_from_exact_account_capture(audit_db):
    def capture(tier):
        return ActivityLog(user_id=7, resource_type=us_rule_screeners.RESOURCE, action=screener_runs.FINISHED,
                           details=json.dumps({"report": {"scans": {"base-reclaim": {"rows": [
                               {"identity": {"instrument": "NYSE:GE"}, "match_tier": tier},
                               {"identity": {"instrument": "NASDAQ:GE"}, "match_tier": "strict"},
                           ]}}}}))

    async with audit_db.sessions() as db:
        pinned, newer = capture("relaxed"), capture("strict")
        db.add_all([pinned, newer])
        await db.flush()
        ref = f"base-reclaim:{pinned.id}"
        refs = {ref: {"source": us_rule_screeners.SOURCE, "csv": {"data_as_of": "2026-12-11T16:00:00-05:00"}}}
        row = {"listing": "NYSE:GE", "screener_runs": [ref]}
        owned = await saved_native_tiers(db, 7, "indmoney_us", [row], refs)
        result, = row_provenance(row, refs, screener_queries.NAMES, "indmoney_us", owned)
        assert result["match_tier"] == "relaxed"
        assert result["capture_id"] == pinned.id
        assert result["href"].endswith(f"?capture=1&record={pinned.id}")
        other = await saved_native_tiers(db, 8, "indmoney_us", [row], refs)
        assert row_provenance(row, refs, {}, "indmoney_us", other)[0]["match_tier"] == "unavailable"


def test_us_metrics_use_one_consecutive_split_consistent_window():
    days = [str(day) for day in range(252)]
    rows = {day: {"close": 25 + i / 10, "high": 26 + i / 10, "low": 24 + i / 10, "volume": 100_000}
            for i, day in enumerate(days)}
    metrics = price_metrics(rows, days)
    assert metrics["low price"] == 24 and metrics["high price"] == 51.1
    assert metrics["dma 50"] > metrics["dma 200"] > 25
    assert metrics["volume 1month average"] == 100_000
    assert metrics["rsi"] == 100
    del rows[days[-3]]
    assert "dma 200" not in price_metrics(rows, days)
    rows[days[-1]]["feed"] = "alpaca-iex"
    assert price_metrics(rows, days)["volume"] is None


def tight_base_bars(schedule, last_close, *, floor=100):
    last = len(schedule) - 1
    return {
        day: {"open": close, "high": high, "low": low, "close": close, "volume": volume,
              "feed": "yahoo-venue-chart", "basis": "provider-split-adjusted", "as_of": stamp,
              "url": "https://query1.finance.yahoo.com/v8/finance/chart/ABC"}
        for i, (day, stamp) in enumerate(schedule.items())
        for close, high, low, volume in [
            (last_close, floor + 15, floor - 5, 150_000) if i == last else
            (floor + 2, floor + 4, floor + 1, 100_000) if i >= last - 7 else
            (floor + 4, floor + 8, floor, 200_000)
        ]
    }


def test_us_tight_base_channel_gates_strict_relaxed_and_custom_queries():
    now = datetime.fromisoformat("2026-12-12T14:00:00+00:00")
    schedule = us_market.sessions(now, CHANNEL_HISTORY_SESSIONS)
    close = next(reversed(schedule.values()))
    base = {"market capitalization": 5_000_000_000, "dma 50": 100, "dma 200": 95, "rsi": 55,
            "return over 1week": 1, "return over 1month": 4, "volume 1week average": 100_000,
            "volume 1month average": 180_000}

    def technical(last_close):
        rows = tight_base_bars(schedule, last_close)
        return {**base, "current price": last_close, **channel_metrics(rows, schedule)}

    unverified = tight_base_bars(schedule, 101)
    unverified[next(iter(schedule))]["feed"] = "alpaca-iex"
    assert channel_metrics(unverified, schedule) == {}
    del unverified[list(schedule)[-4]]
    assert channel_metrics(unverified, schedule) == {}
    assert technical(102)[CHANNEL_POSITION_FIELD] == 25
    assert technical(100)[CHANNEL_POSITION_FIELD] == 0
    wide = tight_base_bars(schedule, 101)
    for day in list(schedule)[-8:-1]:
        wide[day].update(high=109, low=100)
    assert channel_metrics(wide, schedule)["tight base chart fit"] == 0
    raw = {"NASDAQ:BOTTOM": technical(101), "NASDAQ:EDGE": technical(102),
           "NASDAQ:TOP": {**technical(107), "rsi": 45},
           "NASDAQ:RELAXED": {**technical(101), "rsi": 36},
           "NASDAQ:OUTSIDE": technical(102.01), "NASDAQ:BREAK": technical(99.90),
           "NASDAQ:WIDE": {**base, "current price": 101, **channel_metrics(wide, schedule)},
           "NASDAQ:UNVERIFIED": {**base, "current price": 101}}
    listings = [{"venue": "NASDAQ", "symbol": key.split(":")[1], "name": key,
                 "identity": {"instrument": key}} for key in raw]

    def captured(query, fallback=None):
        return us_rule_screeners.capture(query, listings, raw, close, now, set(), scan="tight-base",
                                         relaxed_query=fallback, channel=True)

    query = screener_queries.US_DEFAULTS["tight-base"]
    plan = screener_queries.us_run_queries({"tight-base": query})
    result = captured(query, plan["us_relaxed_queries"]["tight-base"])
    assert result["tight_base_policy"] == plan["tight_base_policy"]
    assert result["selection"]["shortfall"] == 22
    assert [(row["symbol"], row["match_tier"]) for row in result["rows"]] == [
        ("BOTTOM", "strict"), ("EDGE", "strict"), ("RELAXED", "relaxed"),
    ]
    assert result["rows"][0]["tight_base_chart"]["metrics"]["channel_low"] == 100
    assert "126 day channel position <= 25" in result["query"]
    assert "126 day channel position <= 25" in result["selection"]["relaxed_query"]
    assert result["missing_counts"] == {CHANNEL_POSITION_FIELD: 1, "tight base chart fit": 1}
    custom = captured("Current price > 1 OR RSI > 90")
    assert [row["symbol"] for row in custom["rows"]] == ["BOTTOM", "EDGE", "RELAXED"]

    reference = "tight-base:1"
    chart = result["rows"][0]["tight_base_chart"]
    stock = {"listing": "NASDAQ:BOTTOM", "sources": [], "screener_runs": [reference],
             "csv_inputs": {reference: {"tight_base_chart": chart}}}
    manifest = {
        "market": "us", "stocks": [stock, {"listing": "NASDAQ:SWING", "sources": [20], "screener_runs": []}],
        "screener_runs": {reference: {"tight_base_policy": result["tight_base_policy"]}, "swing:2": {"jobs": [20]}},
    }
    card = csv_scorecard.CHANNEL_CARD
    assert screener_manifest.project(manifest, card)["stocks"] == [stock]
    manifest["screener_runs"][reference].clear()
    assert len(screener_manifest.project(manifest, card)["stocks"]) == 2


@pytest.mark.anyio
async def test_tight_base_channel_reuses_the_native_daily_history_batch(monkeypatch):
    now = datetime.fromisoformat("2026-12-12T14:00:00+00:00")
    schedule = us_market.sessions(now, us_rule_screeners.SESSION_COUNT)
    listings = [
        {"venue": "NASDAQ", "symbol": symbol, "identity": {
            "instrument": f"NASDAQ:{symbol}", "symbol": symbol, "listing_mic": "XNAS",
            "security_id": f"SEC:{index}:{symbol}", "share_class": symbol,
        }}
        for index, symbol in enumerate(("BOTTOM", "TOP"), 1)
    ]
    histories = AsyncMock(return_value=(schedule, {
        "NASDAQ:BOTTOM": tight_base_bars(schedule, 101),
        "NASDAQ:TOP": tight_base_bars(schedule, 107),
    }))
    facts = AsyncMock(return_value={})
    monkeypatch.setattr(us_rule_screeners, "histories", histories)
    monkeypatch.setattr(us_rule_screeners, "issuer_packets", facts)

    await us_rule_screeners.collect(7, listings, now, {"tight-base": "Current price > 5"}, channel=True)

    histories.assert_awaited_once()
    assert histories.await_args.args[2] == 252
    assert histories.await_args.kwargs["verified_roster"] == {row["identity"]["instrument"]: row["identity"] for row in listings}
    facts.assert_awaited_once()
    assert facts.await_args.args[0] == ["NASDAQ:BOTTOM"]


def test_rule_coverage_distinguishes_gaps_from_recovered_inputs():
    now = datetime.fromisoformat("2026-12-10T14:00:00+00:00")
    schedule = us_market.sessions(now, 23)
    keys = list(schedule)
    close = schedule[keys[-1]]
    added = keys[-3]
    listing = {"venue": "NASDAQ", "symbol": "ABC", "name": "ABC Inc", "identity": {"instrument": "NASDAQ:ABC"}}
    key = listing["identity"]["instrument"]
    rows = {day: {"close": 25 + i / 10, "high": 26 + i / 10, "low": 24 + i / 10, "volume": 100_000,
                  "feed": "yahoo-venue-chart"} for i, day in enumerate(keys)}
    archive = {day: row for day, row in rows.items() if day != added}
    prior = price_metrics(archive, keys)
    coverage = {"days": keys, "bars": {key: archive}}
    query = "Return over 1week > 0 AND Volume 1month average > 50000"
    incomplete = us_rule_screeners.capture(query, [listing], {key: prior}, close, now, set(), coverage)
    assert incomplete["status"] == "partial"
    assert incomplete["unassessed_listings"] == 1
    assert incomplete["listing_coverage"][0]["missing_sessions"] == [added]
    coverage.update(bars={key: rows}, archive={key: archive}, previous={key: prior})
    restored = us_rule_screeners.capture(query, [listing], {key: price_metrics(rows, keys)},
                                         close, now, set(), coverage)
    assert restored["status"] == "completed"
    assert restored["total"] == 1
    assert restored["listing_coverage"] == [{
        "listing": key, "missing_fields": [], "missing_sessions": [], "iex_volume": False,
        "source": "yahoo-venue-chart", "restored_fields": ["return over 1week", "volume 1month average"],
        "backfilled_sessions": [added],
    }]
    rejected = us_rule_screeners.capture(
        f"Current price < 10 AND {query}", [listing], {key: prior}, close, now, set(), {"bars": {}},
        previous_coverage={key: incomplete["listing_coverage"][0]},
    )
    assert rejected["unassessed_listings"] == 0 and rejected["listing_coverage"] == []
    assert incomplete["listing_coverage"][0]["missing_sessions"] == [added]


def test_us_equity_universe_filters_registered_debt_issue_names():
    assert not common_equity({"name": "Comcast Holdings ZONES", "cap": 1_000_000_000})
    assert not common_equity({"name": "Exchangeable Subordinated Debentures due 2029", "cap": 1_000_000_000})
    assert common_equity({"name": "Zones Inc. Common Stock", "cap": 1_000_000_000})


def test_rule_capture_has_its_own_market_cap_universe_limit():
    today = datetime.fromisoformat("2026-12-10").date()
    directory = {f"NASDAQ:S{i}": [{"venue": "NASDAQ", "symbol": f"S{i}", "as_of": today.isoformat(),
                                   "name": f"Company {i} Common Stock", "cap": 1_000_000_000 + i}]
                 for i in range(1, 511)}
    issuers = {key: i for i, key in enumerate(directory, 1)}
    assert len(eligible_listings(directory, issuers, today)) == 100
    universe = eligible_listings(directory, issuers, today, limit=us_rule_screeners.UNIVERSE_LIMIT)
    assert len(universe) == 500
    assert [universe[0]["symbol"], universe[-1]["symbol"]] == ["S510", "S11"]


@pytest.mark.parametrize("scan,weak_rsi,strong_rsi", [
    ("trend-pullback", 41, 44), ("tight-base", 36, 37), ("base-reclaim", 39, 42),
])
def test_rule_capture_keeps_strict_matches_and_ranks_the_relaxed_top_up(scan, weak_rsi, strong_rsi):
    now = datetime.fromisoformat("2026-12-10T14:00:00+00:00")
    close = next(reversed(us_market.sessions(now, 1).values()))
    strict = screener_queries.US_DEFAULTS[scan]
    fallback = screener_queries.US_RELAXED[scan]
    base = {"current price": 104, "market capitalization": 5_000_000_000, "dma 50": 103, "dma 200": 99,
            "low price": 85, "high price": 125, "volume 1month average": 100_000, "volume 1week average": 78_000,
            "return over 1week": 2, "return over 1month": 4, "rsi": 55, "macd": 1.1, "macd previous day": 0.8}
    raw = {f"NASDAQ:R{i:02}": {**base, "rsi": weak_rsi} for i in range(30)}
    raw["NASDAQ:R99"] = {**base, "rsi": strong_rsi}
    raw["NASDAQ:STRICT"] = base
    raw["NASDAQ:ILLIQUID"] = {**base, "volume 1month average": 50_000}
    raw["NASDAQ:UNVERIFIED"] = {field: value for field, value in base.items() if field != "current price"}

    def capture(values):
        listings = [{"venue": "NASDAQ", "symbol": key.split(":")[1], "name": key,
                     "identity": {"instrument": key}} for key in values]
        return us_rule_screeners.capture(strict, listings, values, close, now, set(),
                                        scan=scan, relaxed_query=fallback)

    result = capture(raw)
    assert result["selection"] == {"target": 25, "minimum_target": 10, "strict_matches": 1, "relaxed_matches": 24,
                                   "shortfall": 0, "minimum_shortfall": 0, "relaxed_query": fallback,
                                   "watchlist_count": 0, "watchlist": []}
    expected = ["STRICT", *(f"R{i:02}" for i in range(24))] if scan == "tight-base" else ["STRICT", "R99", *(f"R{i:02}" for i in range(23))]
    assert [row["symbol"] for row in result["rows"]] == expected
    assert [row["match_tier"] for row in result["rows"]] == ["strict"] + ["relaxed"] * 24
    assert result["unassessed_listings"] == 1
    assert capture({"NASDAQ:STRICT": base})["selection"]["shortfall"] == 24

    enough = capture({**raw, **{f"NASDAQ:S{i:02}": base for i in range(25)}})
    assert enough["total"] == enough["selection"]["strict_matches"] == 26
    assert enough["selection"]["relaxed_matches"] == 0


def test_us_relaxation_preserves_custom_and_india_queries():
    scan = "trend-pullback"
    strict = screener_queries.US_DEFAULTS[scan]
    assert screener_queries.us_run_queries({scan: strict.lower().replace("\n", " ")})["us_relaxed_queries"] == {
        scan: screener_queries.US_RELAXED[scan],
    }
    assert screener_queries.us_run_queries({scan: strict + " AND RSI < 60"})["us_relaxed_queries"] == {}
    assert screener_queries.us_run_queries({scan: screener_queries.DEFAULTS[scan]})["us_relaxed_queries"] == {}


def test_listing_date_separates_pre_ipo_history_from_missing_candles():
    now = datetime.fromisoformat("2026-12-10T14:00:00+00:00")
    schedule = us_market.sessions(now, 252)
    days = list(schedule)
    trading_days = days[-14:]
    first = trading_days[0]
    times = [int(datetime.fromisoformat(schedule[day]).timestamp()) for day in trading_days]
    listing = "NASDAQ:NEW"
    chart = {"meta": {"currency": "USD", "exchangeName": "NMS", "symbol": "NEW", "instrumentType": "EQUITY",
                      "firstTradeDate": times[0]}, "timestamp": times,
             "indicators": {"quote": [{"open": [10] * 14, "high": [11] * 14, "low": [9] * 14,
                                       "close": [10] * 14, "volume": [60_000] * 14}]}}
    starts = {}
    rows = us_market.chart_records(chart, listing, now, schedule, "https://query1.finance.yahoo.com/v8/finance/chart/NEW",
                                   first_trades=starts)
    assert starts == {listing: first}
    raw = price_metrics(rows, days)
    rule = screener_queries.compile_us_query("High price > Current price AND RSI > 48")
    report = us_rule_screeners.listing_coverage(listing, raw, rule, ["high price", "rsi"],
                                               {"days": days, "bars": {listing: rows}, "first_trades": starts})
    assert report["missing_sessions"] == []
    assert report["history_wait"] == {"first_trade": first, "completed": 14, "required": 252}
    del rows[trading_days[2]]
    report = us_rule_screeners.listing_coverage(listing, raw, rule, ["high price", "rsi"],
                                               {"days": days, "bars": {listing: rows}, "first_trades": starts})
    assert report["missing_sessions"] == [trading_days[2]]


def test_base_reclaim_excludes_new_listing_only_when_all_available_sessions_are_captured():
    now = datetime.fromisoformat("2026-12-10T14:00:00+00:00")
    schedule = us_market.sessions(now, 252)
    days = list(schedule)
    key = "NASDAQ:NEW"
    listing = {"venue": "NASDAQ", "symbol": "NEW", "name": "New Inc", "identity": {"instrument": key}}
    rows = {day: {"close": 20 + i / 10, "high": 21 + i / 10, "low": 19 + i / 10,
                  "volume": 170_000, "feed": "yahoo-venue-chart"} for i, day in enumerate(days[-14:])}
    evidence = {"days": days, "bars": {key: rows}, "first_trades": {key: days[-14]}}
    query = screener_queries.US_DEFAULTS["base-reclaim"]

    def run(text=query):
        raw = {**price_metrics(rows, days), "market capitalization": 500_000_000}
        return us_rule_screeners.capture(text, [listing], {key: raw}, schedule[days[-1]], now, set(), evidence)

    result = run()
    assert result["status"] == "completed" and result["error"] is None
    assert result["total"] == result["unassessed_listings"] == 0
    assert result["history_ineligible_listings"] == 1 and result["missing_counts"] == {}
    coverage = result["listing_coverage"][0]
    assert coverage["missing_fields"] == coverage["missing_sessions"] == []
    assert coverage["history_wait"] == {
        "first_trade": days[-14], "completed": 14, "required": 252,
        "fields": ["dma 50", "high price", "low price", "macd", "macd previous day", "rsi", "volume 1month average"],
    }

    alternate = run("(High price > 5 AND DMA 50 > 5) OR Current price > 5")
    assert alternate["total"] == 1 and alternate["history_ineligible_listings"] == 0
    mixed = run("High price > 5 OR Debt to equity < 1")
    assert mixed["status"] == "partial" and mixed["history_ineligible_listings"] == 0
    assert run("High price > 5 OR Current price / 0 > 1")["status"] == "partial"

    evidence["first_trades"] = {}
    assert run()["status"] == "partial"
    evidence["first_trades"] = {key: days[-14]}

    missing = days[-8]
    candle = rows.pop(missing)
    incomplete = run()
    assert incomplete["status"] == "partial" and incomplete["history_ineligible_listings"] == 0
    assert incomplete["listing_coverage"][0]["missing_sessions"] == [missing]
    rows[missing] = candle
    assert run()["status"] == "completed"

    for row in rows.values():
        row["feed"] = "alpaca-iex"
    limited = run()
    assert limited["status"] == "partial" and limited["listing_coverage"][0]["iex_volume"]


@pytest.mark.anyio
async def test_og_preserves_consolidated_volume_and_prefers_the_contiguous_window(monkeypatch):
    now = datetime.fromisoformat("2026-12-10T14:00:00+00:00")
    schedule = us_market.sessions(now, 8)
    keys = list(schedule)
    listing = "NASDAQ:ABC"
    identity = 'us:["SEC:1:ABC","XNAS","ABC"]'
    quote = {"basis": "provider-split-adjusted", "feed": "yahoo-venue-chart", "volume": 200_000}
    gaps = {day: quote for day in keys if day != keys[-2]}
    tail = {day: quote for day in keys[-5:]}
    monkeypatch.setattr(us_market.market_archive, "read_cached", AsyncMock(return_value={listing: gaps}))
    write = AsyncMock(return_value=1)
    monkeypatch.setattr(us_market.market_archive, "write_cached", write)
    monkeypatch.setattr(us_market, "history", AsyncMock(return_value=tail))
    # The shorter public window joins on identical observations; SIP is unnecessary.
    fallback = AsyncMock()
    monkeypatch.setattr(us_technical, "alpaca_history", fallback)
    baseline = {}
    _, selected = await us_market.histories([listing], now, len(keys), owner=7, identities={listing: identity},
                                           rule_inputs=True, archive_stats={}, prior_public=baseline)
    assert selected[listing].keys() == schedule.keys()
    assert baseline[listing] == gaps
    assert write.await_args.args[-1][listing].keys() == {keys[-2]}
    fallback.assert_not_called()

    # A different price basis cannot be merged. Try the full-market fallback while
    # retaining an available consolidated close if that source is unavailable.
    fresh = {day: {**row, "basis": "nasdaq-continuous", "feed": "nasdaq-history"} for day, row in tail.items()}
    monkeypatch.setattr(us_market, "history", AsyncMock(return_value=fresh))
    fallback.return_value = {}
    _, selected = await us_market.histories([listing], now, len(keys), owner=7, identities={listing: identity},
                                           rule_inputs=True, archive_stats={})
    assert list(selected[listing]) == keys[-5:]
    assert fallback.await_count == 1 and fallback.await_args.kwargs["feed"] == "sip"


@pytest.mark.anyio
async def test_sip_only_requests_eligible_exact_historical_listings(monkeypatch):
    listing = "NASDAQ:ABC"
    identity = 'us:["SEC:1:ABC","XNAS","ABC"]'
    rows = [{"instrument": listing, "symbol": "ABC", "security_id": "SEC:1:ABC",
             "listing_mic": "XNAS", "share_class": "ABC", "vendor_symbol": "ABC"}]
    monkeypatch.setattr(us_technical.alpaca_quotes, "configured_for", lambda owner: owner == 7)
    monkeypatch.setattr(us_technical.alpaca_quotes, "read_verified_listings", lambda _: {"listings": rows})
    monkeypatch.setenv("ALPACA_DATA_KEY_ID", "test-key")
    monkeypatch.setenv("ALPACA_DATA_SECRET_KEY", "test-secret")
    close = datetime.fromisoformat("2026-12-09T16:00:00-05:00")
    closes = {close.date(): close}
    requests = []

    def transport(request):
        requests.append(request)
        return httpx.Response(200, json={"bars": {"ABC": [
            {"t": "2026-12-09T05:00:00Z", "o": 5, "h": 7, "l": 4, "c": 6, "v": 200_000},
        ]}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        now = close + timedelta(minutes=20)
        assert not await us_technical.alpaca_history(client, 7, [listing], close, closes, feed="sip",
                                                     identities={listing: identity})
        assert not await us_technical.alpaca_history(client, 7, [listing], now, closes, feed="sip",
                                                     identities={listing: identity.replace("SEC:1", "SEC:2")})
        result = await us_technical.alpaca_history(client, 7, [listing], now, closes, feed="sip",
                                                  identities={listing: identity})
        recovered = await us_technical.alpaca_history(client, 7, [listing], close, closes, feed="sip",
                                                     identities={listing: identity}, data_available_at=now)
    assert len(requests) == 2 and all(request.url.params["feed"] == "sip" for request in requests)
    assert all(datetime.fromisoformat(request.url.params["end"]) == close + timedelta(minutes=4) for request in requests)
    assert recovered == result
    assert result[listing][close.date()]["volume"] == 200_000


@pytest.mark.anyio
async def test_wide_capture_uses_batch_prices_before_public_symbol_requests(monkeypatch):
    close = datetime.fromisoformat("2026-12-22T16:00:00-05:00")
    now = close + timedelta(minutes=20)
    schedule = us_market.sessions(now, 2)
    listings = [f"NASDAQ:STOCK{number:03}" for number in range(500)]
    identities = {key: f'us:["SEC:{index}","XNAS","{key}"]' for index, key in enumerate(listings)}
    archive, gap = listings[:2]
    prices = {day: {"as_of": stamp, "basis": "provider-split-adjusted", "feed": "yahoo-venue-chart", "close": 10, "volume": 200_000}
              for day, stamp in schedule.items()}
    monkeypatch.setattr(us_market.market_archive, "read_cached", AsyncMock(return_value={archive: prices}))
    monkeypatch.setattr(us_market.market_archive, "write_cached", AsyncMock(return_value=1))
    public = AsyncMock(return_value=prices)
    monkeypatch.setattr(us_market, "history", public)
    payload = {datetime.fromisoformat(stamp).date(): {"as_of": stamp, "close": 11, "volume": 200_000} for stamp in schedule.values()}
    batch = AsyncMock(return_value={key: payload for key in listings[2:]})
    monkeypatch.setattr(us_technical, "alpaca_history", batch)

    stats = {}
    _, bars = await us_market.histories(listings, now, 2, owner=7, identities=identities, archive_stats=stats,
                                       rule_inputs=True, observed_at=now)
    assert all(tuple(observations) == tuple(schedule) for observations in bars.values())
    batch.assert_awaited_once()
    assert batch.await_args.args[2] == set(listings) - {archive}
    assert batch.await_args.kwargs["discover_verified"] is True
    public.assert_awaited_once()
    assert public.await_args.args[1] == gap
    assert bars[archive] == prices
    assert {row["feed"] for row in bars[listings[-1]].values()} == {"alpaca-sip"}
    assert stats["supplemental_history_requests"] == 1


@pytest.mark.anyio
async def test_wide_alpaca_batch_retains_pages_when_overall_deadline_expires(monkeypatch):
    close = datetime.fromisoformat("2026-12-22T16:00:00-05:00")
    now = close + timedelta(minutes=20)
    listings = {}
    identities = {}
    for i in range(500):
        symbol = f"TEST{i:03}"
        key = f"NASDAQ:{symbol}"
        security = f"SEC:{i}:{symbol}"
        listings[key] = dict(instrument=key, symbol=symbol, security_id=security, listing_mic="XNAS",
                             share_class=symbol, vendor_symbol=symbol)
        identities[key] = f'us:["{security}","XNAS","{symbol}"]'
    monkeypatch.setattr(us_technical.alpaca_quotes, "configured_for", lambda owner: owner == 7)
    monkeypatch.setattr(us_technical.alpaca_quotes, "read_verified_listings", lambda _: {"listings": []})
    monkeypatch.setattr(us_technical.alpaca_quotes, "resolve_display_listings", AsyncMock(return_value=listings))
    monkeypatch.setattr(us_technical, "RULE_BATCH_TIMEOUT", .25)
    monkeypatch.setenv("ALPACA_DATA_KEY_ID", "test-key")
    monkeypatch.setenv("ALPACA_DATA_SECRET_KEY", "test-secret")
    schedule = us_market.sessions(now, 252)
    closes = {datetime.fromisoformat(stamp).date(): datetime.fromisoformat(stamp) for stamp in schedule.values()}
    requests = []

    async def transport(request):
        params = request.url.params
        requests.append(params)
        if params.get("page_token"):
            await asyncio.Event().wait()
        symbols = params["symbols"].split(",")
        candle = dict(t="2026-12-22T05:00:00Z", o=10, h=11, l=9, c=10, v=1000)
        return httpx.Response(200, json={"bars": {symbol: [candle] for symbol in symbols},
                                         "next_page_token": "slow" if "TEST000" in symbols else None})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        bars = await us_technical.alpaca_history(client, 7, listings, close, closes, feed="sip",
                                                 identities=identities, discover_verified=True, data_available_at=now)
    assert bars.keys() == listings.keys()
    assert all(list(rows) == [close.date()] for rows in bars.values())
    assert len(requests) == 14
    assert all(params["limit"] == "10000" for params in requests)
    assert all(params["asof"] == close.date().isoformat() for params in requests)


@pytest.mark.anyio
async def test_wide_public_capture_skips_rate_limited_sources_until_next_attempt():
    now = datetime.fromisoformat("2026-12-22T17:00:00-05:00")
    schedule = us_market.sessions(now, 2)
    requests = []

    def transport(request):
        requests.append(request.url.host)
        return httpx.Response(429)

    limited = set()
    telemetry = {"public_archive_http_requests": 0}
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        for listing in ("NASDAQ:FIRST", "NASDAQ:SECOND"):
            assert await us_market.history(client, listing, now, schedule, rule_inputs=True, telemetry=telemetry,
                                           limited_sources=limited) == {}
    assert requests == ["query2.finance.yahoo.com", "api.nasdaq.com"]
    assert telemetry["provider_outcomes"] == {"yahoo_chart": {"http_429": 1}, "nasdaq_history": {"http_429": 1}}


@pytest.mark.anyio
@pytest.mark.parametrize("directory_retry", [False, True])
async def test_standalone_refresh_reuses_worker_without_a_workflow_revision(audit_db, monkeypatch, directory_retry):
    owner = SimpleNamespace(id=7)
    close = next(reversed(us_market.sessions(datetime.now(timezone.utc), 1).values()))
    key = "NASDAQ:ABC"
    listing = {"venue": "NASDAQ", "symbol": "ABC", "name": "ABC Inc", "identity": {"instrument": key}}
    async def first_failure(*args, **kwargs):
        from app.domains.scorecards.us_rule_directory import DirectoryUnavailable
        kwargs["receipt"].update(status="failed", sources={"Nasdaq/NASDAQ": [{"attempt":1,"status":"timeout"}]})
        raise DirectoryUnavailable("US listing universe unavailable; no trusted complete snapshot.")
    async def load_universe(*args, **kwargs):
        if directory_retry and universe.await_count == 1:
            return await first_failure(*args, **kwargs)
        kwargs["receipt"].clear()
        kwargs["receipt"].update(status="live")
        return [listing], set()
    universe = AsyncMock(side_effect=load_universe)
    monkeypatch.setattr(us_rule_screeners, "current_universe", universe)
    async def collect(_, listings, cutoff, *args, evidence, **kwargs):
        evidence.update(window_quality={key: (1, 1)}, bars={}, provider_stats={})
        return close, {key: {"current price": 45}}

    monkeypatch.setattr(us_rule_screeners, "collect", collect)
    monkeypatch.setattr(us_rule_recovery, "RETRY_DELAYS", (0,) if directory_retry else ())
    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    app = FastAPI()
    app.add_middleware(RecoveryMiddleware)
    app.include_router(us_rule_screeners.us_router)
    app.state.screener_wake = asyncio.Event()
    app.dependency_overrides[get_current_user] = lambda: owner

    async def session():
        async with audit_db.sessions() as db:
            yield db

    app.dependency_overrides[get_async_db] = session
    refresh = "/runs/scorecards/indmoney_us/screeners/capture-refresh"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(refresh)
        assert response.status_code == 202
        first = response.json()
        assert first == (await client.post(refresh)).json()
        assert set(first["scans"]) == set(screener_queries.NAMES)
        assert set(first["scans"].values()) == {"queued"}
        assert first["outputs"] == {}
        assert (await client.get(refresh)).json() == first
        assert (await client.post(refresh + "/orders")).status_code == 503
    job = await screener_runs.claim(audit_db.sessions)
    assert job[2]["us_relaxed_queries"] == screener_queries.US_RELAXED
    await screener_runs.execute(audit_db.sessions, *job)
    if directory_retry:
        # The first failure remains queued on the same free capture. Stop
        # after one verification sweep so a partial chart stays explicit.
        monkeypatch.setattr(us_rule_recovery, "RETRY_DELAYS", ())
        retry_job = await screener_runs.claim(audit_db.sessions)
        assert retry_job[0] == job[0] and retry_job[2]["decision_at"] == job[2]["decision_at"]
        await screener_runs.execute(audit_db.sessions, *retry_job)
        assert universe.await_count == 2
    assert universe.await_args.kwargs["limit"] == 500
    async with audit_db.sessions() as db:
        saved = await us_rule_screeners.read_refresh(db, owner)
        assert saved["id"] == first["id"] and set(saved["scans"].values()) == {"partial"}
        assert {scan: output["status"] for scan, output in saved["outputs"].items()} == saved["scans"]
        assert saved["outputs"]["base-reclaim"]["id"] == first["id"]
        assert await us_rule_screeners.read_refresh(db, SimpleNamespace(id=8)) is None
        row = await screener_runs.latest_run(db, owner.id, us_rule_screeners.RESOURCE)
        assert row.resource_id is None
        capture = await us_rule_screeners.saved_capture("trend-pullback", row.id, db, owner)
        assert capture["unassessed_listings"] == 1
        assert capture["selection"]["shortfall"] == 25


@pytest.mark.anyio
async def test_us_price_gap_retries_only_the_missing_listing_on_the_same_close(audit_db, monkeypatch):
    owner, market = SimpleNamespace(id=7), "indmoney_us"
    listings = [{"venue": "NASDAQ", "symbol": symbol, "name": symbol,
                 "identity": {"instrument": f"NASDAQ:{symbol}"}} for symbol in ("AAPL", "MSFT")]
    universe = AsyncMock(return_value=(listings, set()))
    monkeypatch.setattr(us_rule_screeners, "read_universe", universe)
    checked = []

    async def collect(_, requested, cutoff, queries, *, evidence, **kwargs):
        instruments = [entry["identity"]["instrument"] for entry in requested]
        checked.append((instruments, cutoff))
        close = us_rule_recovery.market_close(cutoff)
        available = instruments if len(checked) == 2 else ["NASDAQ:AAPL"]
        evidence.update(days=[close[:10]], bars={key: {} for key in instruments},
                        window_quality={key: (int(key in available), int(key in available)) for key in instruments},
                        provider_stats={"provider_outcomes": {"nasdaq_history": {"http_429": 1}}} if len(checked) == 1 else {})
        return close, {key: {"current price": 45} if key in available else {} for key in instruments}

    monkeypatch.setattr(us_rule_screeners, "collect", collect)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=asyncio.Event())))
    async with audit_db.sessions() as db:
        run = AutoRebalanceWorkflow(user_id=owner.id, portfolio=market, sequence=160, label="US OG", status="running")
        db.add(run)
        store.append(db, owner.id, screener_queries.action("csv", "us"), {"query": "Current price > 5"})
        await db.commit()
        run_id = run.id
        await workflow_screeners.start_workflow_runs(160, request, db, owner,
            workflow_screeners.ScreenSelection(screen_ids=["csv"], us_rule_capture=True), market)
    first = await screener_runs.claim(audit_db.sessions)
    await screener_runs.execute(audit_db.sessions, *first)
    async with audit_db.sessions() as db:
        result = (await workflow_screeners.outputs(db, owner.id, run_id))["csv"]
        assert result["status"] == "queued" and result["price_recovery"]["latest_close_missing"] == 1
        with pytest.raises(HTTPException, match="verified US closing prices"):
            await screener_manifest.publish_us_with_screeners(db, owner.id, await db.get(AutoRebalanceWorkflow, run_id), None)
        row = await db.get(ActivityLog, first[0])
        row.details = json.dumps({**json.loads(row.details), "retry_at": None})
        await db.commit()
    second = await screener_runs.claim(audit_db.sessions)
    await screener_runs.execute(audit_db.sessions, *second)
    await screener_runs.execute(audit_db.sessions, *first)
    assert checked == [(["NASDAQ:AAPL", "NASDAQ:MSFT"], checked[0][1]), (["NASDAQ:MSFT"], checked[0][1])]
    assert universe.await_count == 1
    async with audit_db.sessions() as db:
        saved = await us_rule_screeners.saved_capture("csv", first[0], db, owner)
        assert saved["valid"] == 2 and saved["unassessed_listings"] == 0
        assert len(saved["price_history_checks"]) == 2
        assert saved["price_history_checks"][0]["provider_stats"]["provider_outcomes"]["nasdaq_history"] == {"http_429": 1}


def test_rule_retry_includes_real_fundamental_gaps_not_verified_history_ineligibility():
    scans = {"trend-pullback": {"listing_coverage": [
        {"listing": "NASDAQ:CAP", "missing_fields": ["market capitalization"]},
        {"listing": "NASDAQ:FILING", "missing_fields": ["price to earning"]},
        {"listing": "NASDAQ:BARS", "missing_fields": ["dma 200"]},
        {"listing": "NASDAQ:IPO", "missing_fields": [], "history_wait": {"required": 200}},
    ]}}
    assert us_rule_recovery.pending_rule_inputs(scans) == {"NASDAQ:CAP", "NASDAQ:FILING", "NASDAQ:BARS"}


def test_cap_repair_is_identity_and_cutoff_scoped():
    def row(symbol, cap, day, security="same"):
        return {"identity": {"instrument": "NASDAQ:"+symbol, "security_id": security},
                "cap": cap, "as_of": day}
    original = [row("A", 10, "2026-12-17"), row("B", 20, "2026-12-18"),
                row("C", None, "2026-12-17"), row("D", None, "2026-12-17")]
    fresh = [row("A", 11, "2026-12-18"), row("B", 30, "2026-12-18"),
             row("C", 40, "2026-12-22"), row("D", 50, "2026-12-18", "different"),
             row("E", 60, "2026-12-18")]
    us_rule_recovery.refresh_cap_metadata(original, fresh, "2026-12-18T16:00:00-05:00",
                                         datetime.fromisoformat("2026-12-21T09:00:00-05:00"))
    assert [entry["cap"] for entry in original] == [11, 20, None, None]
    assert len(original) == 4


def test_weaker_price_retry_keeps_prices_and_repairs_fundamentals():
    key = "NASDAQ:A"
    data = {"values": {key: {"current price": 10, "market capitalization": None}},
            "window_quality": {key: (252, 252)}}
    evidence = {"bars": {key: {}}, "window_quality": {key: (20, 20)}}
    fresh = {key: {"current price": 15, "market capitalization": 100, "price to earning": 20}}
    result = us_rule_recovery.keep_verified_values(data, fresh, evidence)
    assert result[key] == {"current price": 10, "market capitalization": 100, "price to earning": 20}


@pytest.mark.anyio
async def test_closing_archive_starts_once_after_data_delay(audit_db, monkeypatch):
    monkeypatch.setattr(us_rule_recovery.closing_edition, "publisher", AsyncMock(return_value=7))
    close = datetime.fromisoformat("2026-12-15T16:00:00-05:00")
    assert not await us_rule_recovery.queue_closing_archive(audit_db.sessions, close + timedelta(minutes=8))
    assert await us_rule_recovery.queue_closing_archive(audit_db.sessions, close + timedelta(minutes=20))
    assert not await us_rule_recovery.queue_closing_archive(audit_db.sessions, close + timedelta(minutes=25))
    assert not await us_rule_recovery.queue_closing_archive(audit_db.sessions, close + timedelta(hours=23))
    job = await screener_runs.claim(audit_db.sessions)
    assert job[2]["market_as_of"] == close.isoformat()
    assert job[2]["closing_archive"]
    assert await screener_runs.claim(audit_db.sessions) is None


@pytest.mark.anyio
async def test_completed_rule_recheck_publishes_a_child_with_frozen_weights(audit_db, monkeypatch):
    from sqlalchemy import select
    from app.domains.runs.router import _stage_response
    from app.domains.scorecards import csv_scorecard_runs, og_saved_recovery, run_parameter_work
    from app.domains.scorecards import screener_parameters as parameters
    from app.domains.scorecards.csv_scorecard_schema import headers_for
    from app.domains.scorecards.universe_scope import FULL_UNIVERSE
    from test_run_screener_parameters import stock

    owner, market = SimpleNamespace(id=7), "indmoney_us"
    stamp = datetime.fromisoformat("2026-12-16T06:50:00+00:00")
    candidate = stock("NASDAQ", "AXON", origin="holding", units=2)
    candidate.update(exchange="NASDAQ", symbol="AXON", currency="USD", value=200, price=100, weight=50, settled=2)
    other = {**candidate, "listing": "NASDAQ:TEST", "symbol": "TEST", "name": "Test"}
    manifest = {"market": "us", "sequence": 160, "strategy": "og", "snapshot_at": stamp.isoformat(), "snapshot_id": 1,
                "as_of": stamp.isoformat(), "stocks": [candidate, other], "screener_runs": {}, "swing_job_ids": [],
                "evidence": [], "us_og_rule_capture": True, "scorecard_candidate_scope": FULL_UNIVERSE,
                "run_parameters": {"sources": {}, "eligible": 2, "rows": {}}}
    card = csv_scorecard.CARD
    weights = {key: weight for key, _, weight in csv_scorecard.factors_for(card)}
    cells = ["100"] * 33
    cells[7] = "50"
    incomplete = cells.copy()
    incomplete[15] = ""
    as_of, rows = parameters.upload_rows(manifest, headers_for("us"), [
        (2, ["Axon", "AXON", "NASDAQ", stamp.isoformat(), *incomplete]),
        (3, ["Test", "TEST", "NASDAQ", stamp.isoformat(), *cells]),
    ])

    async def recheck(_, uid, pinned, capture, prior, cutoff):
        assert uid == owner.id and cutoff == stamp and pinned["snapshot_id"] == 1
        recovered = run_parameter_work.initial_rows(pinned, capture, prior, cutoff)
        recovered["NASDAQ:AXON"]["values"][15], recovered["NASDAQ:AXON"]["units"][15] = 95, "USD"
        return recovered, {}

    monkeypatch.setattr(run_parameter_work, "prepare", recheck)
    async with audit_db.sessions() as db:
        parent = AutoRebalanceWorkflow(user_id=owner.id, portfolio=market, sequence=160, label="Saved US", status="partial")
        db.add(parent)
        await db.flush()
        base = await storage.append(db, parent.id, "revision", "merged", {"manifest": manifest, "digest": "merged"})
        source = await screener_parameters_routes.save_capture(db, base, "original.csv", b"legacy", as_of, rows)
        initial = await csv_scorecard_runs.save_attempt(db, parent, storage.Document(source.row, card), card,
                                                        {"version": 8, "weights": weights})
        final = await router.build_final(market, source.id, router.Finalize(sequence=160, attempts={card: initial["id"]},
            weights={**dict.fromkeys(board.CARDS, 0), card: 100}, redistribute_unavailable=True), db, owner)
        db.add(storage.Stage(workflow_id=parent.id, stage="actionables", status="partial", summary_json={
            "frozen_final": {"schema": final["schema"], "final_id": final["id"], "workflow_sequence": 160},
            "partial_notice": "Final saved with 1/2 complete listings.",
        }))
        assert (await og_saved_recovery.queue(db, parent, base, source))["status"] == "queued"
        source_id = source.id
        later = AutoRebalanceWorkflow(user_id=owner.id, portfolio=market, sequence=161, label="Later US run", status="completed")
        db.add(later)
        await db.flush()
        later_source = await storage.append(db, later.id, "revision", "merged", {
            "manifest": {**source.manifest, "sequence": 161}, "digest": "later",
        })
        later_attempt = await csv_scorecard_runs.save_attempt(db, later, storage.Document(later_source.row, card), card,
                                                              {"version": 8, "weights": weights})
        later_final = await router.build_final(market, later_source.id, router.Finalize(sequence=161,
            attempts={card: later_attempt["id"]}, weights={**dict.fromkeys(board.CARDS, 0), card: 100},
            redistribute_unavailable=True), db, owner)
        await db.commit()
    job = await screener_runs.claim(audit_db.sessions)
    await screener_runs.execute(audit_db.sessions, *job)
    async with audit_db.sessions() as db:
        source = await storage.lookup(db, owner.id, market, "revision", source_id)
        result = await screener_parameters_routes.read_run(market, Response(), 160, db, owner)
        assert result["saved_recovery"]["status"] == "completed"
        assert result["input_readiness"]["coverage"]["ready"] == 2 and result["revision_id"] != source_id
        newer = await storage.latest_final(db, owner.id, market, 160)
        assert newer.id != final["id"] and newer.id == result["saved_recovery"]["final_id"]
        assert (await storage.latest_final(db, owner.id, market)).id == later_final["id"]
        unscoped_board = await board.present(db, owner.id, await board.read_board(db, owner.id, market), portfolio=market)
        assert unscoped_board["latest"][card]["id"] == later_attempt["id"]
        assert (await router.revisions(market, db, owner))[0]["id"] == later_source.id
        stage = await db.scalar(select(storage.Stage).where(storage.Stage.workflow_id == source.row.workflow_id,
                                                            storage.Stage.stage == "actionables"))
        assert stage.summary_json["prior_frozen_final"]["final_id"] == final["id"]
        assert stage.summary_json["partial_notice"] == "Final saved with 1/2 complete listings."
        recovered_stage = _stage_response("actionables", event=stage, runs=[], standalone_jobs=[])
        assert recovered_stage.status == "completed" and recovered_stage.summary["partial_notice"] is None
        assert recovered_stage.summary["run_status"] == "Final saved with 2/2 required inputs."
        attempt = await storage.lookup(db, owner.id, market, "attempt", newer.result_json["attempts"][card])
        assert attempt.data["settings"]["weights"] == weights
        assert source.manifest["run_parameters"]["rows"]["NASDAQ:AXON"]["values"][15] is None


@pytest.mark.anyio
@pytest.mark.parametrize("partial", [False, True])
async def test_us_og_merge_checks_holdings_outside_selected_scans(audit_db, monkeypatch, partial):
    owner = 7
    now = datetime.now(timezone.utc)

    def listing(venue, symbol, cik):
        return {"instrument": f"{venue}:{symbol}", "symbol": symbol, "listing_mic": csv_import_identity.MIC[venue],
                "security_id": f"SEC:{cik}:{symbol}", "share_class": symbol}

    known = listing("NASDAQ", "KNOWN", 1)
    directory_rows = [
        {"symbol": identity["symbol"], "identity": identity, "directory": "Nasdaq and SEC equity directories"}
        for identity in (listing("NYSE", "KNOWN", 2), listing("NYSE", "HELD", 3),
                         listing("NASDAQ", "AMBIG", 4), listing("NYSE", "AMBIG", 5))
    ]
    directory = AsyncMock(return_value=(directory_rows, []))
    monkeypatch.setattr(csv_import_identity, "directory_for", directory)
    monkeypatch.setattr(universe, "read_verified_listings", lambda _: {"listings": [known]})
    async with audit_db.engine.begin() as connection:
        await connection.run_sync(IndMoneyUsPortfolioSnapshot.__table__.create)
    async with audit_db.sessions() as db:
        workflow = AutoRebalanceWorkflow(user_id=owner, portfolio="indmoney_us", sequence=43,
                                         label="US OG #43", status="running")
        holdings = [{"symbol": symbol, "quantity": 0.5, "market_price": 40, "current_value": 20}
                    for symbol in ("KNOWN", "HELD", "AMBIG", "NASDAQ:OTHER")]
        snapshot = IndMoneyUsPortfolioSnapshot(user_id=owner, captured_at=now, snapshot_date=now.date(),
            raw_text="Test", holdings_count=len(holdings), holdings=holdings,
            **({"parse_status": "partial", "reported_holdings_count": len(holdings),
                "parse_warnings": ["The pasted current value does not fully reconcile with parsed holdings totals."]}
               if partial else {}))
        db.add_all([workflow, snapshot])
        await db.flush()
        body = router.Publication(sequence=43, request_key="holding-directory", captured_at=now,
                                  snapshot_id=snapshot.id, swing_job_ids=[])
        manifest = await universe.publish_manifest(db, owner, workflow, body, verify_us_holdings=True)

    directory.assert_awaited_once()
    assert directory.await_args.args[:2] == ("us", owner)
    stocks = {stock["listing"]: stock for stock in manifest["stocks"]}
    assert set(stocks) == {"NASDAQ:KNOWN", "NYSE:HELD"}
    assert stocks["NYSE:HELD"]["units"] == 0.5
    assert stocks["NYSE:HELD"]["listing_identity_source"] == "Nasdaq and SEC equity directories"
    assert "listing_identity_source" not in stocks["NASDAQ:KNOWN"]
    assert {(row["exchange"], row["symbol"], row["origin"]) for row in manifest["unresolved"]} == {
        ("US", "AMBIG", "holding"), ("NASDAQ", "OTHER", "holding"),
    }
    assert "spendable_cash" not in manifest
    if partial:
        assert manifest["holdings_reconciliation"] == "valuation_only_partial"
        assert manifest["funds"]["value"] is None
        assert all(row["value"] is None and row["weight"] is None for row in stocks.values())
    else:
        assert "holdings_reconciliation" not in manifest
        assert stocks["NYSE:HELD"]["value"] == 20


@pytest.mark.anyio
async def test_us_og_workflow_pins_queries_parameters_scores_and_final(audit_db, monkeypatch):
    owner = SimpleNamespace(id=7)
    market = "indmoney_us"
    now = datetime.now(timezone.utc)
    schedule = us_market.sessions(now, CHANNEL_HISTORY_SESSIONS)
    close = next(reversed(schedule.values()))
    identity = {"instrument": "NASDAQ:ABC", "symbol": "ABC", "listing_mic": "XNAS",
                "security_id": "SEC:1:ABC", "share_class": "ABC"}
    listing = {"venue": "NASDAQ", "symbol": "ABC", "name": "ABC Inc", "identity": identity}
    monkeypatch.setattr(us_rule_screeners, "current_universe", AsyncMock(return_value=([listing], set())))
    prices = {"market capitalization": 500_000_000, "current price": 45, "dma 50": 43,
              "rsi": 55, "return over 1week": 2.5, "volume 1month average": 170_000}
    chart = channel_metrics(tight_base_bars(schedule, 45, floor=44), schedule)
    from app.domains.scorecards.og_setup_gate import FIELDS, POLICY
    gates = {field: 1 for field in FIELDS.values()}
    gates.update({f"{scan}_chart": {"policy": POLICY, "setup": scan, "status": "Fits", "metrics": {}, "reasons": []} for scan in FIELDS})
    async def collect(_, listings, cutoff, *args, evidence, **kwargs):
        evidence.update(window_quality={"NASDAQ:ABC": (len(schedule), len(schedule))}, bars={}, provider_stats={})
        return close, {"NASDAQ:ABC": {**prices, **chart, **gates}}

    monkeypatch.setattr(us_rule_screeners, "collect", collect)

    async with audit_db.engine.begin() as connection:
        await connection.run_sync(IndMoneyUsPortfolioSnapshot.__table__.create)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=asyncio.Event())))
    queries = {scan: "Market Capitalization > 300 AND RSI > 50" for scan in screener_queries.NAMES}
    async with audit_db.sessions() as db:
        db.add(AutoRebalanceWorkflow(id=7031, user_id=owner.id, portfolio=market, sequence=42,
                                     label="US OG #42", status="running"))
        db.add(snapshot := IndMoneyUsPortfolioSnapshot(user_id=owner.id, captured_at=now, snapshot_date=now.date(),
            raw_text="Test", holdings_count=1, holdings=[{"symbol": "NASDAQ:ABC", "quantity": .75,
                "market_price": 45, "current_value": 33.75}]))
        for scan, query in queries.items():
            store.append(db, owner.id, screener_queries.action(scan, "us"), {"query": query})
        await db.commit()
        snapshot_id = snapshot.id
        chosen = workflow_screeners.ScreenSelection(screen_ids=list(queries), us_rule_capture=True)
        outputs = await workflow_screeners.start_workflow_runs(42, request, db, owner, chosen, market)
        assert set(outputs) == set(queries)
        assert {row["status"] for row in outputs.values()} == {"queued"}
        store.append(db, owner.id, screener_queries.action("csv", "us"), {"query": "Current price < 1"})
        await db.commit()

    job = await screener_runs.claim(audit_db.sessions)
    await screener_runs.execute(audit_db.sessions, *job)
    async with audit_db.sessions() as db:
        capture = await us_rule_screeners.saved_capture("csv", job[0], db, owner)
        assert capture["query"] == queries["csv"] and capture["records"] == 1
        assert capture["rows"][0]["match_tier"] == "strict"
        assert len(capture["columns"]) == 37 and "Market Capitalization (USD Million)" in capture["columns"]
        assert capture["rows"][0]["cells"][5] == "500.0"
        tight_base = await us_rule_screeners.saved_capture("tight-base", job[0], db, owner)
        assert "126 day channel position <= 25" in tight_base["query"]
        assert tight_base["records"] == 1
        assert not await us_rule_screeners.saved_capture("csv", job[0], db, SimpleNamespace(id=8))
        merged = await router.publish(market, router.Publication(sequence=42, request_key="native-og",
            snapshot_id=snapshot_id, captured_at=now, strategy="og", swing_job_ids=[],
            workflow_screen_batch=True, include_run_parameters=True), db, owner)
        assert merged["manifest"]["stocks"][0]["units"] == .75
        assert all(merged["manifest"]["workflow_screener_runs"][scan]["status"] == "completed" for scan in queries)
        pending = await screener_parameters_routes.request_run(market, merged["id"], Response(), db, owner)
        assert not pending["uploaded"]
        assert await screener_parameters_routes.pending_runs(market, Response(), db, owner) == []

    job = await screener_runs.claim(audit_db.sessions)
    await screener_runs.execute(audit_db.sessions, *job)
    async with audit_db.sessions() as db:
        table = await screener_parameters_routes.read_run(market, Response(), 42, db, owner)
        assert table["upload"]["records"] == 1 and table["revision_id"] != merged["id"]
        assert table["blank_values"] == 33 - len(prices)
        attempt_ids, scores = {}, []
        monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
        app = FastAPI()
        app.add_middleware(RecoveryMiddleware)
        app.include_router(router.router)
        app.dependency_overrides[get_current_user] = lambda: owner

        async def session():
            yield db

        app.dependency_overrides[get_async_db] = session
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            for card in US_OG_CARDS:
                response = await client.post(
                    f"/runs/scorecards/{market}/revisions/{table['revision_id']}/custom/{card}/start",
                    json={"sequence": 42, "board_version": 0})
                assert response.status_code == 200, response.text
                launched = response.json()
                assert launched["run_id"] is None
                attempt = await storage.lookup(db, owner.id, market, "attempt", launched["id"])
                assert len(attempt.result_json["rows"]) == 1 and attempt.row.status == "completed"
                if card == csv_scorecard.CHANNEL_CARD:
                    assert attempt.result_json["method"] == csv_scorecard.CHANNEL_SCORE_VERSION
                    factor = await client.get(f"/runs/scorecards/{market}/attempts/{attempt.id}/csv-calculation",
                                              params={"listing": "NASDAQ:ABC", "factor": "moving_average"})
                    assert factor.status_code == 200, factor.text
                    assert factor.json()["inputs"]["channel position"]["value"] == 0.125
                    assert factor.json()["factors"][0]["components"][0]["score"] == 50
                attempt_ids[card] = attempt.id
                scores.append(attempt.result_json["rows"][0]["score"])
        settings = await board.read_board(db, owner.id, market)
        result = await router.finalize(market, table["revision_id"], router.Finalize(sequence=42, attempts=attempt_ids,
            weights={**dict.fromkeys(board.CARDS, 0), **settings["weights"]}, redistribute_unavailable=True), db, owner)
        assert result["policy"]["aggregation"] == SCORECARD_MEAN
        assert result["attempts"] == attempt_ids
        assert result["rows"][0]["final"] == mean(scores)
        provenance = result["rows"][0]["screener_provenance"]
        assert {source["scan"] for source in provenance} == set(queries)
        assert all(source["capture_id"] == capture["id"] and source["match_tier"] == "strict" for source in provenance)
        assert (await router.us_basket(42, db, owner))["rows"][0]["units"] == .75


def test_v2_setup_gates_apply_to_custom_strict_and_relaxed_queries():
    from app.domains.scorecards.og_setup_gate import FIELDS, POLICY

    now = datetime.fromisoformat("2026-12-15T14:00:00+00:00")
    close = next(reversed(us_market.sessions(now, 1).values()))
    scan = "trend-pullback"
    field = FIELDS[scan]
    raw = {
        "NASDAQ:PASS": {"current price": 10, field: 1, f"{scan}_chart": {"policy": POLICY, "status": "Fits"}},
        "NASDAQ:REJECT": {"current price": 10, field: 0},
        "NASDAQ:UNKNOWN": {"current price": 10},
        "NASDAQ:RELAX": {"current price": 9, field: 1, f"{scan}_chart": {"policy": POLICY, "status": "Fits"}},
    }
    listings = [{"venue": "NASDAQ", "symbol": key.split(":")[1], "name": key,
                 "identity": {"instrument": key}} for key in raw]
    result = us_rule_screeners.capture("Current price >= 10", listings, raw, close, now, set(),
                                      scan=scan, relaxed_query="Current price >= 5", setup=scan)
    assert [row["symbol"] for row in result["rows"]] == ["PASS", "RELAX"]
    assert result["setup_policy"] == POLICY
    assert all(row["setup_chart"]["status"] == "Fits" for row in result["rows"])
    assert result["unassessed_listings"] == 1


def test_explicit_relaxation_is_guarded_and_only_used_if_configured():
    scan = "trend-pullback"
    strict, relaxed = "RSI > 55", "RSI > 45"
    plan = screener_queries.us_run_queries({scan: strict}, {scan: relaxed})
    query = plan["us_relaxed_queries"][scan]
    assert "Current price >= 5" in query and "DMA 50 > DMA 200" in query
    assert screener_queries.us_run_queries({scan: strict})["us_relaxed_queries"] == {}
    india = screener_queries.india_run_query(scan, strict, relaxed)
    assert india["strict_query"] == strict and " OR " in india["query"]
    assert "Current price >= 5" not in india["relaxed_query"]
    assert "Market Capitalization > 300" in india["relaxed_query"]
    with pytest.raises(ValueError):
        screener_queries.explicit_relaxation("csv", strict, relaxed, "us")


@pytest.mark.anyio
async def test_explicit_fallback_persists_independently_by_market_and_owner(audit_db):
    from fastapi import APIRouter
    owner = SimpleNamespace(id=7)
    app = FastAPI()
    india_router, us_router = APIRouter(prefix="/india"), APIRouter(prefix="/us")
    screener_queries.register(india_router)
    screener_queries.register(us_router, "us")
    app.include_router(india_router)
    app.include_router(us_router)
    app.dependency_overrides[get_current_user] = lambda: owner

    async def session():
        async with audit_db.sessions() as db:
            yield db

    app.dependency_overrides[get_async_db] = session
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        path = "/us/query/trend-pullback"
        original = (await client.get(path)).json()
        saved = (await client.post(path, json={"version": original["version"], "query": "RSI > 55",
                                                 "relaxed_query": "RSI > 45"})).json()
        assert saved["relaxed_query"] == "RSI > 45"
        assert (await client.get(path)).json() == saved
        assert (await client.get("/india/query/trend-pullback")).json()["relaxed_query"] is None
        assert (await client.post(path, json={"version": original["version"], "query": "RSI > 55"})).status_code == 409
        assert (await client.post(path, json={"version": saved["version"], "query": "RSI > 55",
                                              "relaxed_query": "nonsense"})).status_code == 422
        assert (await client.post(path, json={"version": saved["version"], "query": saved["query"]})).json() == saved
        cleared = (await client.post(path, json={"version": saved["version"], "query": saved["query"],
                                                   "relaxed_query": None})).json()
        assert cleared["relaxed_query"] is None
        owner.id = 8
        assert (await client.get(path)).json()["version"] == 0


def test_verified_watchlist_never_enters_recommendations():
    scan = "trend-pullback"
    field = screener_queries.SETUP_FIELDS[scan]
    now = datetime.fromisoformat("2026-12-15T14:00:00+00:00")
    close = next(reversed(us_market.sessions(now, 1).values()))
    base = {"current price": 10, "market capitalization": 5_000_000_000, "volume 1month average": 100000,
            "dma 50": 10, "dma 200": 9, field: 1, f"{scan}_chart": {"status": "Fits"}}
    raw = {"NASDAQ:PASS": {**base, "rsi": 60}, "NASDAQ:WATCH": {**base, "rsi": 35},
           "NASDAQ:UNKNOWN": base, "NASDAQ:BAD": {**base, "rsi": 35, field: 0}}
    listings = [{"venue": "NASDAQ", "symbol": key.split(":")[1], "name": key,
                 "identity": {"instrument": key}} for key in raw]
    result = us_rule_screeners.capture("RSI > 55", listings, raw, close, now, set(), scan=scan,
                                      relaxed_query="RSI > 45", setup=scan)
    assert [row["symbol"] for row in result["rows"]] == ["PASS"]
    assert result["selection"]["watchlist"] == ["NASDAQ:WATCH"]
    assert result["selection"]["minimum_shortfall"] == 9
    output = us_rule_screeners.stage_output(SimpleNamespace(id=1, created_at=now), {"status":"completed"}, result)
    assert output["selection"] == result["selection"]


@pytest.mark.anyio
async def test_cap_recovery_uses_complete_directory_and_does_not_relabel_future_day(monkeypatch):
    day = datetime.fromisoformat("2026-12-21T15:00:00-05:00")
    listing = {"venue": "NASDAQ", "identity": {"instrument":"NASDAQ:A"}, "cap": 500, "as_of":"2026-12-17"}
    fresh = {**listing, "cap": 600, "as_of":"2026-12-21"}
    reader = AsyncMock(return_value=([fresh], set()))
    monkeypatch.setattr(us_rule_screeners, "read_universe", reader)
    data = {"universe":[listing], "market_as_of":"2026-12-18T16:00:00-05:00",
            "report":{"scans":{"trend-pullback":{"listing_coverage":[{"listing":"NASDAQ:A","missing_fields":["market capitalization"]}]}}}}
    await us_rule_recovery.recover_cap_metadata(data, day, day + timedelta(days=1))
    reader.assert_not_awaited()
    await us_rule_recovery.recover_cap_metadata(data, day, day)
    assert reader.await_args.kwargs == {"limit":None, "refresh_venues":["NASDAQ"]}
    assert listing["cap"] == 600
    await us_rule_recovery.recover_cap_metadata(data, day, day)
    assert reader.await_args.kwargs["refresh_venues"] == ()


def test_validated_expansion_is_bounded_and_only_on_clean_shortfall():
    rows = [{"identity":{"instrument":f"NASDAQ:S{i}"}} for i in range(2001)]
    data = {"universe":rows[:500], "expansion_reserve":rows[500:2000], "unavailable_venues":[]}
    scans = {"trend-pullback":{"total": 9}}
    expand = us_rule_recovery.expand_if_needed
    assert expand(data, scans, ["pending"], {}, None, 1) == ["pending"]
    assert expand(data, scans, [], {"provider_outcomes":{"nasdaq":{"http_429":1}}}, None, 1) == []
    assert len(data["universe"]) == 500
    assert len(expand(data, scans, [], {}, None, 1)) == 500
    assert len(data["universe"]) == 1000
    assert len(expand(data, scans, [], {}, None, 2)) == 1000
    assert len(data["universe"]) == 2000
    assert expand(data, scans, [], {}, None, 3) == []
    assert expand({"universe":rows[:500]}, scans, [], {}, None, 1) == []


@pytest.mark.anyio
async def test_full_iex_close_window_is_retried_for_comparable_volume(monkeypatch):
    now = datetime.fromisoformat("2026-12-10T14:00:00+00:00")
    schedule = us_market.sessions(now, 8)
    listing = "NASDAQ:ABC"
    identity = 'us:["SEC:1:ABC","XNAS","ABC"]'
    iex = {day: {"open": 10, "high": 11, "low": 9, "close": 10, "volume": 100,
                 "basis": "provider-split-adjusted", "feed": "alpaca-iex"} for day in schedule}
    sip = {datetime.fromisoformat(day).date(): {**row, "volume": 200_000}
           for day, row in iex.items()}
    monkeypatch.setattr(us_market.market_archive, "read_cached", AsyncMock(return_value={listing: iex}))
    monkeypatch.setattr(us_market.market_archive, "write_cached", AsyncMock(return_value=0))
    monkeypatch.setattr(us_market, "history", AsyncMock(return_value={}))
    fallback = AsyncMock(return_value={listing: sip})
    monkeypatch.setattr(us_technical, "alpaca_history", fallback)
    _, selected = await us_market.histories([listing], now, 8, owner=7, identities={listing: identity},
                                            rule_inputs=True, archive_stats={})
    assert fallback.await_args.kwargs["feed"] == "sip"
    assert all(row["feed"] == "alpaca-sip" for row in selected[listing].values())
    assert price_metrics(selected[listing], schedule)["volume 1week average"] == 200_000
    assert price_metrics(iex, schedule)["volume"] is None
    fallback.return_value = {}
    _, selected = await us_market.histories([listing], now, 8, owner=7, identities={listing: identity},
                                            rule_inputs=True, archive_stats={})
    assert price_metrics(selected[listing], schedule)["volume"] is None


@pytest.mark.anyio
async def test_cap_reuses_only_exact_same_owner_session_and_prior_completed_receipt(audit_db):
    from app.domains.auth.models import ActivityLog
    from app.domains.scorecards.screener_runs import FINISHED

    cutoff = datetime.fromisoformat("2026-12-22T19:00:00-05:00")
    earlier = cutoff - timedelta(minutes=30)
    close = "2026-12-22T16:00:00-05:00"
    key = {"instrument": "NASDAQ:ABC", "security_id": "SEC:1:ABC",
           "share_class": "ABC", "listing_mic": "XNAS"}
    exact = dict(venue="NASDAQ", identity=key, cap=1_000_000_000, as_of="2026-12-22")
    stale = {**exact, "cap": 2, "as_of": "2026-12-21"}
    async with audit_db.sessions.begin() as db:
        for owner, market, receipt_at, record in (
            (7, close, earlier, exact),
            (8, close, earlier, {**exact, "cap": 9}),
            (7, close, cutoff + timedelta(minutes=1), {**exact, "cap": 8}),
            (7, "2026-12-21T16:00:00-05:00", earlier, {**exact, "cap": 7}),
            (7, close, earlier, {**exact, "identity": {**key, "security_id": "SEC:2:ABC"}, "cap": 6}),
        ):
            db.add(ActivityLog(user_id=owner, action=FINISHED, resource_type=us_rule_screeners.RESOURCE,
                               created_at=receipt_at.astimezone(timezone.utc).replace(tzinfo=None),
                               details=json.dumps({"market_as_of": market, "finished_at": receipt_at.isoformat(),
                                                   "universe": [record]})))
    async with audit_db.sessions() as db:
        await us_rule_recovery.reuse_saved_cap_metadata(db, 7, [stale], close, cutoff)
    assert stale["cap"] == 1_000_000_000 and stale["as_of"] == "2026-12-22"


@pytest.mark.anyio
@pytest.mark.parametrize("retry", [False, True])
async def test_directory_outage_is_one_terminal_shared_capture_blocks_merge(audit_db, monkeypatch, retry):
    from app.domains.scorecards.us_rule_directory import DirectoryUnavailable

    owner, market = SimpleNamespace(id=7), "indmoney_us"
    requested = ["trend-pullback", "tight-base", "base-reclaim"]
    message = "US listing universe unavailable; no trusted complete snapshot. SEC: HTTP 403"

    async def unavailable(*_, receipt, **__):
        receipt.update(status="failed", sources={"SEC": [{"attempt": 1, "status": "HTTP 403"}]})
        raise DirectoryUnavailable(message)

    monkeypatch.setattr(us_rule_recovery, "RETRY_DELAYS", (0,) if retry else ())
    loader = AsyncMock(side_effect=unavailable)
    collect = AsyncMock()
    monkeypatch.setattr(us_rule_screeners, "read_universe", loader)
    monkeypatch.setattr(us_rule_screeners, "collect", collect)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=asyncio.Event())))
    async with audit_db.sessions() as db:
        run = AutoRebalanceWorkflow(user_id=owner.id, portfolio=market, sequence=188,
                                    label="US OG", status="running")
        db.add(run)
        await db.commit()
        run_id = run.id
        await workflow_screeners.start_workflow_runs(188, request, db, owner,
            workflow_screeners.ScreenSelection(screen_ids=requested, us_rule_capture=True), market)
    job = await screener_runs.claim(audit_db.sessions)
    assert job
    await screener_runs.execute(audit_db.sessions, *job)
    loader.assert_awaited_once()
    collect.assert_not_awaited()
    if retry:
        async with audit_db.sessions() as db:
            row = await db.get(ActivityLog, job[0])
            assert row.action == screener_runs.PENDING
            queued = json.loads(row.details)
            assert queued["recovery"]["directory_failed"] and queued["retry_at"]
            outputs = await workflow_screeners.outputs(db, owner.id, run_id)
            assert {value["status"] for value in outputs.values()} == {"queued"}
            assert {value["id"] for value in outputs.values()} == {job[0]}
        next_job = await screener_runs.claim(audit_db.sessions)
        assert next_job[0] == job[0] and next_job[2]["decision_at"] == job[2]["decision_at"]
        await screener_runs.execute(audit_db.sessions, *next_job)
        assert loader.await_count == 2
        collect.assert_not_awaited()
    async with audit_db.sessions() as db:
        row = await db.get(ActivityLog, job[0])
        assert row.action == screener_runs.FINISHED
        data = json.loads(row.details)
        assert data["status"] == "failed" and data["retry_at"] is None
        assert data["directory_provenance"]["sources"]["SEC"][0]["status"] == "HTTP 403"
        outputs = await workflow_screeners.outputs(db, owner.id, run_id)
        assert set(outputs) == set(requested)
        assert {output["status"] for output in outputs.values()} == {"failed"}
        assert {output["error"] for output in outputs.values()} == {message}
        assert all(output["count"] is None and output["native_capture"] for output in outputs.values())
        saved = await us_rule_screeners.saved_capture("trend-pullback", row.id, db, owner)
        assert saved["failure"] is True and saved["id"] == row.id and saved["error"] == message
        assert "records" not in saved and "rows" not in saved
        with pytest.raises(HTTPException, match="no trusted complete snapshot"):
            await screener_manifest.publish_us_with_screeners(db, owner.id, await db.get(AutoRebalanceWorkflow, run_id), None)
