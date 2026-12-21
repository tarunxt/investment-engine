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
