from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - register mapped relationship targets
from app.domains.bottom_fishing.closing_inputs import save_session
from app.domains.bottom_fishing.evidence_models import BottomFishingSessionInput
from app.domains.scorecards import market_archive, us_archive_readiness as archive, us_market
from app.domains.scorecards.market_archive_models import MarketDailyBar
from app.domains.scorecards.us_bottom_edition import UNIVERSE_KIND


DAY = date(2026, 12, 2)
OBSERVED = datetime.fromisoformat("2026-12-02T20:00:00-05:00")
KNOWN = OBSERVED - timedelta(minutes=30)


@pytest_asyncio.fixture
async def database():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(BottomFishingSessionInput.__table__.create)
        await connection.run_sync(MarketDailyBar.__table__.create)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def listing(symbol, *, venue="NASDAQ", cik=123):
    return {"symbol": symbol, "venue": venue, "identity": {
        "symbol": symbol, "instrument": f"{venue}:{symbol}", "listing_mic": market_archive.US_MIC[venue],
        "security_id": f"SEC:{cik}:{symbol}", "share_class": symbol,
    }}


def window(key, identity, schedule, *, observed=KNOWN, price=10, feed="yahoo-venue-chart"):
    ticker = key.split(":")[1]
    source, basis = (f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}", "provider-split-adjusted")
    if feed == "nasdaq-history":
        source, basis = (f"https://api.nasdaq.com/api/quote/{ticker}/historical", "nasdaq-continuous")
    return {day: {"kind": "daily_bar", "listing": key, "security_identity": identity, "as_of": close,
                  "received_at": observed.isoformat(), "url": source, "feed": feed, "basis": basis,
                  "open": price, "high": price+1, "low": price-1, "close": price, "volume": 30}
            for day, close in schedule.items()}


async def manifest(db, candidates, *, day=DAY, observed=KNOWN, missing_venues=None):
    return await save_session(db, day, UNIVERSE_KIND,
                              {"candidates": candidates, "missing_venues": missing_venues or []}, observed)


@pytest.mark.asyncio
async def test_archive_counts_400_actual_eastern_sessions_and_never_certifies_a_partial_universe(database):
    async with database.begin() as db:
        await manifest(db, [listing("GOOD"), listing("DUP"), listing("DUP", cik=456)], missing_venues=["NYSE"])
    report, plan = await archive.readiness(database, DAY, OBSERVED)
    assert len(plan.schedule) == 400
    assert plan.schedule["2026-11-27"] == "2026-11-27T13:00:00-05:00"
    assert "2026-11-26" not in plan.schedule
    assert plan.schedule["2026-10-30"].endswith("-04:00")
    assert report["manifest_session"] == DAY.isoformat()
    assert report["verified_listings"] == 1
    assert report["missing_venues"] == ["NYSE"]
    assert report["invalid_listings"] == ["NASDAQ:DUP"]
    assert report["universe_ready"] is False and report["archive_ready"] is False
    assert report["venues"]["NYSE"]["coverage"] == "no_frozen_listings"
    assert report["venues"]["NYSE"]["verified_sessions"] == 0


@pytest.mark.asyncio
async def test_readiness_uses_the_first_frozen_manifest_and_exact_known_bar_vintages(database, monkeypatch):
    monkeypatch.setattr(archive, "UNIVERSE_LIMIT", 2)
    monkeypatch.setattr(archive, "BAR_HISTORY_SESSIONS", 4)
    monkeypatch.setattr(archive, "INDICATOR_SESSIONS", 2)
    candidates = [listing("GOOD"), listing("OTHER", venue="NYSE")]
    schedule = us_market.sessions(OBSERVED, 4)
    identities, _ = archive.frozen_identities(candidates)
    good, other = identities
    as_future = OBSERVED + timedelta(minutes=1)
    wrong = archive.frozen_identities([listing("OTHER", venue="NYSE", cik=987)])[0][other]
    async with database.begin() as db:
        revision = await manifest(db, candidates)
        await manifest(db, [listing("SWITCHED"), candidates[1]], observed=KNOWN + timedelta(minutes=1))
        await market_archive.store_bars(db, "us", identities | {other: wrong}, {
            good: window(good, identities[good], schedule), other: window(other, wrong, schedule),
        })
        await market_archive.store_bars(db, "us", identities, {
            other: window(other, identities[other], schedule, observed=as_future),
        })

    report, _ = await archive.readiness(database, DAY, OBSERVED)
    assert report["manifest_revision"] == revision and report["universe_ready"]
    assert report["venues"]["NASDAQ"]["verified_sessions"] == 4
    assert report["venues"]["NYSE"]["verified_sessions"] == 0
    assert report["archive_ready"] is False
    updated, _ = await archive.readiness(database, DAY, as_future)
    assert updated["venues"]["NYSE"]["verified_sessions"] == 4
    assert updated["venues"]["NYSE"]["raw_indicator_history"]["eligible"] == 1
    assert updated["archive_ready"] is True

    # An earlier full manifest may explain lag, but cannot certify a different session.
    next_day = DAY + timedelta(days=1)
    later, plan = await archive.readiness(database, next_day, as_future + timedelta(days=1))
    assert later["manifest_session"] == DAY.isoformat()
    assert not later["universe_ready"] and not later["archive_ready"] and plan.session is None


@pytest.mark.asyncio
async def test_archive_repair_appends_only_new_bars_and_defers_incompatible_windows(database, monkeypatch):
    monkeypatch.setattr(archive, "UNIVERSE_LIMIT", 2)
    monkeypatch.setattr(archive, "BAR_HISTORY_SESSIONS", 4)
    monkeypatch.setattr(archive, "INDICATOR_SESSIONS", 2)

    class RepairClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return OBSERVED.astimezone(tz or timezone.utc)

    monkeypatch.setattr(archive, "datetime", RepairClock)
    candidates = [listing("GOOD"), listing("OTHER", venue="NYSE")]
    schedule = us_market.sessions(OBSERVED, 4)
    identities, _ = archive.frozen_identities(candidates)
    good, other = identities
    older = dict(list(schedule.items())[:2])
    newer = dict(list(schedule.items())[1:])
    async with database.begin() as db:
        await manifest(db, candidates)
        await market_archive.store_bars(db, "us", identities, {
            good: window(good, identities[good], older), other: window(other, identities[other], older),
        })
    _, plan = await archive.readiness(database, DAY, OBSERVED)

    async def retrieve(_client, name, observed, target):
        assert target == schedule and observed == OBSERVED
        feed = "yahoo-venue-chart" if name == good else "nasdaq-history"
        return window(name, identities[name], newer, feed=feed)

    monkeypatch.setattr(us_market, "history", retrieve)
    cache = type("Cache", (), {})()
    cache.set = AsyncMock(return_value=True)
    repair = await archive.catch_up(database, None, cache, plan, 2)
    assert [(attempt["listing"], attempt["status"], attempt["bars_written"]) for attempt in repair["attempts"]] == [
        (good, "archive_received", 2), (other, "incompatible_source_window", 0),
    ]
    report, plan = await archive.readiness(database, DAY, OBSERVED)
    assert report["venues"]["NASDAQ"]["verified_sessions"] == 4
    assert report["venues"]["NYSE"]["verified_sessions"] == 2
    assert not report["archive_ready"] and len(plan.previous_attempts) == 2
    assert plan.histories[good][next(iter(older))]["received_at"] == KNOWN.astimezone(timezone.utc).isoformat()
