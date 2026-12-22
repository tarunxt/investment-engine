from datetime import date, datetime
from types import SimpleNamespace
import pytest
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.domains.scorecards import market_archive as archive
from app.domains.scorecards import strategy_archive_outcomes as outcomes
from app.domains.scorecards.market_archive_models import MarketActionWindow, MarketDailyBar
from app.domains.scorecards.strategy_performance_metrics import recommendation_report

INDIA_STOCK = "NSE:FIXTURE"
INDIA_ISIN = "INE123A01016"
INDIA_BENCH = "NSE:NIFTYBEES"
BENCH_ISIN = "INF204KB14I2"
US_STOCK = "NASDAQ:FIXTURE"
US_ID = 'us:["SEC:Fixture","XNAS","Common"]'
US_BENCH = archive.US_BENCHMARK
DAYS = ["2026-12-14", "2026-12-15"]
FRIDAY = "2026-12-11"
KNOWN = datetime.fromisoformat("2026-12-16T12:00:00+00:00")


def make_bar(market, listing, identity, day, price, received=KNOWN):
    time = "T15:30:00+05:30" if market == "india" else "T16:00:00-05:00"
    common = {"kind": "daily_bar", "as_of": day + time, "received_at": received.isoformat(),
              "open": price, "high": price, "low": price, "close": price, "volume": 100}
    if market == "india":
        return {**common, "basis": "venue-raw", "isin": identity,
                "url": archive.india_bar_url(listing.partition(":")[0], day)}
    return {**common, "basis": "provider-split-adjusted", "listing": listing,
            "security_identity": identity, "feed": "yahoo-venue-chart",
            "url": "https://query2.finance.yahoo.com/v8/finance/chart/" + listing.partition(":")[2]}


def test_no_mixed_us_captures_or_missing_bars():
    bars = {day: make_bar("us", US_STOCK, US_ID, day, 100 + i) for i, day in enumerate(DAYS)}
    schedule = {k: v["as_of"] for k,v in bars.items()}
    assert outcomes.comparable_window("us", US_STOCK, US_ID, DAYS, bars, schedule, (), KNOWN)
    changed = {**bars, DAYS[0]: {**bars[DAYS[0]], "received_at": "2026-12-15T23:00:00+00:00"}}
    assert outcomes.comparable_window("us", US_STOCK, US_ID, DAYS, changed, schedule, (), KNOWN) is None
    assert outcomes.comparable_window("us", US_STOCK, US_ID, DAYS, {DAYS[0]: bars[DAYS[0]]}, schedule, (), KNOWN) is None


@pytest.mark.asyncio
async def test_us_archive_recovers_older_complete_capture_without_stitching():
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            for table in (MarketDailyBar, MarketActionWindow):
                await conn.run_sync(table.__table__.create)
        sessions = async_sessionmaker(engine)
        older = datetime.fromisoformat("2026-12-15T23:00:00+00:00")
        future = datetime.fromisoformat("2026-12-17T23:00:00+00:00")
        exact = {US_STOCK: US_ID, US_BENCH: US_BENCH}
        history = {key: {day: make_bar("us", key, identity, day, 100 + (10*i if key == US_STOCK else 0), older)
                         for i, day in enumerate(DAYS)} for key, identity in exact.items()}
        schedule = {day: history[US_STOCK][day]["as_of"] for day in DAYS}
        async with sessions.begin() as db:
            await archive.store_bars(db, "us", exact, history)
            # Newer single-day refresh must not be combined with the first
            # close from another adjusted-price vintage.
            await archive.store_bars(db, "us", exact, {US_STOCK: {DAYS[-1]: make_bar("us", US_STOCK, US_ID, DAYS[-1], 200)}})
            await archive.store_bars(db, "us", exact, {US_STOCK: {d: make_bar("us", US_STOCK, US_ID, d, 999, future) for d in DAYS}})
        async with sessions() as db:
            latest = await archive.read_bars(db, "us", exact, schedule, KNOWN)
            assert outcomes.comparable_window("us", US_STOCK, US_ID, DAYS, latest[US_STOCK], schedule, (), KNOWN) is None
            candidates = await archive.read_us_coherent_captures(db, exact, schedule, KNOWN, capture_limit=2)
            assert all(b["received_at"] != future.isoformat() for capture in candidates[US_STOCK] for b in capture.values())
            cohort = {"manifest": {"stocks": [{"listing": US_STOCK, "identity": US_ID}]}, "screen_day": FRIDAY, "final_day": FRIDAY}
            diagnostics = {}
            result, _, _ = await outcomes.load_outcomes(db, "indmoney_us", [cohort], US_BENCH,
                datetime.fromisoformat("2026-12-16T00:00:00+00:00"), KNOWN, 2, diagnostics=diagnostics)
            assert result[(US_STOCK, FRIDAY, US_ID)]["return"] == pytest.approx(10)
            assert diagnostics["window_status_counts"] == {"complete": 1}
    finally:
        await engine.dispose()


def test_india_split_requires_verified_action_coverage():
    bars = {day: make_bar("india", INDIA_STOCK, INDIA_ISIN, day, p) for day,p in zip(DAYS, (100, 55))}
    schedule = {k: v["as_of"] for k,v in bars.items()}
    assert outcomes.comparable_window("india", INDIA_STOCK, INDIA_ISIN, DAYS, bars, schedule, (), KNOWN) is None
    receipt = SimpleNamespace(start_day=date.fromisoformat(DAYS[0]), end_day=date.fromisoformat(DAYS[-1]),
                              observed_at=KNOWN, source="receipt", actions=[{"date": DAYS[-1], "kind": "split", "multiplier": 2}])
    result = outcomes.comparable_window("india", INDIA_STOCK, INDIA_ISIN, DAYS, bars, schedule, [receipt], KNOWN)
    assert result[DAYS[0]]["open"] == 50
    assert result[DAYS[-1]]["close"] == 55
    receipt.observed_at = datetime.fromisoformat("2026-12-15T00:00:00+00:00")
    assert outcomes.comparable_window("india", INDIA_STOCK, INDIA_ISIN, DAYS, bars, schedule, [receipt], KNOWN) is None


@pytest.mark.asyncio
async def test_india_missing_benchmark_action_receipt_is_reported_not_assumed_empty():
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            for table in (MarketDailyBar, MarketActionWindow):
                await conn.run_sync(table.__table__.create)
        sessions = async_sessionmaker(engine)
        exact = {INDIA_STOCK: INDIA_ISIN, INDIA_BENCH: BENCH_ISIN}
        history = {key: {d: make_bar("india", key, identity, d, 100) for d in DAYS} for key, identity in exact.items()}
        async with sessions.begin() as db:
            await archive.store_bars(db, "india", exact, history)
        async with sessions() as db:
            diagnostic = {}
            cohort = {"manifest": {"stocks": [{"listing": INDIA_STOCK, "isin": INDIA_ISIN}]}, "screen_day": FRIDAY}
            loaded, _, _ = await outcomes.load_outcomes(db, "india", [cohort], INDIA_BENCH,
                datetime.fromisoformat("2026-12-16T00:00:00+00:00"), KNOWN, 2, diagnostics=diagnostic)
            assert loaded == {}
            assert diagnostic["window_status_counts"] == {"benchmark_action_receipt_missing": 1}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("market,stock,identity,benchmark,benchmark_identity", [
    ("india", INDIA_STOCK, INDIA_ISIN, INDIA_BENCH, BENCH_ISIN),
    ("us", US_STOCK, US_ID, US_BENCH, US_BENCH),
])
async def test_frozen_cohort_reads_complete_archive_without_research_packet(market, stock, identity, benchmark, benchmark_identity):
    from app.domains.scorecards import strategy_archive_outcomes as module
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            for table in (MarketDailyBar, MarketActionWindow):
                await conn.run_sync(table.__table__.create)
        session = async_sessionmaker(engine)
        meta = {"listing": stock, ("isin" if market=="india" else "identity"): identity, "screener_runs": ["swing:1"]}
        cohort = {"manifest": {"stocks": [meta]}, "screen_day": FRIDAY, "final_day": FRIDAY,
                  "final": {"rows": [{"listing": stock, "status": "Complete", "action": "Buy New"}]}}
        evidence = {key: {d: make_bar(market, key, ids, d, 100 + (10*i if key == stock else 0)) for i,d in enumerate(DAYS)}
                    for key,ids in ((stock,identity),(benchmark,benchmark_identity))}
        async with session.begin() as db:
            await archive.store_bars(db, market, {stock: identity, benchmark: benchmark_identity}, evidence)
            if market == "india":
                a,b = map(date.fromisoformat, DAYS)
                await archive.store_action_windows(db, {stock: identity, benchmark: benchmark_identity}, *DAYS,
                    {identity: [], benchmark_identity: []}, archive.nse_action_url(a,b), KNOWN.isoformat())
        async with session() as db:
            loaded, latest, status = await module.load_outcomes(db, "india" if market=="india" else "indmoney_us",
                [cohort], benchmark, datetime.fromisoformat("2026-12-16T00:00:00+00:00"), KNOWN, 2)
            assert status == "complete_windows_only"
            actual = loaded[(stock,FRIDAY,identity)]
            assert actual["return"] == pytest.approx(10)
            assert actual["excess"] == pytest.approx(10)
            assert latest == DAYS[-1]
            result = recommendation_report([cohort], {}, benchmark, [], 2, "", set(), archive_outcomes=loaded)
            assert result["stages"][-1]["measured"] == 1
            missing = {**cohort, "manifest": {"stocks": [{"listing": stock, "screener_runs": ["swing:1"]}]}}
            result = recommendation_report([missing], {}, benchmark, [], 2, "", set(), archive_outcomes=loaded)
            assert result["stages"][-1]["measured"] == 0
    finally:
        await engine.dispose()
from app.domains.scorecards.strategy_outcome_backfill import collect_identities, page, complete_us_vintage


def test_scope_excludes_mixed_identity_and_unrelated_strategies():
    identity = "INE001A01013"
    stocks = [
        {"listing": "NSE:A", "isin": identity},
        {"listing": "BSE:A", "isin": identity, "venue_listings": ["NSE:A", "BSE:A"]},
        {"listing": "NSE:B", "isin": "INE002A01013"},
        {"listing": "NSE:B", "isin": "INE003A01013"},
        {"listing": "BSE:C", "isin": "INE004A01013"},
        {"listing": "NSE:D"},
    ]
    exact, actions, conflicts = collect_identities([
        {"strategy": "og", "stocks": stocks},
        {"strategy": "bfs", "stocks": [{"listing": "NSE:E", "isin": "INE005A01013"}]},
        {"strategy": "og", "stocks": None},
    ], "india")
    assert exact == {"NSE:A": identity, "BSE:A": identity, "BSE:C": "INE004A01013"}
    assert actions == {identity}
    assert conflicts == 1


def test_batch_cursor_cycles_all_keys_without_skipping_final_short_page():
    data = {str(i): i for i in range(7)}
    assert list(page(data, 0, 3)) == ["0", "1", "2"]
    assert list(page(data, 1, 3)) == ["3", "4", "5"]
    assert list(page(data, 2, 3)) == ["6"]
    assert page(data, 3, 3) == page(data, 0, 3)
    assert page({}, 20, 3) == {}


def test_pinned_buy_priority_and_full_sweep_are_both_preserved():
    from app.domains.scorecards.strategy_outcome_backfill import buy_priority, prioritized_us_page
    other = 'us:["SEC:Other","XNAS","Common"]'
    exact = {US_STOCK: US_ID, "NASDAQ:OTHER": other, US_BENCH: US_BENCH}
    manifests = {1: {"strategy": "og", "stocks": [{"listing": US_STOCK, "identity": US_ID},
              {"listing": "NASDAQ:OTHER", "identity": other}]},
        2: {"strategy": "og", "stocks": [{"listing": US_STOCK, "identity": other}]}}
    rows = [{"listing": US_STOCK, "status": "Complete", "action": "Buy New"},
            {"listing": "NASDAQ:OTHER", "status": "Complete", "action": "Hold"}]
    assert buy_priority([{"revision_id": 2, "rows": rows}], manifests, exact, "us") == set()
    priority = buy_priority([{"revision_id": 1, "rows": rows}], manifests, exact, "us")
    assert priority == {US_STOCK}
    assert set(prioritized_us_page(exact, priority, 1)) == {US_STOCK}
    assert set(prioritized_us_page(exact, priority, 0)) == {US_STOCK, "NASDAQ:OTHER"}
    # At least one full sweep over larger universes, even if targeted work
    # persists indefinitely.
    broad = {f"NASDAQ:{i:02}": str(i) for i in range(21)}
    observed = set().union(*(set(prioritized_us_page(broad, {"NASDAQ:20"}, i)) for i in range(9)))
    assert observed == set(broad)


def test_only_coherent_complete_adjusted_us_capture_is_already_covered():
    days = {"2026-12-17": "close", "2026-12-18": "close"}
    row = {"received_at": "2026-12-21T12:01:00+00:00", "basis": "provider-split-adjusted",
           "feed": "yahoo-venue-chart", "volume": 120}
    good = dict.fromkeys(days, row)
    assert complete_us_vintage(good, days)
    assert not complete_us_vintage({"2026-12-17": row}, days)
    assert not complete_us_vintage({**good, "2026-12-18": {**row, "received_at": "2026-12-21T12:02:00+00:00"}}, days)
    assert not complete_us_vintage({**good, "2026-12-18": {**row, "volume": None}}, days)
    assert not complete_us_vintage({**good, "2026-12-18": None}, days)


@pytest.mark.asyncio
@pytest.mark.parametrize("market", ["india", "us"])
async def test_bounded_history_repair_persists_verified_bars_and_skips_complete_input(market, monkeypatch):
    from app.domains.scorecards import strategy_outcome_backfill as backfill
    from unittest.mock import AsyncMock
    stock, identity, bench, bench_id = ((INDIA_STOCK, INDIA_ISIN, INDIA_BENCH, BENCH_ISIN)
                                        if market == "india" else (US_STOCK, US_ID, US_BENCH, US_BENCH))
    exact = {stock: identity, bench: bench_id}
    history = {key: {day: make_bar(market, key, id_, day, 100 + i) for i, day in enumerate(DAYS)}
               for key, id_ in exact.items()}
    schedule = {day: history[stock][day]["as_of"] for day in DAYS}
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            for table in (MarketDailyBar, MarketActionWindow):
                await conn.run_sync(table.__table__.create)
        sessions = async_sessionmaker(engine)
        if market == "india":
            async def prices(client, venue, days, wanted):
                assert venue == "NSE"
                return {key: {day: history[key][day] for day in days} for key in wanted}
            async def actions(client, start, end, identities):
                return {id_: {"actions": [], "url": archive.nse_action_url(date.fromisoformat(start), date.fromisoformat(end)),
                              "observed_at": KNOWN.isoformat()} for id_ in identities}
            monkeypatch.setattr(backfill.evidence, "india_prices", prices)
            monkeypatch.setattr(backfill.evidence, "india_actions", actions)
            result = await backfill.india_batch(sessions, None, exact, set(exact.values()), "NSE", schedule, 0, KNOWN)
            assert result["action_receipts"] == 2
            again = await backfill.india_batch(sessions, None, exact, set(exact.values()), "NSE", schedule, 0, KNOWN)
        else:
            fetch = AsyncMock(return_value=history)
            monkeypatch.setattr(backfill.evidence, "us_prices", fetch)
            result = await backfill.us_batch(sessions, None, exact, schedule, 0, KNOWN)
            again = await backfill.us_batch(sessions, None, exact, schedule, 0, KNOWN)
            fetch.assert_awaited_once()
        assert result["stored_bars"] == 4
        assert again["requested_bars"] == again["stored_bars"] == 0
    finally:
        await engine.dispose()



def test_recent_page_is_refreshed_without_starving_historical_pages():
    from app.domains.scorecards.strategy_outcome_backfill import india_session_page
    schedule = {f"2026-12-{day:02}": "close" for day in range(1, 13)}
    assert list(india_session_page(schedule, 0)) == list(schedule)[-3:]
    assert list(india_session_page(schedule, 3)) == list(schedule)[-3:]
    observed = set().union(*(set(india_session_page(schedule, i)) for i in range(6)))
    assert observed == set(schedule)


def test_action_pages_cover_contiguous_calendar_dates_with_bounded_requests():
    from datetime import timedelta
    from app.domains.scorecards.strategy_outcome_backfill import india_action_page
    start, end = date(2026, 9, 21), date(2026, 12, 21)
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    schedule = {day.isoformat(): day.isoformat() + "T15:30:00+05:30" for day in days if day.weekday() < 5}
    pages = {india_action_page(schedule, i) for i in range(20)}
    covered = set()
    for first, last, close in sorted(pages):
        a, b = map(date.fromisoformat, (first, last))
        assert (b - a).days < 30
        assert close[:10] <= last
        assert covered.isdisjoint({a + timedelta(days=i) for i in range((b - a).days + 1)})
        covered.update(a + timedelta(days=i) for i in range((b - a).days + 1))
    assert covered == set(days)


@pytest.mark.asyncio
async def test_india_cross_partition_refresh_replaces_stale_receipt_without_mixing_or_rewriting(monkeypatch):
    from app.domains.scorecards import strategy_outcome_backfill as backfill
    from unittest.mock import AsyncMock
    days = ["2026-11-27", "2026-11-30"]
    first_end = "2026-11-29"  # Actual fixed 30-calendar-day partition boundary
    exact = {INDIA_STOCK: INDIA_ISIN, INDIA_BENCH: BENCH_ISIN}
    history = {key: {day: make_bar("india", key, identity, day, 100 + i)
                     for i, day in enumerate(days)} for key, identity in exact.items()}
    schedule = {day: history[INDIA_STOCK][day]["as_of"] for day in days}
    assert backfill.india_action_page(schedule, 0)[:2] == (days[0], first_end)
    old = datetime.fromisoformat("2026-11-29T12:00:00+00:00")
    later = datetime.fromisoformat("2026-11-30T12:00:00+00:00")
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            for table in (MarketDailyBar, MarketActionWindow):
                await conn.run_sync(table.__table__.create)
        sessions = async_sessionmaker(engine)
        async with sessions.begin() as db:
            await archive.store_bars(db, "india", exact, history)
            for day, observed in zip(days, (old, later)):
                partition_end = first_end if day == days[0] else day
                await archive.store_action_windows(db, exact, day, partition_end,
                    {identity: [] for identity in exact.values()},
                    archive.nse_action_url(date.fromisoformat(day), date.fromisoformat(partition_end)), observed.isoformat())
        async with sessions() as db:
            receipts = await outcomes.action_receipts(db, exact, *map(date.fromisoformat, days), KNOWN)
            assert outcomes.comparable_window("india", INDIA_STOCK, INDIA_ISIN, days,
                history[INDIA_STOCK], schedule, receipts[INDIA_ISIN], KNOWN) is None
        async def actions(client, start, end, identities):
            assert (start, end) == (days[0], first_end)
            return {id_: {"actions": [], "url": archive.nse_action_url(date.fromisoformat(start), date.fromisoformat(end)),
                          "observed_at": KNOWN.isoformat()} for id_ in identities}
        monkeypatch.setattr(backfill.evidence, "india_prices", AsyncMock(return_value={}))
        monkeypatch.setattr(backfill.evidence, "india_actions", actions)
        result = await backfill.india_batch(sessions, None, exact, set(exact.values()), "NSE", schedule, 0, KNOWN)
        assert result["requested_bars"] == 0
        assert result["requested_action_receipts"] == result["action_receipts"] == 2
        async with sessions() as db:
            receipts = await outcomes.action_receipts(db, exact, *map(date.fromisoformat, days), KNOWN)
            assert len(receipts[INDIA_ISIN]) == 2
            assert outcomes.comparable_window("india", INDIA_STOCK, INDIA_ISIN, days,
                history[INDIA_STOCK], schedule, receipts[INDIA_ISIN], KNOWN)
            previous = await outcomes.action_receipts(db, exact, *map(date.fromisoformat, days), later)
            assert len(previous[INDIA_ISIN]) == 2
            assert max(archive.utc_stamp(r.observed_at) for r in previous[INDIA_ISIN]) == later
        again = await backfill.india_batch(sessions, None, exact, set(exact.values()), "NSE", schedule, 0, KNOWN)
        assert again["requested_action_receipts"] == again["action_receipts"] == 0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_outcome_repair_uses_verified_bse_csv_when_zip_unavailable(monkeypatch):
    from app.domains.scorecards import technical_outcome_evidence as evidence
    import httpx
    day = "2026-12-17"
    wanted = {"BSE:500470": "INE081A01020"}
    close = day + "T15:30:00+05:30"
    zip_url, csv_url = archive.india_bar_sources("BSE", day)
    seen = []
    async def download(client, url, **kwargs):
        seen.append(url)
        if url == zip_url:
            raise httpx.ConnectError("unavailable")
        return ("TradDt,TckrSymb,FinInstrmId,ISIN,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol\n"
                f"{day},TATASTEEL,500470,INE081A01020,100,105,98,103,1200\n").encode()
    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return datetime.fromisoformat("2026-12-18T12:00:00+00:00").astimezone(tz)
    monkeypatch.setattr(evidence, "datetime", Clock)
    monkeypatch.setattr(evidence, "download", download)
    result = await evidence.india_prices(None, "BSE", {day: close}, wanted)
    assert seen == [zip_url, csv_url]
    bar = result["BSE:500470"][day]
    assert bar["url"] == csv_url and bar["isin"] == wanted["BSE:500470"]
    assert archive.normalized_bar("india", "BSE:500470", wanted["BSE:500470"], day, bar)


@pytest.mark.asyncio
@pytest.mark.parametrize("mirror_available", [True, False])
async def test_india_outcome_backfill_preserves_the_verified_nse_bhavcopy_source(mirror_available):
    from io import BytesIO
    from zipfile import ZipFile

    import httpx
    from app.domains.scorecards import technical_outcome_evidence as evidence

    day = "2026-12-21"
    close = f"{day}T15:30:00+05:30"
    original = archive.india_bar_url("NSE", day)
    official = original.replace("nsearchives.", "archives.")
    buffer = BytesIO()
    with ZipFile(buffer, "w") as zipped:
        zipped.writestr("prices.csv", (
            "TradDt,SctySrs,TckrSymb,ISIN,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol\n"
            f"{day},EQ,FIXTURE,{INDIA_ISIN},100,105,98,103,1200\n"
            f"{day},EQ,FIXTURE,{BENCH_ISIN},10,15,8,13,1200\n"
        ))
    seen = []

    def respond(request):
        assert request.headers["User-Agent"] == "Cred-X/1.0"
        url = str(request.url)
        seen.append(url)
        if url == official and not mirror_available:
            raise httpx.ReadTimeout("fixture unavailable", request=request)
        return httpx.Response(200, content=buffer.getvalue())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        bars = await evidence.india_prices(client, "NSE", {day: close}, {INDIA_STOCK: INDIA_ISIN})
    assert seen == ([official] if mirror_available else [official, original])
    bar = bars[INDIA_STOCK][day]
    assert bar["url"] == seen[-1] and bar["close"] == 103
    assert archive.normalized_bar("india", INDIA_STOCK, INDIA_ISIN, day, bar)
    assert not archive.normalized_bar("india", INDIA_STOCK, INDIA_ISIN, day, {**bar, "url": bar["url"] + "?other=1"})


@pytest.mark.asyncio
async def test_india_outcome_backfill_uses_the_verified_nse_ledger():
    import httpx
    from app.domains.scorecards import technical_outcome_evidence as evidence

    start, end = date(2026, 12, 11), date(2026, 12, 15)
    mirror = archive.nse_action_url(start, end)
    primary = mirror.replace("www.nseindia.in", "www.nseindia.com")
    attempts = []

    def respond(request):
        attempts.append(str(request.url))
        assert request.headers["User-Agent"] == "Mozilla/5.0"
        if str(request.url) == primary:
            return httpx.Response(301, headers={"Location": mirror})
        if str(request.url) == mirror:
            return httpx.Response(200, json=[{
                "isin": INDIA_ISIN, "exDate": "14-Dec-2026", "subject": "Bonus 1:1",
            }])
        pytest.fail("An unexpected NSE endpoint was requested")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        receipts = await evidence.india_actions(client, start.isoformat(), end.isoformat(), {INDIA_ISIN, BENCH_ISIN})
    assert attempts == [primary, mirror]
    assert receipts[INDIA_ISIN]["actions"] == [{"date": "2026-12-14", "kind": "Bonus 1:1", "multiplier": 2}]
    assert receipts[BENCH_ISIN]["actions"] == []
    assert receipts[BENCH_ISIN]["url"] == mirror
    assert (receipts[BENCH_ISIN]["from"], receipts[BENCH_ISIN]["to"]) == (start.isoformat(), end.isoformat())


@pytest.mark.asyncio
async def test_india_archive_does_not_read_stock_evidence_when_benchmark_is_unusable(monkeypatch):
    from unittest.mock import AsyncMock
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            for table in (MarketDailyBar, MarketActionWindow):
                await conn.run_sync(table.__table__.create)
        sessions = async_sessionmaker(engine)
        exact = {INDIA_BENCH: BENCH_ISIN}
        async with sessions.begin() as db:
            await archive.store_bars(db, "india", exact, {
                INDIA_BENCH: {d: make_bar("india", INDIA_BENCH, BENCH_ISIN, d, 100) for d in DAYS}})
        actual_read = archive.read_bars
        read = AsyncMock(wraps=actual_read)
        receipts = AsyncMock(wraps=outcomes.action_receipts)
        monkeypatch.setattr(archive, "read_bars", read)
        monkeypatch.setattr(outcomes, "action_receipts", receipts)
        cohort = {"manifest": {"stocks": [{"listing": INDIA_STOCK, "isin": INDIA_ISIN}]},
                  "screen_day": FRIDAY}
        async with sessions() as db:
            diagnostics = {}
            loaded, latest, _ = await outcomes.load_outcomes(db, "india", [cohort], INDIA_BENCH,
                datetime.fromisoformat("2026-12-16T00:00:00+00:00"), KNOWN, 2, diagnostics=diagnostics)
            assert loaded == {} and latest == DAYS[-1]
            assert diagnostics["window_status_counts"] == {"benchmark_action_receipt_missing": 1}
            assert diagnostics["stock_archive_identities_read"] == 0
            assert read.await_count == 1 and read.await_args.args[2] == exact
            assert receipts.await_count == 1 and receipts.await_args.args[1] == exact
            # An immature signal also needs only the benchmark bars, no actions.
            read.reset_mock()
            receipts.reset_mock()
            diagnostics = {}
            loaded, _, _ = await outcomes.load_outcomes(db, "india",
                [{**cohort, "screen_day": DAYS[0]}], INDIA_BENCH,
                datetime.fromisoformat("2026-12-16T00:00:00+00:00"), KNOWN, 2, diagnostics=diagnostics)
            assert loaded == {}
            assert diagnostics["window_status_counts"] == {"immature_or_calendar": 1}
            assert read.await_count == 1
            receipts.assert_not_awaited()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_india_durable_calendar_rollover_uses_observation_cutoff_after_cache_eviction(monkeypatch):
    from unittest.mock import AsyncMock

    from app.domains.bottom_fishing.evidence_models import BottomFishingSessionInput
    from app.domains.scorecards import strategy_outcome_backfill as backfill
    from app.domains.scorecards import technical_sources as source

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            for table in (BottomFishingSessionInput, MarketDailyBar, MarketActionWindow):
                await conn.run_sync(table.__table__.create)
        sessions = async_sessionmaker(engine)
        # Synthetic calendar receipts; no claim about the real 2027 calendar.
        old = {"date": "2027-01-04", "closed_exchanges": ["NSE"], "open_exchanges": []}
        revised = {"date": "2027-01-04", "closed_exchanges": ["NSE", "BSE"], "open_exchanges": []}
        known = datetime.fromisoformat("2027-01-04T12:00:00+00:00")
        async with sessions.begin() as db:
            db.add_all([
                BottomFishingSessionInput(session=date(2026,12,31), kind="calendar", revision="old",
                    observed_at=datetime.fromisoformat("2026-12-31T12:00:00+00:00"), payload={"events":[old]}),
                BottomFishingSessionInput(session=date(2026,12,31), kind="calendar", revision="future",
                    observed_at=datetime.fromisoformat("2027-01-05T12:00:00+00:00"), payload={"events":[revised]}),
            ])
        monkeypatch.setattr(source, "redis_client", lambda: None)
        async with sessions() as db:
            events = await source.read_verified_calendar_events(known, db=db, future_days=0)
            assert source.verified_calendar_events(events)["2027-01-04"] == old
            assert max(source.session_calendar(known,"NSE",events)) == "2027-01-01"
            assert max(source.session_calendar(known,"BSE",events)) == "2027-01-04"
            later = await source.read_verified_calendar_events(known, db=db,
                known_at=datetime.fromisoformat("2027-01-06T12:00:00+00:00"), future_days=0, use_cache=False)
            assert source.verified_calendar_events(later)["2027-01-04"] == revised
            # The retrospective read has calendar coverage, but must still
            # report missing benchmark identity rather than a fabricated return.
            cohort = {"manifest":{"stocks":[{"listing": INDIA_STOCK, "isin": INDIA_ISIN}]},
                      "screen_day":"2026-12-31"}
            result, latest, status = await outcomes.load_outcomes(db, "india", [cohort], INDIA_BENCH, known, known, 1)
            assert (result, latest, status) == ({}, None, "benchmark_identity_unavailable")

        class Clock(datetime):
            @classmethod
            def now(cls, tz):
                return known.astimezone(tz)

        collect = AsyncMock(return_value={"stored_bars": 0})
        monkeypatch.setattr(backfill, "datetime", Clock)
        monkeypatch.setattr(backfill, "wanted", AsyncMock(return_value=(
            {INDIA_BENCH: BENCH_ISIN}, {BENCH_ISIN}, "fixture", set()
        )))
        monkeypatch.setattr(backfill, "india_batch", collect)
        for tick, name, last_session in [(0, "NSE", "2027-01-01"), (1, "BSE", "2027-01-04")]:
            result = await backfill.run_batch(sessions, tick)
            assert result["venue"] == name
            assert max(collect.await_args.args[5], default=None) == last_session
    finally:
        await engine.dispose()
