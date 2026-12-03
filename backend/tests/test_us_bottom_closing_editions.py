import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from app.domains.bottom_fishing.closing_inputs import get_session
from app.domains.scorecards import us_bottom_edition as edition, us_bottom_screener as screener
from test_auto_rebalance_audit_durability import audit_db, anyio_backend

CLOSE = datetime(2026, 11, 27, 18, tzinfo=timezone.utc)  # Early US close.
AFTER_CLOSE = CLOSE + timedelta(minutes=16)
MONDAY_CLOSE = datetime(2026, 11, 30, 21, tzinfo=timezone.utc)


def sources(monkeypatch):
    def directory(_, cache, today):
        venues = sorted(screener.VENUE_SET)
        return {f"E{i:03d}": [dict(symbol=f"E{i:03d}", venue=venues[i % 3], name=f"Issuer {i}",
                                     cap=10**12 - i, as_of=today.isoformat())]
                for i in range(101)}

    def issuers(_, cache, today):
        return {f"{row['venue']}:{symbol}": i + 1
                for i, (symbol, (row,)) in enumerate(directory(None, None, today).items())}

    load_directory = AsyncMock(side_effect=directory)
    monkeypatch.setattr(screener, "us_directory", load_directory)
    monkeypatch.setattr(screener, "sec_directory", AsyncMock(side_effect=issuers))
    return load_directory


def prices(symbol, days):
    values = [100] * 15 + [78, 77, 76, 75, 74, 80] if symbol == "E000" else list(range(95, 116))
    return dict(zip(days, [(value, value) for value in values], strict=True))


@pytest.mark.anyio
async def test_durable_retries_pin_top_100_and_use_database_only_for_completed_reads(audit_db, monkeypatch):
    load_directory = sources(monkeypatch)
    failing = {"E099"}

    def load_prices(_, venue, symbol, days, **options):
        if symbol in failing:
            return {}, None, {"Yahoo": "Latest completed candle unavailable"}
        return prices(symbol, days), "Fixture", {}

    fetched = AsyncMock(side_effect=load_prices)
    monkeypatch.setattr(screener, "fetch_closes", fetched)
    sessionmaker = audit_db.sessions

    waiting = await screener.discover(None, None, CLOSE + timedelta(minutes=14), sessions=sessionmaker)
    assert waiting["status"] == "partial" and not waiting["report"]["edition"]["ready"]
    assert datetime.fromisoformat(waiting["report"]["edition"]["next_retry_at"]) == CLOSE + timedelta(minutes=15)
    load_directory.assert_not_called()

    first = await screener.discover(None, None, AFTER_CLOSE, sessions=sessionmaker)
    assert first["status"] == "partial" and first["report"]["closing_edition"]
    assert first["report"]["query_coverage"] == {
        "universe": 100, "matched": 1, "rejected": 98, "unresolved": 1, "accounted": 100,
    }
    assert fetched.await_count == 101
    async with sessionmaker() as db:
        frozen = (await get_session(db, CLOSE.date(), edition.UNIVERSE_KIND)).payload
    assert frozen["missing_venues"] == [] and len(frozen["candidates"]) == 100
    assert frozen["candidates"][-1]["symbol"] == "E099"

    failing.clear()
    load_directory.side_effect = AssertionError("A closing manifest must not be refreshed.")
    fetched.reset_mock()
    async with sessionmaker() as db:
        projected = await screener.read_current(db, AFTER_CLOSE + timedelta(minutes=3))
    assert projected["report"]["edition"]["revision"] == 1
    fetched.assert_not_awaited()

    recovered = await screener.discover(None, None, AFTER_CLOSE + timedelta(minutes=6), sessions=sessionmaker)
    assert recovered["status"] == "completed" and recovered["report"]["complete"]
    assert recovered["report"]["edition"]["revision"] == 2
    assert recovered["report"]["publication_service_level"]["phase"] == "on_time"
    assert [call.args[2] for call in fetched.await_args_list] == ["E099"]

    warm = await screener.discover(None, None, AFTER_CLOSE + timedelta(minutes=30), sessions=sessionmaker)
    assert warm["report"]["edition"] == recovered["report"]["edition"]
    assert fetched.await_count == 1
    async with sessionmaker() as db:
        next_close = await screener.read_current(db, MONDAY_CLOSE + timedelta(minutes=91))
    assert next_close["status"] == "partial" and next_close["report"]["rows"] == []
    assert next_close["report"]["publication_service_level"]["phase"] == "deadline_missed"
    verified = next_close["report"]["last_verified"]
    assert datetime.fromisoformat(verified["market_as_of"]) == CLOSE
    assert verified["total"] == 1 and verified["rows"][0]["symbol"] == "E000"


@pytest.mark.anyio
async def test_partial_listing_sources_do_not_become_a_frozen_top_100(audit_db, monkeypatch):
    load_directory = sources(monkeypatch)
    full = load_directory.side_effect

    def stale_venue(client, cache, today):
        return {key: [{**row, "as_of": (today - timedelta(days=1)).isoformat()} if row["venue"] == "NYSE" else row]
                for key, (row,) in full(client, cache, today).items()}

    load_directory.side_effect = stale_venue
    fetch = AsyncMock(side_effect=lambda _, venue, symbol, days, **options: (prices(symbol, days), "Fixture", {}))
    monkeypatch.setattr(screener, "fetch_closes", fetch)
    pending = await screener.discover(None, None, AFTER_CLOSE, sessions=audit_db.sessions)
    assert pending["status"] == "partial" and "NYSE" in pending["error"]
    fetch.assert_not_awaited()
    async with audit_db.sessions() as db:
        assert await get_session(db, CLOSE.date(), edition.UNIVERSE_KIND) is None

    load_directory.side_effect = full
    opened = await screener.discover(None, None, MONDAY_CLOSE - timedelta(hours=5), sessions=audit_db.sessions)
    assert opened["status"] == "partial" and "before the next market open" in opened["error"]
    assert load_directory.await_count == 1
    fetch.assert_not_awaited()


@pytest.mark.anyio
async def test_concurrent_workflow_reads_do_not_duplicate_a_shared_attempt(audit_db, monkeypatch):
    sources(monkeypatch)
    started, can_finish = asyncio.Event(), asyncio.Event()

    async def load(_, venue, symbol, days, **options):
        started.set()
        await can_finish.wait()
        return prices(symbol, days), "Fixture", {}

    fetch = AsyncMock(side_effect=load)
    monkeypatch.setattr(screener, "fetch_closes", fetch)
    sessionmaker = audit_db.sessions
    running = asyncio.create_task(screener.discover(None, None, AFTER_CLOSE, sessions=sessionmaker))
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        concurrent = await asyncio.wait_for(
            screener.discover(None, None, AFTER_CLOSE, sessions=sessionmaker), timeout=3)
        assert concurrent["status"] == "partial" and not concurrent["report"]["edition"]["ready"]
    finally:
        can_finish.set()
        result = await running
    assert result["status"] == "completed" and fetch.await_count == 100


@pytest.mark.anyio
async def test_expired_claim_release_is_fenced_from_a_replacement(audit_db):
    sessions = audit_db.sessions
    day = CLOSE.date()
    first = await edition.take_claim(sessions, day, AFTER_CLOSE)
    assert first and await edition.take_claim(sessions, day, AFTER_CLOSE) is None
    retry_at = AFTER_CLOSE + edition.LEASE
    second = await edition.take_claim(sessions, day, retry_at)
    assert second and second != first
    await edition.release_claim(sessions, day, retry_at, first)
    assert await edition.take_claim(sessions, day, retry_at) is None
    await edition.release_claim(sessions, day, retry_at, second)
    assert await edition.take_claim(sessions, day, retry_at)


@pytest.mark.anyio
async def test_deadline_miss_backs_off_persistently(audit_db, monkeypatch):
    load_directory = sources(monkeypatch)
    load_directory.return_value = {}
    load_directory.side_effect = None
    now = CLOSE + timedelta(minutes=91)
    saved = await screener.discover(None, None, now, sessions=audit_db.sessions)
    report = saved["report"]
    assert report["publication_service_level"]["phase"] == "deadline_missed"
    retry_at = datetime.fromisoformat(report["edition"]["next_retry_at"])
    assert retry_at >= now + edition.LATE_RETRY
    await screener.discover(None, None, now + timedelta(minutes=10), sessions=audit_db.sessions)
    assert load_directory.await_count == 1


def test_later_splits_cannot_rewrite_a_frozen_us_window():
    close_day = CLOSE.astimezone(screener.NEW_YORK).date()
    chart = {
        "meta": {"symbol": "EXAMPLE", "currency": "USD", "exchangeName": "NYQ", "instrumentType": "EQUITY"},
        "timestamp": [int(CLOSE.timestamp())],
        "indicators": {"quote": [{"close": [10]}], "adjclose": [{"adjclose": [9]}]},
    }
    assert screener.daily_closes(chart, "NYSE", "EXAMPLE", close_day) == {close_day: (10, 9)}
    chart["events"] = {"splits": {"later": {"date": int(MONDAY_CLOSE.timestamp())}}}
    assert screener.daily_closes(chart, "NYSE", "EXAMPLE", close_day) == {}
