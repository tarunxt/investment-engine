from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.domains.auth.models import User
from app.domains.portfolio_events.risk_evidence import event_from_notice
from app.domains.portfolio_events.risk_models import PortfolioRiskSnapshot
from app.domains.portfolio_events.risk_policy import LOOKBACK, check_due, held_review
from app.domains.portfolio_events.risk_service import latest_risk
from app.infrastructure.database.base import Base


def stamp(value):
    return datetime.fromisoformat(value)


def test_preopen_window_tracks_us_daylight_saving_and_venue_holidays():
    winter = check_due("us", stamp("2026-01-13T14:25:00Z"))
    summer = check_due("us", stamp("2026-07-07T13:25:00Z"))
    assert winter.open_at.astimezone(UTC) == stamp("2026-01-13T14:30:00Z")
    assert summer.open_at.astimezone(UTC) == stamp("2026-07-07T13:30:00Z")
    assert check_due("us", stamp("2026-07-07T13:30:00Z")) is None
    assert check_due("us", stamp("2026-07-03T13:25:00Z")) is None
    assert check_due("india", stamp("2026-12-10T03:25:00Z")).open_at == stamp("2026-12-10T09:00:00+05:30")
    assert check_due("india", stamp("2026-12-25T03:25:00Z")) is None


def test_event_requires_primary_source_and_receipt_before_cutoff():
    cutoff = stamp("2026-12-11T14:25:00Z")
    after = cutoff - timedelta(days=1)
    source = {"as_of": "2026-12-10T22:00:00Z", "form": "8-K",
              "url": "https://www.sec.gov/Archives/edgar/data/1/2/report.htm"}
    args = ("NASDAQ:TEST", source, after)
    reply = event_from_notice(*args, cutoff - timedelta(minutes=2), cutoff, hosts={"www.sec.gov"})
    assert reply["status"] == "Event risk"
    assert reply["gap_percent"] is None
    assert event_from_notice(*args, cutoff + timedelta(seconds=1), cutoff, hosts={"www.sec.gov"}) is None
    assert event_from_notice(*args, cutoff, cutoff, hosts={"www.sec.gov.invalid"}) is None
    assert event_from_notice("NASDAQ:TEST", {**source, "as_of": "2026-12-12T00:00:00Z"},
                             after, cutoff, cutoff, hosts={"www.sec.gov"}) is None


def test_held_rule_confirms_with_volume_or_common_floor():
    cutoff = stamp("2026-12-11T14:25:00Z")
    bar = {"high": 101., "low": 99., "close": 100., "volume": 100,
           "received_at": "2026-12-10T22:00:00Z", "as_of": "2026-12-10T21:00:00Z",
           "url": "https://query1.finance.yahoo.com/test"}
    bars = [bar.copy() for _ in range(LOOKBACK)]
    kwargs = {"identity": "id", "adjusted": True, "cutoff": cutoff}
    assert held_review("NASDAQ:TEST", bars, **kwargs)["status"] == "No alert"
    bars[-1].update(low=96., close=97., volume=None)
    assert held_review("NASDAQ:TEST", bars, **kwargs)["status"] == "Watch"
    bars[-1]["volume"] = 130
    assert held_review("NASDAQ:TEST", bars, **kwargs)["status"] == "Confirmed support break"
    bars[-1]["volume"] = None
    bars[-2].update(low=96., close=97.)
    assert held_review("NASDAQ:TEST", bars, **kwargs)["status"] == "Confirmed support break"
    assert held_review("NASDAQ:TEST", bars[:-1], **kwargs)["status"] == "Unverified"


@pytest.mark.asyncio
async def test_risk_reads_do_not_replace_capture_or_cross_owner():
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all, tables=[User.__table__, PortfolioRiskSnapshot.__table__])
        factory = async_sessionmaker(engine, expire_on_commit=False)
        at = stamp("2026-12-10T22:00:00Z")
        common = {"market": "us", "capture_key": "42", "captured_at": at,
                  "cutoff": at + timedelta(hours=16), "session_date": date(2026, 12, 11),
                  "payload": {"overnight": [], "held": [], "coverage": {"overnight": {"checked": 5, "holdings": 5},
                                                                      "held": {"checked": 3, "holdings": 5}}}}
        async with factory() as db:
            db.add(PortfolioRiskSnapshot(version="first", user_id=1, kind="preopen", slot="09:15", **common))
            db.add(PortfolioRiskSnapshot(version="other", user_id=2, kind="close", slot="16:30", **common))
            await db.commit()
            owner = await latest_risk(db, 1, "us", "42", at)
            assert owner["overnight"]["version"] == "first"
            assert owner["held"]["version"] == "first"
            other = await latest_risk(db, 2, "us", "42", at)
            assert other["overnight"] is None
            assert other["held"]["version"] == "other"
            empty = {"overnight": None, "held": None}
            assert await latest_risk(db, 1, "india", "42", at) == empty
            assert await latest_risk(db, 1, "us", "42", at + timedelta(seconds=1)) == empty
            assert await latest_risk(db, 1, "us", "43", at) == empty
    finally:
        await engine.dispose()
