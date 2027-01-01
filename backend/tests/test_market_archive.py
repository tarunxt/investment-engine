from base64 import b64encode
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime
from gzip import compress
from io import BytesIO
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zipfile import ZipFile

import httpx
import pytest
import pytest_asyncio
from fakeredis.aioredis import FakeRedis
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401  Import related models for standalone mapper configuration.
from app.domains.bottom_fishing.evidence_models import BottomFishingSessionInput
from app.domains.scorecards import market_archive, technical_sources, us_market
from app.domains.scorecards.market_archive_models import MarketActionWindow, MarketDailyBar, MarketInstrumentIdentity
from app.domains.scorecards.technical_v3 import BENCHMARK

INDIA = "NSE:ENRIN"
ISIN = "INE1NPP01017"
US = "NASDAQ:GOOD"
US_IDENTITY = 'us:["SEC:10:GOOD","XNAS","Common"]'
STAMP = datetime.fromisoformat


@pytest_asyncio.fixture
async def db_factory(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(MarketDailyBar.__table__.create)
        await connection.run_sync(MarketActionWindow.__table__.create)
        await connection.run_sync(MarketInstrumentIdentity.__table__.create)
        await connection.run_sync(BottomFishingSessionInput.__table__.create)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(market_archive, "AsyncSessionLocal", factory)
    yield factory
    await engine.dispose()


def candle(close, observed, price=101):
    return {"kind": "daily_bar", "as_of": close, "received_at": observed,
            "open": float(price), "high": float(price + 2), "low": float(price - 1), "close": float(price + 1), "volume": 30}


def india_candle(listing, isin, day, close, observed, **extras):
    return {**candle(close, observed), "basis": "venue-raw", "isin": isin,
            "url": market_archive.india_bar_url(listing.partition(":")[0], day), **extras}


def us_candle(listing, close, observed, **extras):
    ticker = listing.partition(":")[2]
    return {**candle(close, observed), "listing": listing, "basis": "provider-split-adjusted",
            "feed": "yahoo-venue-chart", "url": f"https://query2.finance.yahoo.com/v8/finance/chart/{ticker}",
            "security_identity": US_IDENTITY, **extras}


@pytest.mark.asyncio
async def test_india_recovers_the_missing_close_without_requiring_an_action_window(db_factory):
    from app.domains.scorecards import india_run_technicals as technicals
    from app.domains.scorecards.run_parameter_coverage import missing_keys
    from app.domains.scorecards.screener_parameters import receipt

    day = "2026-12-15"
    close = day + "T15:30:00+05:30"
    cutoff = STAMP(day + "T16:00:00+05:30")
    published = day + "T16:05:00+05:30"
    bse, untraded = "BSE:ENRIN", "BSE:OTHER"
    identities = {INDIA: ISIN, bse: ISIN, untraded: "INE1NPP01018"}
    observations = {
        INDIA: {day: {**india_candle(INDIA, ISIN, day, close, published), "close": 103.0}},
        bse: {day: india_candle(bse, ISIN, day, close, published)},
        untraded: {day: india_candle(untraded, identities[untraded], day, close, published, volume=0)},
    }
    cells = [(None, None)] * 33
    cells[technicals.POSITIONS["dma 50"]] = (100.0, "INR")
    cells[technicals.POSITIONS["rsi"]] = (44.0, "%")
    rows = {listing: receipt(2, cutoff.isoformat(), listing, cells) for listing in (bse, untraded)}
    listings = {listing: (listing, identities[listing]) for listing in rows}
    schedules = {"NSE": {day: close}, "BSE": {day: close}}
    async with db_factory.begin() as db:
        await market_archive.store_bars(db, "india", identities, observations)
        assert await technicals._recover_closes(db, rows, listings, schedules, cutoff) == rows
        recovered = await technicals._recover_closes(db, rows, listings, schedules, STAMP(published))

    assert recovered[untraded] == rows[untraded]
    assert missing_keys(recovered[bse]) == []
    assert recovered[bse]["values"][technicals.POSITIONS["current price"]] == 102.0
    assert recovered[bse]["values"][technicals.POSITIONS["dma 50"]] == 100.0
    assert recovered[bse]["technical_backfill"]["url"] == market_archive.india_bar_url("BSE", day)


@pytest.mark.asyncio
@pytest.mark.parametrize("sessions,high,unverified", [(28, 120, 0), (8, 120, 0), (8, 104, 1), (7, 120, 1)])
async def test_india_tight_base_can_reject_a_verified_local_range_without_longer_history(
    db_factory, monkeypatch, sessions, high, unverified,
):
    from app.domains.bottom_fishing import archive_readiness
    from app.domains.scorecards import india_tight_base_archive, india_tight_base_upstox, og_advice_sources

    end = date(2026, 12, 11)
    schedule = {day.isoformat(): day.isoformat() + "T15:30:00+05:30"
                for day in (end - timedelta(days=offset) for offset in reversed(range(127)))}
    captured = STAMP("2026-12-12T12:00:00+05:30")
    recent = dict(list(schedule.items())[-sessions:])
    awaitable_scope = AsyncMock(return_value=({"NSE": schedule}, None, None, None))
    monkeypatch.setattr(archive_readiness, "archive_scope", awaitable_scope)
    monkeypatch.setattr(india_tight_base_archive, "repair_india_tight_base_archive", AsyncMock(return_value={}))

    class Provider:
        calls = 0
        stop = None
        stats = {"private_action_windows": 1}
        failures = {}

        async def fill(self, identities, calendar, archive, actions, *, splits=None):
            actions[INDIA] = {"actions": [], "sources": ["Upstox test receipt"]}

    @asynccontextmanager
    async def provider(owner):
        assert owner == 42
        yield Provider()

    monkeypatch.setattr(india_tight_base_upstox, "private_recovery", provider)
    async with db_factory.begin() as db:
        observations = {day: india_candle(INDIA, ISIN, day, close, captured.isoformat(), high=float(high))
                        for day, close in recent.items()}
        await market_archive.store_bars(db, "india", {INDIA: ISIN}, {INDIA: observations})
        resolution = {"exchange": "NSE", "symbol": "ENRIN", "isin": ISIN}
        charts, coverage = await og_advice_sources.india_tight_base_assessment(
            db, [(resolution, None, None)], captured, recover=True, owner=42)
        assert charts == {}
        assert coverage["unverified"] == unverified
        assert coverage.get("verified_short_window_rejections", 0) == 1 - unverified


@pytest.mark.asyncio
@pytest.mark.parametrize("setup,high,decision_bar,action,expected", [
    ("trend-pullback", 120, True, False, True), ("trend-pullback", 120, False, False, True),
    ("trend-pullback", 108, True, False, False), ("trend-pullback", 120, True, True, False),
    ("tight-base", 120, False, False, True), ("tight-base", 104, False, False, False),
    ("tight-base", 120, False, True, False),
])
async def test_india_recheck_can_prove_price_limit_from_sparse_exchange_trades(
    db_factory, monkeypatch, setup, high, decision_bar, action, expected,
):
    from app.domains.bottom_fishing import archive_readiness
    from app.domains.runs.log_safety import safe_details
    from app.domains.scorecards.og_advice_sources import india_tight_base_assessment

    end = date(2026, 12, 29)
    days = tuple((end - timedelta(days=offset)).isoformat() for offset in reversed(range(127)))
    schedule = {day: day + "T15:30:00+05:30" for day in days}
    cutoff = STAMP("2026-12-30T09:30:00+05:30")
    monkeypatch.setattr(archive_readiness, "archive_scope", AsyncMock(return_value=({"NSE": schedule}, None, None, None)))
    trend = setup == "trend-pullback"
    examples = [(days[-12] if trend else days[-7], high), (days[-2], 104)]
    if decision_bar:
        examples.append((days[-1], 104))
    rows = {day: india_candle(INDIA, ISIN, day, schedule[day], cutoff.isoformat(), high=float(price))
            for day, price in examples}
    identities = {INDIA: ISIN}
    events = [{"date": days[-4], "kind": "Rights", "multiplier": None}] if action else []
    url = market_archive.nse_action_url(date.fromisoformat(days[-21]), end)
    resolution = {"exchange": "NSE", "symbol": "ENRIN", "isin": ISIN}
    receipts = []
    async with db_factory.begin() as db:
        await market_archive.store_bars(db, "india", identities, {INDIA: rows})
        await market_archive.store_action_windows(db, identities, days[-21], days[-1], {ISIN: events}, url, cutoff)
        charts, coverage = await india_tight_base_assessment(db, [(resolution, None, None)], cutoff,
            setup=setup, recover=True, allow_network=False, resolved_receipts=receipts)

    assert charts == {}
    assert coverage["unverified"] == int(not expected)
    assert coverage.get("verified_short_window_rejections", 0) == int(expected)
    if expected:
        receipt, = safe_details({"listing_coverage": receipts})["listing_coverage"]
        assert receipt["status"] == "short_window_rejected"
        assert receipt["contiguous_sessions"] == (2 if decision_bar else 0)
        field, threshold = ("pullback_depth_floor_pct", 10) if trend else ("tight_base_width_floor_pct", 8)
        assert receipt[field] > threshold
        assert receipt["rejection_session_start"] == days[-21 if trend else -8]
        assert receipt["rejection_session_end"] == days[-1]
    else:
        assert not receipts


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_late_peak,action,expected", [
    (False, False, True),
    (True, False, False),
    (False, True, False),
])
async def test_india_sparse_trend_can_use_the_low_after_every_possible_peak(
    db_factory, monkeypatch, missing_late_peak, action, expected,
):
    from app.domains.bottom_fishing import archive_readiness
    from app.domains.scorecards.og_advice_sources import india_tight_base_assessment

    end = date(2026, 12, 29)
    days = tuple((end - timedelta(days=offset)).isoformat() for offset in reversed(range(127)))
    schedule = {day: day + "T15:30:00+05:30" for day in days}
    cutoff = STAMP("2026-12-30T09:30:00+05:30")
    monkeypatch.setattr(archive_readiness, "archive_scope", AsyncMock(return_value=({"NSE": schedule}, None, None, None)))

    prices = dict.fromkeys(days[-9:], (111, 115))
    prices.update({days[-16]: (109, 120), days[-6]: (101, 103), days[-4]: (111, 120)})
    if missing_late_peak:
        del prices[days[-4]]
    rows = {
        day: {**india_candle(INDIA, ISIN, day, schedule[day], cutoff.isoformat(),
                            open=float(price), high=float(high), low=float(price - 1)), "close": float(price + 1)}
        for day, (price, high) in prices.items()
    }
    identities = {INDIA: ISIN}
    resolution = {"exchange": "NSE", "symbol": "ENRIN", "isin": ISIN}
    sources = market_archive.nse_action_url(date.fromisoformat(days[-21]), end)
    actions = [{"date": days[-7], "kind": "Demerger", "multiplier": None}] if action else []
    receipts = []
    async with db_factory.begin() as db:
        await market_archive.store_bars(db, "india", identities, {INDIA: rows})
        await market_archive.store_action_windows(db, identities, days[-21], days[-1], {ISIN: actions}, sources, cutoff)
        charts, coverage = await india_tight_base_assessment(
            db, [(resolution, None, None)], cutoff, setup="trend-pullback", recover=True,
            allow_network=False, resolved_receipts=receipts,
        )

    assert charts == {}
    assert coverage["unverified"] == int(not expected)
    if expected:
        receipt, = receipts
        assert receipt["status"] == "short_window_rejected"
        assert receipt["pullback_depth_floor_pct"] == pytest.approx(16.6667)
        assert receipt["rejection_session_start"] == days[-21]
        assert receipt["rejection_session_end"] == days[-1]
    else:
        assert receipts == []


@pytest.mark.asyncio
async def test_india_demerger_suffix_can_reject_reclaim_without_an_unverified_basis(db_factory, monkeypatch):
    from app.domains.bottom_fishing import archive_readiness
    from app.domains.scorecards.og_advice_sources import india_tight_base_assessment

    end = date(2026, 12, 29)
    days = tuple((end - timedelta(days=offset)).isoformat() for offset in reversed(range(127)))
    schedule = {day: day + "T15:30:00+05:30" for day in days}
    cutoff = STAMP("2026-12-30T09:30:00+05:30")
    monkeypatch.setattr(archive_readiness, "archive_scope", AsyncMock(return_value=({"NSE": schedule}, None, None, None)))
    rows = {day: india_candle(INDIA, ISIN, day, close, cutoff.isoformat()) for day, close in schedule.items()}
    identities = {INDIA: ISIN}
    action = {"date": days[-101], "kind": "Demerger", "multiplier": None}
    url = market_archive.nse_action_url(date.fromisoformat(days[0]), end)
    resolution = {"exchange": "NSE", "symbol": "ENRIN", "isin": ISIN}
    receipts = []
    async with db_factory.begin() as db:
        await market_archive.store_bars(db, "india", identities, {INDIA: rows})
        await market_archive.store_action_windows(db, identities, days[0], days[-1], {ISIN: [action]}, url, cutoff)
        charts, coverage = await india_tight_base_assessment(db, [(resolution, None, None)], cutoff,
            setup="base-reclaim", recover=True, allow_network=False, resolved_receipts=receipts)

    assert charts == {}
    assert coverage["unverified"] == 0
    assert coverage["verified_short_window_rejections"] == 1
    proof, = receipts
    assert proof["normalized_sessions"] == 101
    assert proof["rejection_session_start"] == days[-60]
    assert proof["rejection_session_end"] == days[-1]
    assert proof["action_sources"] == [{"url": url}]
    assert proof["action_receipts"] == [{"session": days[-101], "action_kind": "demerger",
                                         "reason": "corporate_action_basis_unresolved"}]


@pytest.mark.asyncio
async def test_india_tight_base_reads_127_saved_sessions_on_the_split_adjusted_basis(db_factory, monkeypatch):
    from app.domains.bottom_fishing.archive_calendar import reviewed_events
    from app.domains.scorecards import india_tight_base_archive
    from app.domains.scorecards.og_advice_sources import india_tight_base_assessment
    from app.domains.scorecards.og_chart_advice import CHANNEL_HISTORY_SESSIONS

    captured = STAMP("2026-12-12T12:00:00+05:30")
    schedule = technical_sources.session_calendar(captured, "NSE", list(reviewed_events().values()),
                                                  CHANNEL_HISTORY_SESSIONS)
    dates = list(schedule)
    assert len(dates) == 127
    split = dates[-15]
    top = "NSE:TOP"
    missing = "NSE:MISSING"
    fresh = "NSE:FRESH"
    identities = {INDIA: ISIN, top: "INE1NPP01018", missing: "INE1NPP01019", fresh: "INE1NPP01020"}

    def observations(listing, isin, decision):
        rows = {}
        for index, (day, close) in enumerate(schedule.items()):
            last = index == len(dates) - 1
            base = not last and index >= len(dates) - 8
            low, high, price, volume = ((96, 112, decision, 150_000) if last else
                                        (101, 104, 102, 100_000) if base else (100, 108, 104, 200_000))
            multiplier = 2 if day < split else 1
            observation = india_candle(listing, isin, day, close, (STAMP(close) + timedelta(minutes=30)).isoformat())
            rows[day] = {**observation, "open": price * multiplier, "high": high * multiplier,
                         "low": low * multiplier, "close": price * multiplier, "volume": volume // multiplier}
        return rows

    async with db_factory.begin() as db:
        incomplete = observations(missing, identities[missing], 101)
        del incomplete[dates[1]]
        await market_archive.store_bars(db, "india", identities, {
            INDIA: observations(INDIA, ISIN, 101), top: observations(top, identities[top], 107), missing: incomplete,
        })
        start, end = dates[0], dates[-1]
        source = market_archive.nse_action_url(date.fromisoformat(start), date.fromisoformat(end))
        await market_archive.store_action_windows(db, identities, start, end,
            {identities[key]: [{"date": split, "kind": "split", "multiplier": 2}] for key in (INDIA, top)}, source, captured)
        network = AsyncMock(side_effect=AssertionError("Archive eligibility must not fetch market data"))
        monkeypatch.setattr(httpx.AsyncClient, "send", network)
        resolutions = [({"symbol": listing.split(":")[1], "exchange": "NSE", "isin": isin}, None, None)
                       for listing, isin in identities.items()]
        charts, coverage = await india_tight_base_assessment(db, resolutions, captured)
        assert coverage == {"qualified": 1, "candidates": 4, "unverified": 2}
        assert set(charts) == {INDIA}
        assert charts[INDIA]["metrics"]["channel_position_pct"] == 12.5
        assert charts[INDIA]["metrics"]["channel_high"] == 108
        network.assert_not_awaited()

        saved = {}

        async def set_value(key, value, *, nx=False, ex=None):
            if nx and key in saved:
                return False
            saved[key] = value
            return True

        @asynccontextmanager
        async def cache():
            yield SimpleNamespace(get=AsyncMock(side_effect=saved.get), set=set_value,
                                  mget=AsyncMock(side_effect=lambda keys: [saved.get(key) for key in keys]))

        day = dates[1]
        buffer = BytesIO()
        with ZipFile(buffer, "w") as zipped:
            zipped.writestr("cash.csv", "TradDt,SctySrs,TckrSymb,ISIN,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol\n"
                             f"{day},BE,MISSING,{identities[missing]},208,216,200,208,100000\n")
        download = AsyncMock(return_value=buffer.getvalue())
        actions = AsyncMock(return_value=([{"isin": identities[missing],
            "exDate": date.fromisoformat(split).strftime("%d-%b-%Y"), "subject": "Face Value Split from Rs. 10 to Rs. 5"}], source))
        monkeypatch.setattr(india_tight_base_archive, "redis_client", cache)
        monkeypatch.setattr(india_tight_base_archive, "cached_archive_dates", AsyncMock(return_value=set()))
        monkeypatch.setattr(india_tight_base_archive.closing_market, "download", download)
        monkeypatch.setattr(india_tight_base_archive, "nse_listing_dates", AsyncMock(return_value={fresh: dates[-20]}))
        monkeypatch.setattr(technical_sources, "fetch_nse_action_window", actions)
        charts, coverage = await india_tight_base_assessment(db, resolutions, captured, recover=True)
        assert coverage == {"qualified": 2, "candidates": 4, "unverified": 0, "history_ineligible": 1}
        assert charts[missing]["metrics"]["channel_position_pct"] == 12.5
        assert STAMP(charts[missing]["known_at"]) > captured
        warm_charts, warm_coverage = await india_tight_base_assessment(db, resolutions, captured, recover=True)
        assert warm_coverage == coverage and set(warm_charts) == set(charts)
        assert (await india_tight_base_assessment(db, resolutions, captured))[1]["unverified"] == 2
        download.assert_awaited_once()
        assert download.await_args.args[1] == market_archive.india_bar_url("NSE", day).replace("nsearchives.", "archives.")
        actions.assert_awaited_once()
        assert actions.await_args.args[1] == source.replace("www.nseindia.in", "www.nseindia.com")
        network.assert_not_awaited()


@pytest.mark.asyncio
async def test_action_archive_uses_the_official_mirror_even_if_the_viewer_fails():
    from app.domains.scorecards import india_tight_base_archive

    first, last = "2026-06-12", "2026-12-11"
    source = market_archive.nse_action_url(date.fromisoformat(first), date.fromisoformat(last))
    attempts = []

    def respond(request):
        attempts.append(str(request.url))
        if str(request.url) == source:
            assert request.headers["Referer"] == technical_sources.NSE_ACTION_PAGE
            return httpx.Response(200, json=[{"isin": ISIN, "exDate": "12-Nov-2026", "subject": "Bonus 1:1"}])
        return httpx.Response(503)

    async with FakeRedis() as cache, httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        receipt = await india_tight_base_archive.action_receipt(client, cache, first, last)
        rows, url, _ = receipt
        assert technical_sources.nse_actions(rows, {ISIN}) == {
            ISIN: [{"date": "2026-11-12", "kind": "Bonus 1:1", "multiplier": 2}],
        }
        assert url == source
        assert await india_tight_base_archive.action_receipt(client, cache, first, last) == receipt
        assert attempts == [source.replace("www.nseindia.in", "www.nseindia.com"),
                            technical_sources.NSE_ACTION_PAGE, source]


@pytest.mark.asyncio
async def test_action_repair_advances_through_small_windows_after_a_bulk_timeout(db_factory, monkeypatch):
    from app.domains.scorecards import india_tight_base_archive as archive

    start, end = date(2026, 11, 1), date(2026, 12, 15)
    observed = STAMP("2026-12-16T15:30:00+05:30")
    window = (start.isoformat(), end.isoformat())
    last_two_weeks = end - timedelta(days=13)
    rows = [{"isin": ISIN, "exDate": "14-Dec-2026", "subject": "Bonus 1:1"}]
    fetched = (rows, market_archive.nse_action_url(last_two_weeks, end), observed)
    fetch = AsyncMock(side_effect=[httpx.ReadTimeout("bulk request timed out"), fetched])
    monkeypatch.setattr(archive, "action_receipt", fetch)

    report = {}
    identities, windows = {INDIA: ISIN}, {INDIA: window}
    async with FakeRedis() as cache:
        with pytest.raises(httpx.ReadTimeout):
            await archive.repair_action_receipt(None, cache, identities, windows, {}, report)
        first, last, receipt = await archive.repair_action_receipt(None, cache, identities, windows, {}, report)
    assert (first, last) == (last_two_weeks, end)
    assert fetch.await_args_list[0].args[-2:] == window
    assert report["action_window"] == f"{last_two_weeks} to {end}"
    async with db_factory.begin() as db:
        await archive.save_action_receipt(db, first, last, receipt)
        assert await archive.retain_closing_action_windows(db, identities, *window, observed) == 1
        saved = await market_archive.read_action_windows(
            db, identities, {INDIA: (first.isoformat(), last.isoformat())}, observed, combine=True)
        assert saved[INDIA]["actions"][0]["multiplier"] == 2
        assert await market_archive.read_action_windows(db, identities, windows, observed, combine=True) == {}


@pytest.mark.asyncio
async def test_bar_repair_moves_past_failed_dates_within_the_request_cap(monkeypatch):
    from app.domains.scorecards import india_tight_base_archive

    days = ("2026-12-10", "2026-12-11")
    schedules = {"NSE": {day: day + "T15:30:00+05:30" for day in days}}
    identities = {INDIA: ISIN}
    observed = STAMP("2026-12-12T18:00:00+05:30")
    monkeypatch.setattr(india_tight_base_archive, "MAX_DATES_PER_CHECK", 1)
    monkeypatch.setattr(india_tight_base_archive, "nse_listing_dates", AsyncMock(return_value={}))
    monkeypatch.setattr(market_archive, "read_bars", AsyncMock(return_value={}))
    monkeypatch.setattr(market_archive, "read_action_windows", AsyncMock(return_value={INDIA: {}}))
    monkeypatch.setattr(market_archive, "store_bars", AsyncMock())
    fetch = AsyncMock(side_effect=[httpx.ReadTimeout("archive unavailable"), {INDIA: {"close": 100}}])
    monkeypatch.setattr(india_tight_base_archive, "bar_file", fetch)

    async with FakeRedis() as redis:
        @asynccontextmanager
        async def cache():
            yield redis

        monkeypatch.setattr(india_tight_base_archive, "redis_client", cache)
        first = await india_tight_base_archive.repair_india_tight_base_archive(None, identities, schedules, {}, observed)
        second = await india_tight_base_archive.repair_india_tight_base_archive(None, identities, schedules, {}, observed)

    assert first["session_files_attempted"] == 1 and first["session_file_failures"] == {"request timed out": 1}
    assert second["session_files_attempted"] == 1 and second["session_files_deferred"] == 1
    assert second["session_files_used"] == 1
    assert [call.args[3] for call in fetch.await_args_list] == list(days)
    assert market_archive.store_bars.await_args.args[-1] == {INDIA: {days[1]: {"close": 100}}}


@pytest.mark.asyncio
async def test_repair_uses_retained_bse_file_for_historical_isin_during_network_cooldown(monkeypatch, db_factory):
    from app.domains.scorecards import india_tight_base_archive as repair, india_tight_base_identity as identity

    listing, date_with_archive, missing = "BSE:JOJO", "2026-09-11", "2026-09-10"
    transition = identity.SPLITS[listing]
    now = STAMP("2026-12-29T16:00:00+05:30")
    schedule = {day: day + "T15:30:00+05:30" for day in (missing, date_with_archive, transition.effective)}
    official = market_archive.bse_bar_csv_url(date_with_archive)
    raw = ("TradDt,ISIN,TckrSymb,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol\n"
           f"{date_with_archive},{transition.previous_isin},JOJO,200,220,190,210,450\n").encode()
    monkeypatch.setattr(repair, "MAX_DATES_PER_CHECK", 1)
    monkeypatch.setattr(repair, "nse_listing_dates", AsyncMock(return_value={}))
    download = AsyncMock(side_effect=AssertionError("Available archives take priority"))
    monkeypatch.setattr(repair.closing_market, "venue_archive_download", download)

    async with FakeRedis() as redis, db_factory.begin() as db:
        @asynccontextmanager
        async def cache():
            yield redis

        monkeypatch.setattr(repair, "redis_client", cache)
        await redis.set(repair.cache_file_key("BSE", date_with_archive), json.dumps({
            "url": official, "received_at": now.isoformat(), "gzip": b64encode(compress(raw)).decode(),
        }))
        await redis.set(f"tech3:bar-retry:BSE:{date_with_archive}", "1")
        exact = {listing: transition.new_isin}
        report = await repair.repair_india_tight_base_archive(db, exact, {"BSE": schedule}, {}, now)
        restored = await identity.read_bars(db, exact, schedule, now, {listing: transition})

    download.assert_not_awaited()
    assert report["session_files_attempted"] == report["session_files_used"] == 1
    assert report["session_file_receipts"][0]["cache"] == "hit"
    assert restored[listing][date_with_archive]["close"] == 210
    assert set(restored[listing]) == {date_with_archive}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("listing", "isin", "days", "known_by", "factor", "reason", "evidence"),
    [
        (
            "NSE:TRIVENI", "INE256C01024", ("2026-07-21", "2026-07-22", "2026-07-23"),
            "2026-08-04T00:00:00+05:30", 0.866, "verified_demerger_chart_basis",
            "_COST_OF_ACQUISITION_TPTL.pdf",
        ),
        (
            "NSE:INOXGREEN", "INE510W01014", ("2026-07-30", "2026-07-31", "2026-08-03"),
            "2026-08-01T00:00:00+05:30", 174.0 / 175.25, "verified_demerger_price_discovery",
            "20260731_F_0000.csv.zip",
        ),
    ],
)
async def test_chart_uses_verified_demerger_price_basis_without_adjusting_volume(
        db_factory, listing, isin, days, known_by, factor, reason, evidence):
    from app.domains.runs.log_safety import safe_details
    from app.domains.scorecards.og_advice_sources import archived_windows

    schedule = {day: day + "T15:30:00+05:30" for day in days}
    decision = STAMP("2026-12-29T16:00:00+05:30")
    event = {"date": days[1], "kind": "Demerger", "multiplier": None}
    source = market_archive.nse_action_url(*(date.fromisoformat(day) for day in (days[0], days[-1])))
    original = {day: india_candle(listing, isin, day, close, close) for day, close in schedule.items()}
    identities = {listing: isin}
    async with db_factory.begin() as db:
        await market_archive.store_bars(db, "india", identities, {listing: original})
        await market_archive.store_action_windows(db, identities, days[0], days[-1], {isin: [event]}, source,
                                                  STAMP(schedule[days[-1]]))
        opts = {"schedules": {"NSE": schedule}, "required_sessions": len(days)}
        details = {}
        windows = await archived_windows(db, "india", identities, decision, decision, gaps={}, gap_details=details, **opts)
        early_cutoff = STAMP(known_by) - timedelta(seconds=1)
        early_schedule = {day: close for day, close in schedule.items() if STAMP(close) <= early_cutoff}
        early = await archived_windows(db, "india", identities, early_cutoff, decision, gaps={},
                                       schedules={"NSE": early_schedule}, required_sessions=len(early_schedule))

    bars = dict(windows[listing]["bars"])
    expected_pre = tuple(original[days[0]][field] * factor for field in ("open", "high", "low", "close"))
    assert bars[days[0]] == pytest.approx((*expected_pre, 30))
    assert bars[days[1]][3:] == (102, 30)
    assert details[listing]["normalized_sessions"] == len(days)
    audit = safe_details({"listing_coverage": [details[listing]]})["listing_coverage"][0]
    assert audit["action_receipts"][0]["price_factor"] == pytest.approx(factor)
    assert audit["action_receipts"][0]["volume_factor"] == 1
    assert audit["action_receipts"][0]["reason"] == reason
    assert any(source["url"].endswith(evidence) for source in audit["action_sources"])
    assert days[0] not in dict(early[listing]["bars"])


@pytest.mark.asyncio
async def test_listing_age_reads_and_reuses_the_exact_official_nse_identity(monkeypatch):
    from app.domains.scorecards import india_tight_base_archive

    raw = (f"SYMBOL, SERIES, ISIN NUMBER, DATE OF LISTING\n"
           f"ENRIN,BE,{ISIN},15-JUL-2026\n"
           "OTHER,EQ,INE1NPP01018,15-JUL-2026\n"
           "INVIT,IV,INE1NPP01019,15-JUL-2026\n").encode()
    sme = b"SYMBOL,SERIES,ISIN_NUMBER,DATE_OF_LISTING,\nCREDENT,ST,INE1KPX01025,20-Aug-26,\n"
    download = AsyncMock(side_effect=[raw, sme])
    monkeypatch.setattr(india_tight_base_archive, "download", download)
    identities = {INDIA: ISIN, "NSE:OTHER": "INE1NPP01017", "NSE:INVIT": "INE1NPP01019",
                  "NSE:CREDENT": "INE1KPX01025"}
    async with FakeRedis(decode_responses=True) as cache:
        for _ in range(2):
            assert await india_tight_base_archive.nse_listing_dates(None, cache, identities) == {
                INDIA: "2026-07-15", "NSE:CREDENT": "2026-08-20",
            }
    assert [call.args[1] for call in download.await_args_list] == [url for url, _ in india_tight_base_archive.NSE_LISTS]


@pytest.mark.asyncio
async def test_tight_base_reads_and_retains_the_official_uncompressed_bse_archive(db_factory):
    from app.domains.scorecards import india_tight_base_archive

    listing, isin, day = "BSE:AAYUSHBULL", "INE777X01017", "2026-12-11"
    close = day + "T15:30:00+05:30"
    url = market_archive.bse_bar_csv_url(day)
    rows = ("TradDt,TckrSymb,FinInstrmId,ISIN,SctySrs,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol\n"
            f"{day},AAYUSHBULL,540718,{isin},M,1340,1370,1335,1352.30,51625\n")
    received = []

    def respond(request):
        assert str(request.url) == url
        assert request.headers["User-Agent"] == "Cred-X/1.0"
        received.append(url)
        return httpx.Response(200, content=rows.encode())

    async with FakeRedis() as cache, httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await india_tight_base_archive.bar_file(client, cache, "BSE", day, close, {listing: isin})
        assert result[listing]["close"] == 1352.30
        assert result[listing]["url"] == url
        assert await india_tight_base_archive.bar_file(client, cache, "BSE", day, close, {listing: isin}) == result
    assert received == [url]
    async with db_factory.begin() as db:
        await market_archive.store_bars(db, "india", {listing: isin}, {listing: {day: result[listing]}})
        history = await market_archive.read_bars(db, "india", {listing: isin}, {day: close}, datetime.now(timezone.utc))
        assert history[listing][day]["url"] == url


@pytest.mark.asyncio
@pytest.mark.parametrize("bar_sessions,action_sessions", [(50, 50), (80, 50), (80, 49)])
async def test_partial_bse_indicator_recovery_reads_the_verified_exchange_feed(db_factory, monkeypatch,
                                                                              bar_sessions, action_sessions):
    from app.domains.bottom_fishing import archive_readiness
    from app.domains.scorecards import india_run_technicals as technicals
    from app.domains.scorecards.csv_scorecard_schema import INPUTS

    listing, isin = "BSE:ABCAPITAL", "INE674K01013"
    cutoff = datetime.now(timezone.utc) - timedelta(days=1)
    schedule = technical_sources.session_calendar(cutoff, "BSE", [], bar_sessions)
    assert len(schedule) == bar_sessions
    start, end = list(schedule)[-action_sessions], next(reversed(schedule))
    observations = {day: india_candle(listing, isin, day, close, (STAMP(close) + timedelta(minutes=30)).isoformat())
                    for day, close in schedule.items()}
    manifest = {"market": "india", "sequence": 367, "stocks": [{"listing": listing, "isin": isin}]}
    values = [None] * len(INPUTS)
    values[technicals.POSITIONS["current price"]] = 99
    rows = {listing: {"values": values, "units": [None] * len(INPUTS), "as_of": cutoff.isoformat()}}
    monkeypatch.setattr(archive_readiness, "archive_scope", AsyncMock(return_value=({"BSE": schedule}, None, None, None)))
    network = AsyncMock(side_effect=AssertionError("Partial indicator recovery must use the archive only"))
    monkeypatch.setattr(httpx.AsyncClient, "send", network)

    async with db_factory.begin() as db:
        assert await market_archive.store_bars(db, "india", {listing: isin}, {listing: observations}) == bar_sessions
        source = market_archive.nse_action_url(date.fromisoformat(start), date.fromisoformat(end))
        assert await market_archive.store_action_windows(db, {listing: isin}, start, end, {isin: []}, source, cutoff) == 1
        repaired, reasons = await technicals.recover_partial_indicators(db, manifest, rows, cutoff.isoformat())
    network.assert_not_awaited()
    if action_sessions < 50:
        assert repaired == rows
        assert "Corporate-action coverage" in reasons[listing]
        return
    assert reasons == {}
    assert repaired[listing]["values"][technicals.POSITIONS["current price"]] == 99
    assert repaired[listing]["values"][technicals.POSITIONS["dma 50"]] == 102
    assert repaired[listing]["values"][technicals.POSITIONS["rsi"]] == 50
    assert repaired[listing]["technical_backfill"]["listing"] == listing
    assert repaired[listing]["technical_backfill"]["first_session"] == start


@pytest.mark.asyncio
async def test_india_archive_preserves_all_share_bases_across_successive_verified_splits(db_factory):
    from app.domains.scorecards import india_tight_base_identity, technical_v3

    listing = "BSE:JOJO"
    split = india_tight_base_identity.SPLITS[listing]
    schedule = {day: f"{day}T15:30:00+05:30" for day in ("2026-08-06", "2026-08-07", "2026-12-11")}
    checked = STAMP("2026-12-12T18:00:00+05:30")
    identities = ("INE312M01016", "INE312M01024", "INE312M01032")
    async with db_factory.begin() as db:
        for (day, close), isin, price in zip(schedule.items(), identities, (100, 50, 10), strict=True):
            raw = india_candle(listing, isin, day, close, (STAMP(close) + timedelta(minutes=30)).isoformat())
            raw.update(dict.fromkeys(("open", "high", "low", "close"), price))
            assert await market_archive.store_bars(db, "india", {listing: isin}, {listing: {day: raw}}) == 1
        verified = {listing: split.new_isin}
        transitions = india_tight_base_identity.split_transitions(verified, schedule)
        bars = await india_tight_base_identity.read_bars(db, verified, schedule, checked, transitions)
        assert [bars[listing][day]["isin"] for day in schedule] == list(identities)
        assert [india_tight_base_identity.archive_identities_on(verified, schedule, day)[listing]
                for day in schedule] == list(identities)
        ledger = split.adjust_ledger({"actions": [], "sources": []})
        normalized, errors = technical_v3.normalise(bars[listing].values(), list(schedule), ledger["actions"], checked.isoformat())
        assert not errors
        assert [normalized[day][3] for day in schedule] == [10, 10, 10]


def test_fully_paid_camlin_rights_use_exact_nse_close_and_keep_share_volume():
    from app.domains.scorecards import india_tight_base_identity, technical_v3

    listing, isin = "NSE:CAMLINFINE", "INE052I01032"
    before, ex_date = "2026-12-17", "2026-12-18"
    days = (before, ex_date)
    rows = tuple((day, {**dict.fromkeys(("open", "high", "low", "close"), price),
                        "kind": "daily_bar", "volume": 4000, "isin": isin, "basis": "venue-raw",
                        "as_of": day + "T15:30:00+05:30", "url": market_archive.india_bar_url("NSE", day)})
                 for day, price in zip(days, (125, 115), strict=True))
    actions = [{"date": ex_date, "kind": "Rights Issue of Equity Shares", "multiplier": None}]
    receipt = india_tight_base_identity.rights_price_receipt(listing, isin, actions, rows)
    prices, faults = technical_v3.normalise([row for _, row in rows], days, actions, ex_date + "T15:31:00+05:30",
                                           price_factors={receipt["session"]: receipt["price_factor"]})
    assert not faults and receipt["session"] == ex_date
    assert prices[before][3] == pytest.approx((125 * 290 + 74 * 51) / 341)
    assert prices[before][4] == prices[ex_date][4] == 4000
    assert prices[ex_date][3] == 115
    wrong_venue = ((before, {**rows[0][1], "url": market_archive.india_bar_url("BSE", before)}), rows[1])
    assert india_tight_base_identity.rights_price_receipt(listing, isin, actions, wrong_venue) is None
    assert india_tight_base_identity.rights_price_receipt(listing, "INE052I20024", actions, rows) is None
    assert actions[0]["multiplier"] is None


@pytest.mark.asyncio
async def test_tight_base_crosses_a_verified_split_on_the_exchange_share_basis(db_factory):
    from app.domains.scorecards import india_tight_base_identity, technical_v3

    listing = "NSE:KMEW"
    before, after = "2026-11-05", "2026-11-06"
    schedule = {day: day + "T15:30:00+05:30" for day in (before, after)}
    checked = STAMP("2026-12-12T18:00:00+05:30")
    split = india_tight_base_identity.SPLITS[listing]
    identities = {listing: split.new_isin}
    assert not india_tight_base_identity.split_transitions({listing: split.previous_isin}, schedule)
    assert not india_tight_base_identity.split_transitions(identities, {after: schedule[after]})
    async with db_factory.begin() as db:
        for day in schedule:
            isin = split.isin_on(day)
            bar = india_candle(listing, isin, day, schedule[day], checked.isoformat())
            await market_archive.store_bars(db, "india", {listing: isin}, {listing: {day: bar}})
        splits = india_tight_base_identity.split_transitions(identities, schedule)
        history = await india_tight_base_identity.read_bars(db, identities, schedule, checked, splits)
    assert history[listing][before]["isin"] == split.previous_isin
    assert history[listing][after]["isin"] == split.new_isin
    actions = split.adjust_ledger({"actions": [{"kind": "face value split", "date": after, "multiplier": None}], "sources": []})
    bars, faults = technical_v3.normalise(list(history[listing].values()), list(schedule), actions["actions"], checked.isoformat())
    assert not faults
    assert bars[before][3:] == (102 / 5, 30 * 5)
    assert bars[after][3:] == (102, 30)


@pytest.mark.asyncio
async def test_tight_base_reuses_overlapping_saved_exchange_action_receipts(db_factory):
    from app.domains.bottom_fishing.closing_inputs import save_session
    from app.domains.scorecards.india_tight_base_archive import first_action_gap, retain_closing_action_windows

    first, last = "2026-06-11", "2026-12-11"
    observed = STAMP("2026-12-12T18:06:00+05:30")
    keys, windows = {INDIA: ISIN}, {INDIA: (first, last)}
    async with db_factory.begin() as db:
        for start, end, face_value in ((first, "2026-09-01", 5), ("2026-08-30", last, 2)):
            await save_session(db, date.fromisoformat(end), f"close-actions:{start}", {
                "evidence": [{"isin": ISIN, "exDate": "31-Aug-2026",
                              "subject": f"Face Value Split from Rs. 10 to Rs. {face_value}"}],
            }, STAMP(end + "T18:00:00+05:30"))

        early = STAMP("2026-12-11T17:00:00+05:30")
        await retain_closing_action_windows(db, keys, first, last, early)
        missing_days = {}
        assert await market_archive.read_action_windows(db, keys, windows, early, combine=True,
                                                        missing_days=missing_days) == {}
        assert first_action_gap(keys, windows, missing_days) == ("2026-09-02", last)
        await retain_closing_action_windows(db, keys, first, last, observed)
        assert await market_archive.read_action_windows(db, keys, windows, observed) == {}
        reused = (await market_archive.read_action_windows(db, keys, windows, observed, combine=True))[INDIA]
        assert reused["actions"][0]["date"] == "2026-08-31"
        assert [event["multiplier"] for event in reused["actions"]] == [5]
        assert len(reused["sources"]) == 2


@pytest.mark.asyncio
async def test_tight_base_prepares_recent_actions_before_older_gaps(db_factory, monkeypatch):
    from app.domains.bottom_fishing import archive_readiness
    from app.domains.scorecards import india_tight_base_archive as archive, og_advice_sources

    end = date(2026, 12, 11)
    start = end - timedelta(days=126)
    now = STAMP("2026-12-12T12:00:00+05:30")
    schedule = {day.isoformat(): day.isoformat() + "T15:30:00+05:30" for day in archive.action_days(start, end)}

    async def exchange(_, __, first, last):
        first, last = date.fromisoformat(first), date.fromisoformat(last)
        # Verified coverage can contain zero relevant events for the requested listing.
        rows = [{"isin": "INE1NPP01018", "exDate": last.strftime("%d-%b-%Y"), "subject": "Dividend"}]
        return rows, market_archive.nse_action_url(first, last), now

    fetch = AsyncMock(side_effect=exchange)
    monkeypatch.setattr(archive, "action_receipt", fetch)
    cache = FakeRedis(decode_responses=True)
    await archive.warm_action_history(db_factory, None, cache, start, end, now)
    await archive.warm_action_history(db_factory, None, cache, start, end, now)
    fetch.assert_awaited_once_with(None, cache, "2026-11-28", "2026-12-11")
    await cache.delete("tight-base:action-prep:v1")
    await archive.warm_action_history(db_factory, None, cache, start, end, now)
    assert fetch.await_args.args[-2:] == ("2026-11-14", "2026-11-27")

    repair = AsyncMock(side_effect=AssertionError("A verified recent rejection requires no recovery reads"))
    monkeypatch.setattr(archive, "repair_india_tight_base_archive", repair)
    monkeypatch.setattr(archive_readiness, "archive_scope", AsyncMock(return_value=({"NSE": schedule}, None, None, None)))
    async with db_factory.begin() as db:
        identities = {INDIA: ISIN}
        observations = {day: india_candle(INDIA, ISIN, day, close, now.isoformat(), high=120.0)
                        for day, close in schedule.items()}
        await market_archive.store_bars(db, "india", identities, {INDIA: observations})
        listing = {"exchange": "NSE", "symbol": "ENRIN", "isin": ISIN}
        charts, coverage = await og_advice_sources.india_tight_base_assessment(
            db, [(listing, None, None)], now, recover=True)
        assert charts == {}
        assert coverage == {"candidates": 1, "qualified": 0, "unverified": 0, "verified_short_window_rejections": 1}
        assert await market_archive.read_action_windows(db, identities, {INDIA: (start.isoformat(), end.isoformat())},
                                                        now, combine=True) == {}
    repair.assert_not_awaited()
    await cache.aclose()


@pytest.mark.asyncio
async def test_india_chart_recovery_sweeps_598_gaps_and_preserves_verified_batches(db_factory, monkeypatch):
    from app.domains.bottom_fishing import archive_readiness
    from app.domains.scorecards import india_tight_base_archive, india_tight_base_upstox, og_advice_sources
    from app.domains.scorecards.india_chart_recovery import ChartRecovery

    cutoff = STAMP("2026-12-16T15:45:00+05:30")
    schedule = technical_sources.session_calendar(cutoff, "NSE", [], 127)
    bars = list(zip(schedule, [(104, 108, 100, 104, 200_000)] * 119
                    + [(102, 104, 101, 102, 100_000)] * 7 + [(101, 104, 100, 101, 150_000)], strict=True))
    listing_ids = {f"NSE:GAP{index:03}": f"INE{index:09}" for index in range(598)}
    resolutions = [({"exchange": "NSE", "symbol": key.split(":")[1], "isin": value}, None, None)
                   for key, value in listing_ids.items()]
    priority_listing = "NSE:GAP597"
    archived_reads, exchange_batches, upstox_batches = [], [], []

    async def network_repair(db, keys, *args):
        exchange_batches.append(list(keys))
        return {"actions": "NSE request timed out"}

    async def windows(db, market, keys, decision, observed, *, gaps, private=None, **kwargs):
        if private:
            upstox_batches.append(list(keys))
        else:
            archived_reads.append(len(keys))
        for key in keys:
            gaps[key] = "actions"
        if private and len(upstox_batches) == 1:
            return {priority_listing: {"bars": bars, "action_sources": ["Upstox test receipt"]}}
        return {}

    @asynccontextmanager
    async def private_recovery(owner):
        assert owner == 42
        yield SimpleNamespace(stats={}, calls=0, failures={}, stop=None)

    monkeypatch.setattr(archive_readiness, "archive_scope", AsyncMock(return_value=({"NSE": schedule}, None, None, None)))
    monkeypatch.setattr(india_tight_base_archive, "index_action_history", AsyncMock(return_value=0))
    monkeypatch.setattr(india_tight_base_archive, "repair_india_tight_base_archive", network_repair)
    monkeypatch.setattr(india_tight_base_upstox, "private_recovery", private_recovery)
    monkeypatch.setattr(og_advice_sources, "archived_windows", windows)

    saved = None
    for batch in range(1, 8):
        state = ChartRecovery.restore(saved, {})
        async with db_factory.begin() as db:
            charts, coverage = await og_advice_sources.india_tight_base_assessment(
                db, resolutions, cutoff, recover=True, owner=42, recovery=state, priority={priority_listing: 0})
        saved = state.snapshot()
        assert coverage["candidates"] == 598 and coverage["unverified"] == 597
        assert coverage["recovery_batch"]["batches"] == batch
        assert set(charts) == {priority_listing} and "bars" not in charts[priority_listing]
        if batch == 6:
            assert coverage["recovery_batch"]["remaining_in_sweep"] == 0

    assert archived_reads[0] == 598
    assert exchange_batches == upstox_batches
    assert [len(batch) for batch in exchange_batches] == [100] * 5 + [98, 100]
    assert exchange_batches[0][0] == priority_listing
    first_sweep = [key for batch in exchange_batches[:6] for key in batch]
    assert len(set(first_sweep)) == len(first_sweep) == 598
    assert priority_listing not in exchange_batches[6]


@pytest.mark.asyncio
async def test_india_scan_checks_cached_upstox_actions_outside_the_network_batch(db_factory, monkeypatch):
    from app.domains.bottom_fishing import archive_readiness
    from app.domains.scorecards import india_tight_base_archive, india_tight_base_identity, india_tight_base_upstox, og_advice_sources

    captured = STAMP("2026-12-17T11:22:00+05:30")
    schedule = technical_sources.session_calendar(captured, "NSE", [], 127)
    first, last = next(iter(schedule)), next(reversed(schedule))
    identities = {f"NSE:CACHED{n:03}": f"INE{n:09}" for n in range(105)}
    resolutions = [({"exchange": "NSE", "symbol": key.split(":")[1], "isin": isin}, None, None)
                   for key, isin in identities.items()]
    candles = {
        key: {day: india_candle(key, isin, day, stamp, captured.isoformat()) for day, stamp in schedule.items()}
        for key, isin in identities.items()
    }
    cache = FakeRedis(decode_responses=True)
    for isin in identities.values():
        await cache.set(f"{india_tight_base_upstox.PRIVATE_CACHE}:42:{india_tight_base_upstox.action_key(isin, first, last)}",
                        json.dumps({"actions": [], "ex_dates": [], "missing_cash_date": False}))

    @asynccontextmanager
    async def redis_client():
        yield cache

    repair = AsyncMock(side_effect=AssertionError("Covered listings require zero exchange requests"))
    monkeypatch.setattr(india_tight_base_upstox, "redis_client", redis_client)
    monkeypatch.setattr(archive_readiness, "archive_scope", AsyncMock(return_value=({"NSE": schedule}, None, None, None)))
    monkeypatch.setattr(india_tight_base_identity, "read_bars", AsyncMock(return_value=candles))
    monkeypatch.setattr(india_tight_base_archive, "repair_india_tight_base_archive", repair)
    async with db_factory.begin() as db:
        _, coverage = await og_advice_sources.india_tight_base_assessment(db, resolutions, captured, recover=True, owner=42)
    assert coverage["candidates"] == 105 and coverage["unverified"] == 0
    assert coverage["archive_check"]["private_cached_action_windows"] == 105
    assert await india_tight_base_upstox.cached_action_windows(8, identities, schedule) == {}
    assert await india_tight_base_upstox.cached_action_windows(42, identities, dict(list(schedule.items())[:-1])) == {}
    repair.assert_not_awaited()
    await cache.aclose()


@pytest.mark.asyncio
async def test_bar_versions_move_forward_only_with_exact_identity_and_known_vintage(db_factory):
    day, close = "2026-11-25", "2026-11-25T15:30:00+05:30"
    first = india_candle(INDIA, ISIN, day, close, "2026-11-25T12:01:00+00:00",
                         published_at="2026-11-25T12:00:00+00:00")
    revision = {**first, "close": 103, "received_at": "2026-11-27T05:00:00+00:00",
                "published_at": "2026-11-25T11:59:00+00:00"}
    private = {**first, "url": "https://api.upstox.com/v2/history", "close": 100}
    async with db_factory.begin() as db:
        assert await market_archive.store_bars(db, "india", {INDIA: ISIN}, {INDIA: {day: first}}) == 1
        assert await market_archive.store_bars(db, "india", {INDIA: ISIN}, {INDIA: {day: first}}) == 0
        assert await market_archive.store_bars(db, "india", {INDIA: ISIN}, {INDIA: {day: revision}}) == 1
        assert await market_archive.store_bars(db, "india", {INDIA: ISIN}, {INDIA: {day: private}}) == 0
        read = market_archive.read_bars
        assert await read(db, "india", {INDIA: ISIN}, {day: close}, STAMP("2026-11-25T12:00:00+00:00")) == {}
        early = await read(db, "india", {INDIA: ISIN}, {day: close}, STAMP("2026-11-25T12:01:00+00:00"))
        assert early[INDIA][day] == first
        late = await read(db, "india", {INDIA: ISIN}, {day: close}, STAMP("2026-11-27T10:00:00+00:00"))
        assert late[INDIA][day] == revision
        assert await read(db, "india", {INDIA: "INE1NPP01019"}, {day: close}, STAMP("2026-11-27T10:00:00+00:00")) == {}
        assert await read(db, "india", {INDIA: ISIN}, {day: close.replace("15:30", "15:35")},
                          STAMP("2026-11-27T10:00:00+00:00")) == {}


@pytest.mark.asyncio
async def test_action_windows_require_real_observation_containment_and_same_isin(db_factory):
    bse = "BSE:1234"
    source = "https://www.nseindia.com/api/corporates-corporateActions?index=equities&from_date=05-11-2026&to_date=30-11-2026"
    start, end = "2026-11-05", "2026-11-30"
    observed = STAMP("2026-11-30T16:00:00+05:30")
    split = {"date": "2026-11-20", "kind": "split", "multiplier": 2}
    rights = {"date": "2026-11-06", "kind": "rights", "multiplier": None}
    async with db_factory.begin() as db:
        save = market_archive.store_action_windows
        assert await save(db, {INDIA: ISIN}, start, end, {ISIN: [split, rights]}, source, observed) == 1
        assert await save(db, {INDIA: ISIN}, start, end, {ISIN: [split]}, source, observed.replace(tzinfo=None)) == 0
        read = market_archive.read_action_windows
        subset = {bse: ("2026-11-10", end)}
        assert await read(db, {bse: ISIN}, subset, observed - timedelta(seconds=1)) == {}
        assert await read(db, {bse: ISIN}, {bse: ("2026-11-04", end)}, observed) == {}
        result = await read(db, {bse: ISIN}, subset, observed)
        assert result[bse]["actions"] == [split]
        assert STAMP(result[bse]["observed_at"]) == observed


@pytest.mark.asyncio
async def test_us_warm_history_replays_and_only_refreshes_gaps_with_split_safe_overlap(db_factory, monkeypatch):
    schedule = {day: f"{day}T16:00:00-05:00" for day in ("2026-11-25", "2026-11-27", "2026-11-30", "2026-12-01")}
    cutoff = STAMP("2026-12-01T21:30:00-05:00")
    first_three = dict(list(schedule.items())[:-1])
    received_at = "2026-12-01T12:00:00-05:00"
    prior = {day: us_candle(US, close, received_at) for day, close in first_three.items()}
    auth_url = "https://query2.finance.yahoo.com/v8/finance/chart/GOOD?token=private"
    async with db_factory.begin() as db:
        assert await market_archive.store_bars(db, "us", {US: US_IDENTITY}, {US: prior}) == 3
        day, close = next(iter(schedule.items()))
        assert await market_archive.store_bars(db, "us", {US: US_IDENTITY},
                                               {US: {day: us_candle(US, close, received_at, url=auth_url)}}) == 0

    monkeypatch.setattr(us_market, "sessions", lambda *args: schedule)
    monkeypatch.setattr(us_market, "read_bottom_prices", AsyncMock(return_value={}))
    monkeypatch.setattr(us_market, "save_bottom_prices", AsyncMock())
    loads = []

    async def history(client, key, as_of, requested, *, telemetry):
        loads.append(list(requested))
        telemetry["public_archive_http_requests"] += 1
        return {day: us_candle(key, close, received_at, open=51, high=52, low=50)
                | {"close": 51} for day, close in requested.items()}

    monkeypatch.setattr(us_market, "history", history)
    # Give the simulated capture an exact, knowable same-day receipt for warm replays.
    monkeypatch.setattr(us_market, "captured_history",
                        lambda rows, identity: {day: {**row, "received_at": as_observed}
                                                for day, row in rows.items()})
    as_observed = cutoff.isoformat()
    stats = {}
    _, changed = await us_market.histories({US}, cutoff, 4, identities={US: US_IDENTITY}, archive_stats=stats)
    assert loads == [["2026-11-30", "2026-12-01"], list(schedule)]
    assert {row["close"] for row in changed[US].values()} == {51}
    assert (stats["bar_hits"], stats["bar_misses"], stats["public_archive_http_requests"], stats["bars_written"]) == (3, 1, 2, 4)

    loads.clear()
    stats = {}
    _, replay = await us_market.histories({US}, cutoff, 4, identities={US: US_IDENTITY}, archive_stats=stats)
    assert loads == []
    assert {row["close"] for row in replay[US].values()} == {51}
    assert (stats["bar_hits"], stats["bar_misses"], stats["public_archive_http_requests"]) == (4, 0, 0)

    # A frozen historical decision must restore the pre-revision observations.
    async with db_factory() as db:
        older = await market_archive.read_bars(db, "us", {US: US_IDENTITY}, schedule, cutoff - timedelta(seconds=1))
    assert {row["close"] for row in older[US].values()} == {102}

    # A new trading day can change the split basis before its daily bar exists.
    during_next_session = STAMP("2026-12-02T10:00:00-05:00")
    as_observed = during_next_session.isoformat()
    stats = {}
    _, market_open = await us_market.histories({US}, during_next_session, 4, identities={US: US_IDENTITY},
                                               archive_stats=stats)
    assert loads == [["2026-12-01"]]
    assert stats["basis_refreshes"] == 1
    assert {row["close"] for row in market_open[US].values()} == {51}

    loads.clear()
    stats = {}
    await us_market.histories({US}, during_next_session, 4, identities={US: US_IDENTITY}, archive_stats=stats)
    assert loads == []
    assert stats["basis_refreshes"] == 0


@pytest.mark.asyncio
async def test_us_recheck_returns_complete_revised_window_without_changing_old_vintage(db_factory, monkeypatch):
    schedule = {day: f"{day}T16:00:00-05:00" for day in ("2026-11-30", "2026-12-01")}
    old_receipt = STAMP("2026-12-01T16:20:00-05:00")
    cutoff = STAMP("2026-12-02T10:00:00-05:00")
    prior = {day: us_candle(US, close, old_receipt.isoformat()) for day, close in schedule.items()}
    async with db_factory.begin() as db:
        await market_archive.store_bars(db, "us", {US: US_IDENTITY}, {US: prior})

    monkeypatch.setattr(us_market, "sessions", lambda *_: schedule)
    monkeypatch.setattr(us_market, "read_bottom_prices", AsyncMock(return_value={}))
    monkeypatch.setattr(us_market, "save_bottom_prices", AsyncMock())
    monkeypatch.setattr(us_market, "captured_history", lambda rows, _identity: rows)
    loads = []

    async def history(_client, listing, _cutoff, requested, **_options):
        loads.append(tuple(requested))
        return {day: us_candle(listing, close, cutoff.isoformat(), open=51, high=52, low=50) | {"close": 51}
                for day, close in requested.items()}

    monkeypatch.setattr(us_market, "history", history)
    stats = {}
    _, result = await us_market.histories({US}, cutoff, 2, identities={US: US_IDENTITY}, archive_stats=stats)
    assert loads == [("2026-12-01",), tuple(schedule)]
    assert {value["close"] for value in result[US].values()} == {51}
    assert stats["bars_written"] == 2
    async with db_factory() as db:
        older = await market_archive.read_bars(db, "us", {US: US_IDENTITY}, schedule, old_receipt)
    assert {value["close"] for value in older[US].values()} == {102}


@pytest.mark.asyncio
@pytest.mark.parametrize("target_kind", ["official", "other_host", "different_dates", "malformed_url"])
async def test_nse_action_redirect_preserves_official_source_and_exact_window(target_kind):
    start, end = date(2026, 7, 30), date(2026, 12, 7)
    official = market_archive.nse_action_url(start, end)
    legacy = official.replace("nseindia.in", "nseindia.com")
    targets = {"official": official, "other_host": official.replace("nseindia.in", "example.com"),
               "different_dates": official.replace("07-12-2026", "08-12-2026"),
               "malformed_url": official.replace("nseindia.in", "nseindia.in:bad")}
    requests = []
    rows = [{"exDate": "18-Nov-2026", "subject": "Dividend", "isin": ISIN}]

    def respond(request):
        requests.append(str(request.url))
        if str(request.url) == legacy:
            return httpx.Response(302, headers={"Location": targets[target_kind]})
        return httpx.Response(200, json=rows)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        if target_kind == "official":
            assert await technical_sources.fetch_nse_action_window(client, legacy, start, end) == (rows, official)
            assert requests == [legacy, official]
        else:
            with pytest.raises(httpx.HTTPError):
                await technical_sources.fetch_nse_action_window(client, legacy, start, end)
            assert requests == [legacy]


@pytest.mark.asyncio
async def test_india_technical_warm_replay_needs_no_exchange_file_or_actions_download(db_factory, monkeypatch):
    bse = "BSE:1451"
    benchmark_isin = "INF204KB14I2"
    metadata = {INDIA: {"isin": ISIN, "tick": .05}, bse: {"isin": ISIN, "tick": .05},
                BENCHMARK: {"isin": benchmark_isin, "tick": .01}}
    monkeypatch.setattr(technical_sources, "technical_instruments", AsyncMock(return_value=metadata))
    monkeypatch.setattr(technical_sources, "technical_instruments_observed_at",
                        lambda: STAMP("2026-11-23T18:30:00+05:30"))
    monkeypatch.setattr(technical_sources, "equity_analysis_configured_for", lambda *args: False)
    monkeypatch.setattr(technical_sources, "redis_client", lambda: None)
    recovered_at = STAMP("2026-11-23T20:31:00+05:30")

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return recovered_at.astimezone(tz)

    monkeypatch.setattr(technical_sources, "datetime", Clock)
    files = []

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get(self, *args, **kwargs):
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"data": []})

        @asynccontextmanager
        async def stream(self, method, url):
            files.append(url)
            day = datetime.strptime(url.split("_")[-3], "%Y%m%d").date()
            published = datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc)

            async def chunks():
                yield b"test"

            yield SimpleNamespace(raise_for_status=lambda: None, aiter_bytes=chunks,
                                  headers={"last-modified": format_datetime(published)})

    def extract(data, venue, day, close, wanted, url):
        return {key: [india_candle(key, identity, day, close, close)] for key, identity in wanted.items()}

    monkeypatch.setattr(technical_sources.httpx, "AsyncClient", Client)
    monkeypatch.setattr(technical_sources, "extract_archive", extract)
    actions = AsyncMock(return_value=b'[{"exDate":"18-Nov-2026","subject":"Dividend","isin":"INE1NPP01017"}]')
    monkeypatch.setattr(technical_sources, "download", actions)
    manifest = {"as_of": "2026-11-23T20:30:00+05:30", "owner_id": 900, "market": "india",
                "stocks": [{"listing": INDIA, "isin": ISIN}, {"listing": bse, "isin": ISIN}]}

    cold = await technical_sources.collect(manifest, "test", sessions=2, durable=True)
    assert len(files) == 4
    assert actions.await_count == 1
    expected = market_archive.nse_action_url(date(2026, 8, 10), date(2026, 11, 23))
    assert actions.call_args.args[1] == expected.replace("www.nseindia.in", "www.nseindia.com")
    assert cold["market_archive"]["bars_written"] == 6
    assert cold["market_archive"]["action_windows_written"] == 2
    assert cold["market_archive"]["identities_written"] == 3
    assert set(cold["technical"]) == {INDIA, bse}

    warm = await technical_sources.collect(manifest, "test", sessions=2, durable=True, recovery_as_of=recovered_at)
    assert len(files) == 4
    assert actions.await_count == 1
    assert warm["market_archive"]["bar_hits"] == 6
    assert warm["market_archive"]["bar_misses"] == 0
    assert warm["market_archive"]["action_window_hits"] == 3
    assert {key: row["input_hash"] for key, row in cold["technical"].items()} == {
        key: row["input_hash"] for key, row in warm["technical"].items()
    }

    monkeypatch.setattr(technical_sources, "technical_instruments", AsyncMock(side_effect=OSError("Provider timeout")))
    fallback = await technical_sources.collect(manifest, "test", sessions=2, durable=True, recovery_as_of=recovered_at)
    assert fallback["market_archive"]["identity_hits"] == 3
    assert fallback["market_archive"]["public_archive_http_requests"] == 0
    assert fallback["market_archive"]["public_action_http_requests"] == 0
    assert set(fallback["technical"]) == {INDIA, bse}


@pytest.mark.asyncio
async def test_saved_india_recovery_reuses_only_its_own_verified_action_cache(monkeypatch):
    from app.domains.bottom_fishing import archive_readiness
    from app.domains.scorecards import india_run_technicals as technicals, og_advice_sources, india_run_fundamentals
    from app.domains.scorecards.screener_parameters import receipt

    cutoff = STAMP("2026-12-15T16:00:00+05:30")
    rows = {INDIA: receipt(2, cutoff.isoformat(), INDIA, [(None, None)] * 33)}
    directory = SimpleNamespace(payload={"instruments": {INDIA: {"isin": ISIN, "series": "EQ"}}})
    monkeypatch.setattr(archive_readiness, "archive_scope", AsyncMock(return_value=({"NSE": {}}, directory, None, None)))
    monkeypatch.setattr(technicals, "_verified_listings", lambda *args: {INDIA: (INDIA, ISIN)})
    monkeypatch.setattr(technicals, "_recover_closes", AsyncMock(return_value=rows))
    monkeypatch.setattr(technicals, "_fill", lambda row, *args: row)
    monkeypatch.setattr(india_run_fundamentals, "recover_fundamentals", AsyncMock(return_value=rows))
    read = AsyncMock(return_value={INDIA: {"verified": True}})
    monkeypatch.setattr(og_advice_sources, "archived_windows", read)
    await technicals.recover(None, 42, {"stocks": [{"listing": INDIA}]}, rows, cutoff)
    assert read.await_count == 1
    assert read.await_args.kwargs["cached_owner"] == 42
    assert read.await_args.args[3] == cutoff
