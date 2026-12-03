from datetime import date, datetime, time, timedelta
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

from fakeredis.aioredis import FakeRedis
import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - register mapped relationship targets
from app.domains.bottom_fishing import archive_calendar, market
from app.domains.bottom_fishing.archive_readiness import catch_up, readiness
from app.domains.bottom_fishing.closing_inputs import save_session
from app.domains.bottom_fishing.evidence_models import BottomFishingSessionInput
from app.domains.scorecards.market_archive import normalized_bar
from app.domains.scorecards.market_archive_models import MarketDailyBar
from app.domains.scorecards.technical_sources import session_calendar

THROUGH = date(2026, 12, 2)
AT = datetime.combine(THROUGH, time(18), market.INDIA)
ABC, XYZ = "INE179A01014", "INE018A01030"
MASTER = {"NSE:ABC": {"isin": ABC, "series": "EQ"}, "NSE:XYZ": {"isin": XYZ, "series": "EQ"},
          "BSE:123": {"isin": ABC, "series": "A"}}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        for table in (BottomFishingSessionInput.__table__, MarketDailyBar.__table__):
            await connection.run_sync(table.create)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def raw_bar(day, stamp, listing, isin, observed=AT):
    url = market.archive_url(listing.split(":")[0], day)
    values = dict(kind="daily_bar", url=url, basis="venue-raw", isin=isin, as_of=stamp,
                  received_at=observed.isoformat(), open=10, high=11, low=9, close=10, volume=100)
    return MarketDailyBar(**normalized_bar("india", listing, isin, day, values))


def exchange_file(day, ticker):
    payload = BytesIO()
    with ZipFile(payload, "w") as zipped:
        zipped.writestr("bars.csv", "TradDt,SctySrs,TckrSymb,ISIN,OpnPric,HghPric,LwPric,ClsPric,PrvsClsgPric,TtlTradgVol\n"
                         f"{day},EQ,{ticker},{ABC},10,11,9,10,9,100\n")
    return payload.getvalue()


@pytest.mark.anyio
async def test_short_calendar_and_exact_venue_receipt_validation(sessions, monkeypatch):
    monkeypatch.setattr(archive_calendar, "reviewed_events", lambda: {})
    async with sessions.begin() as db:
        await save_session(db, THROUGH, "calendar", {"events": [{
            "date": THROUGH.isoformat(), "closed_exchanges": ["BSE"], "open_exchanges": [],
        }]}, AT)
        await save_session(db, THROUGH, "close:NSE", {"rows": 3, "source": "https://example.invalid/"}, AT, "a" * 64)
    result, _ = await readiness(sessions, THROUGH, AT)
    assert result["calendar_event_years"] == ["2026"]
    assert not result["archive_ready"]
    assert 100 < result["venues"]["NSE"]["calendar_sessions"] < 400
    assert result["venues"]["NSE"]["sessions"][-1]["status"] == "invalid_receipt"
    assert result["venues"]["BSE"]["sessions"][-1]["session"] == "2026-12-01"
    assert result["venues"]["NSE"]["raw_indicator_history"]["eligible"] is None


@pytest.mark.anyio
async def test_four_hundred_complete_sessions_per_venue(sessions):
    events = list(archive_calendar.reviewed_events().values())
    async with sessions.begin() as db:
        for venue, listing in (("NSE", "NSE:ABC"), ("BSE", "BSE:123")):
            for day, close in session_calendar(AT, venue, events, 400).items():
                await save_session(db, date.fromisoformat(day), f"close:{venue}", {
                    "source": market.archive_url(venue, day), "rows": 1, "bar_rows": 1,
                }, AT, "a" * 64)
                db.add(raw_bar(day, close, listing, ABC))
    report, _ = await readiness(sessions, THROUGH, AT)
    assert report["archive_ready"]
    assert report["venues"]["NSE"]["status_counts"] == {"verified": 400}
    assert report["venues"]["BSE"]["status_counts"] == {"verified": 400}


@pytest.mark.anyio
async def test_raw_indicators_need_every_prior_session_for_the_frozen_listing_and_isin(sessions):
    schedule = session_calendar(AT, "NSE", [], 101)
    days = list(schedule)
    async with sessions.begin() as db:
        await save_session(db, THROUGH, "universe", {"instruments": MASTER}, AT)
        for day, stamp in schedule.items():
            db.add(raw_bar(day, stamp, "NSE:ABC", ABC))
            # Retaining today cannot make up for yesterday's wrong ISIN.
            db.add(raw_bar(day, stamp, "NSE:XYZ", ABC if day == days[-2] else XYZ))
        db.add(raw_bar(days[-3], schedule[days[-3]], "NSE:XYZ", XYZ, observed=AT - timedelta(minutes=5)))
    report, _ = await readiness(sessions, THROUGH, AT, target_sessions=101)
    assert report["venues"]["BSE"]["raw_indicator_history"]["listings"] == 0  # NSE is preferred by the screener.
    assert report["venues"]["NSE"]["raw_indicator_history"] == {
        "expected_sessions": 100, "calendar_sessions": 100, "listings": 2, "eligible": 1,
        "gaps": [{"listing": "NSE:XYZ", "verified_prior_sessions": 99}],
    }
    assert report["venues"]["NSE"]["verified_sessions"] == 0  # Candles do not replace the closing receipt.


@pytest.mark.anyio
async def test_catch_up_resumes_after_provider_failure_and_repairs_receipt_without_bars(sessions):
    day = THROUGH.isoformat()
    nse = exchange_file(day, "ABC")
    bse = exchange_file(day, "123")
    checksum = sha256(nse).hexdigest()
    async with sessions.begin() as db:
        await save_session(db, THROUGH, "universe", {"instruments": MASTER}, AT)
        await save_session(db, THROUGH, "close:NSE", {
            "source": market.archive_url("NSE", day), "rows": 1, "bar_rows": 1,
            "quotes": {f"NSE_EQ|{ABC}": {"price": 10}}, "archive_sha256": checksum,
        }, AT, checksum)
    before, identities = await readiness(sessions, THROUGH, AT, target_sessions=1)
    assert before["venues"]["NSE"]["sessions"][0]["status"] == "bars_missing"
    bse_responses = iter((503, 200))

    def vendor(request):
        if request.url.host == "www.bseindia.com":
            return httpx.Response(next(bse_responses), content=bse)
        return httpx.Response(200, content=nse)

    async with FakeRedis() as cache, httpx.AsyncClient(transport=httpx.MockTransport(vendor)) as client:
        first = await catch_up(sessions, client, cache, before, identities, 1)
        assert [(item["venue"], item["status"]) for item in first["attempts"]] == [("BSE", "archive_unavailable")]
        observed = datetime.now(market.INDIA)
        progress, _ = await readiness(sessions, THROUGH, observed, target_sessions=1)
        assert progress["venues"]["BSE"]["sessions"][0]["last_attempt_outcome"] == "archive_unavailable"
        second = await catch_up(sessions, client, cache, progress, identities, 1)
        assert [(item["venue"], item["status"]) for item in second["attempts"]] == [("NSE", "archive_received")]
        await cache.delete(f"bottom:archive-prep:v1:BSE:{day}")
        progress, _ = await readiness(sessions, THROUGH, datetime.now(market.INDIA), target_sessions=1)
        assert progress["venues"]["NSE"]["sessions"][0]["revision"] == checksum
        final = await catch_up(sessions, client, cache, progress, identities, 1)
        assert [(item["venue"], item["status"]) for item in final["attempts"]] == [("BSE", "archive_received")]
        report, _ = await readiness(sessions, THROUGH, datetime.now(market.INDIA), target_sessions=1)
        assert report["archive_ready"]
        assert (await catch_up(sessions, client, cache, report, identities, 1))["attempts"] == []
