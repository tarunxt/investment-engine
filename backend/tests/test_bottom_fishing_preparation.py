import json
from datetime import datetime, timedelta
from hashlib import sha256
from unittest.mock import AsyncMock

import pytest
from fakeredis.aioredis import FakeRedis
from sqlalchemy import select

from app.domains.bottom_fishing import archive_calendar, issuer, market, preparation
from app.domains.bottom_fishing.closing_inputs import ClosingInputs, get_session, merge_issuer_cache, observation, save_session
from app.domains.scorecards.filing_archive import consolidated_filing_signals, save_filing
from app.domains.scorecards.market_archive_models import MarketDailyBar
from test_auto_rebalance_audit_durability import anyio_backend, audit_db
from test_bottom_fishing_archive_readiness import exchange_file


STAMP = datetime.fromisoformat("2026-12-02T15:30:00+05:30")
FIRST = "INE179A01014"
SECOND = "INE018A01030"
THIRD = "INE121A01024"


@pytest.mark.anyio
async def test_durable_fields_keep_same_session_and_latest_reported_quarter(audit_db):
    day = STAMP.date()
    official = archive_calendar.official_close(STAMP)
    inputs = ClosingInputs(audit_db.sessions, STAMP, {})
    await inputs.save_issuers([
        observation(FIRST, {"quarter": "Jun 2026", "sales_3y": 30}, STAMP - timedelta(days=6), None, "old"),
        observation(FIRST, {"profit_3y": 28}, STAMP - timedelta(days=5), None, "early partial"),
        observation(FIRST, {"quarter": "Sep 2026", "roce": 12}, STAMP - timedelta(days=4), None, "latest quarter"),
        observation(FIRST, {"quarter": "Sep 2026", "sales_3y": 14}, STAMP - timedelta(days=3), None, "current"),
        observation(FIRST, {"quarter": "Jun 2026", "leverage": 7}, STAMP - timedelta(days=2), None, "regressed"),
        observation(FIRST, {"operating_cash": 15, "high_52w": 210}, STAMP - timedelta(days=1),
                    day - timedelta(days=1), "previous session"),
        observation(FIRST, {"cap": 110}, STAMP, day, "before auction completes"),
        observation(FIRST, {"cap": 120}, official, day, "close"),
        observation(FIRST, {"low_52w": 39}, official + timedelta(minutes=1), day, "close"),
        observation(FIRST, {"cap": 125, "high_52w": 130}, official + timedelta(minutes=3), day, "later revision"),
        observation(SECOND, {"roce": 99}, STAMP - timedelta(days=8), None, "expired"),
    ])
    before_filing = await inputs.issuers([FIRST], STAMP - timedelta(days=5))
    assert before_filing[FIRST]["values"] == {"quarter": "Jun 2026", "sales_3y": 30, "profit_3y": 28}
    before_close = await inputs.issuers([FIRST], official - timedelta(minutes=1))
    assert "cap" not in before_close[FIRST]["values"]
    current = await inputs.issuers([FIRST, SECOND], official + timedelta(minutes=2))
    assert set(current) == {FIRST}
    assert current[FIRST]["values"] == {
        "quarter": "Sep 2026", "roce": 12, "sales_3y": 14, "operating_cash": 15, "cap": 120, "low_52w": 39,
    }
    assert current[FIRST]["statement_observed_at"] == STAMP - timedelta(days=1)
    assert current[FIRST]["statement_period_seen_at"] == STAMP - timedelta(days=4)
    assert current[FIRST]["field_observed_at"]["cap"] == official


def test_live_cache_merge_preserves_fresh_fields_and_quarter_boundaries():
    saved = {
        "values": {"quarter": "Jun 2026", "sales_3y": 12, "roce": 10, "cap": 120},
        "field_observed_at": {"roce": STAMP - timedelta(days=2), "cap": STAMP},
        "observed_at": STAMP,
        "statement_period_seen_at": STAMP - timedelta(days=3),
    }
    earlier = (STAMP - timedelta(days=1)).isoformat()
    assert merge_issuer_cache(saved, {"quarter": "Jun 2026", "roce": 17, "cap": 110, "_observed_at": earlier}) == {
        "quarter": "Jun 2026", "sales_3y": 12, "roce": 17, "cap": 120,
    }
    assert merge_issuer_cache(saved, {"quarter": "Sep 2026", "profit_3y": 15, "_observed_at": earlier}) == {
        "quarter": "Sep 2026", "profit_3y": 15, "cap": 120,
    }
    assert merge_issuer_cache(saved, {"quarter": "Mar 2026", "leverage": 5, "_observed_at": STAMP.isoformat()}) == saved["values"]
    assert merge_issuer_cache(saved, {"leverage": 5, "_observed_at": (STAMP - timedelta(days=4)).isoformat()}) == saved["values"]
    assert merge_issuer_cache(saved, {"_issuer_error": "timeout"}) == saved["values"]


@pytest.mark.anyio
async def test_preparation_prioritizes_only_new_consolidated_filings_once(audit_db, monkeypatch):
    inputs = ClosingInputs(audit_db.sessions, STAMP, {})
    earlier = STAMP - timedelta(hours=1)
    filed = STAMP - timedelta(minutes=5)
    issuer_docs = {"scope": "consolidated", "facts": [{"period": ["2026-07-01", "2026-09-30"]}]}
    master = {f"NSE:{name}": {"isin": isin}
              for name, isin in zip(("FIRST", "SECOND", "THIRD"), (FIRST, SECOND, THIRD), strict=True)}
    await inputs.save_issuers([observation(item["isin"], {"sales_3y": 12}, earlier, None, "test")
                              for item in master.values()])
    refresh = AsyncMock(return_value=({"sales_3y": 20, "cap": 500}, {"observed": STAMP.isoformat()}))
    monkeypatch.setattr(preparation, "issuer", refresh)
    async with FakeRedis(decode_responses=True) as cache:
        await save_filing(cache, FIRST, issuer_docs, filed, STAMP)
        await save_filing(cache, FIRST, issuer_docs, filed - timedelta(minutes=1), STAMP)
        await save_filing(cache, SECOND, {**issuer_docs, "scope": "standalone"}, filed, STAMP)
        await save_filing(cache, THIRD, issuer_docs, STAMP + timedelta(minutes=1), STAMP)
        assert await consolidated_filing_signals(cache, STAMP) == {FIRST: filed}
        await preparation.warm_issuers(None, cache, inputs, master, list(master), {"sales_3y"}, STAMP)
        await preparation.warm_issuers(None, cache, inputs, master, list(master), {"sales_3y"}, STAMP + timedelta(minutes=31))
    refresh.assert_awaited_once_with(None, cache, "NSE:FIRST", isin=FIRST, observed_since=filed)
    assert (await inputs.issuers([FIRST], STAMP))[FIRST]["values"] == {"sales_3y": 20}
    assert (await inputs.issuers([FIRST], filed))[FIRST]["values"] == {"sales_3y": 12}


@pytest.mark.anyio
async def test_issuer_does_not_return_a_cached_page_from_before_filing(monkeypatch):
    filed = STAMP - timedelta(minutes=2)
    stale = [{"roce": 1}, {"observed": (STAMP - timedelta(minutes=3)).isoformat()}]
    current = [{"roce": 2}, {"observed": STAMP.isoformat()}]
    key = f"bottom:query-issuer:v5:NSE:FIRST|{FIRST}"
    fetch = AsyncMock(return_value=current)
    monkeypatch.setattr(issuer, "fetch_issuer", fetch)
    async with FakeRedis(decode_responses=True) as cache:
        await cache.set(key, json.dumps(stale))
        assert await issuer.issuer(None, cache, "NSE:FIRST", isin=FIRST) == stale
        assert await issuer.issuer(None, cache, "NSE:FIRST", isin=FIRST, observed_since=filed) == current
    fetch.assert_awaited_once_with(None, cache, "NSE:FIRST", key, FIRST)


@pytest.mark.anyio
async def test_archive_preparation_fills_new_close_and_repairs_matching_legacy_receipt(audit_db, monkeypatch):
    async with audit_db.engine.begin() as db:
        await db.run_sync(MarketDailyBar.__table__.create)
    older, discrepant, newest = (STAMP - timedelta(days=days) for days in (2, 1, 0))
    schedule = {close.date().isoformat(): close.isoformat() for close in (older, discrepant, newest)}
    files = {market.archive_url("NSE", day): exchange_file(day, "ABC") for day in schedule}
    original = {}
    async with audit_db.sessions.begin() as db:
        for close, matching in ((older, True), (discrepant, False)):
            day = close.date().isoformat()
            url = market.archive_url("NSE", day)
            checksum = sha256(files[url]).hexdigest() if matching else "0" * 64
            original[close.date()] = checksum
            await save_session(db, close.date(), "close:NSE", {
                "source": url, "rows": 1, "quotes": {f"NSE_EQ|{FIRST}": {"price": 10}},
                **({} if matching else {"bar_rows": 0}),
            }, close, checksum)
    downloads = []

    async def download(client, primary, alternate):
        downloads.append(alternate)
        return files[alternate]

    monkeypatch.setattr(market, "archive_download", download)
    inputs = ClosingInputs(audit_db.sessions, STAMP, schedule)
    master = {"NSE:ABC": {"isin": FIRST}}
    now = max(datetime.now(STAMP.tzinfo), newest + timedelta(minutes=16))
    async with FakeRedis(decode_responses=True) as cache:
        await preparation.warm_archive(None, cache, inputs, master, now)
        await preparation.warm_archive(None, cache, inputs, master, now)
        # A failed recent archive stays behind historical dates that never ran.
        await cache.delete(f"bottom:archive-prep:v1:NSE:{discrepant.date()}")
        await preparation.warm_archive(None, cache, inputs, master, now)
        await cache.delete(f"bottom:archive-prep:v1:NSE:{older.date()}")
        await preparation.warm_archive(None, cache, inputs, master, now)

    assert downloads == [market.archive_url("NSE", close.date().isoformat())
                         for close in (newest, discrepant, older, discrepant)]
    async with audit_db.sessions() as db:
        bars = (await db.scalars(select(MarketDailyBar.session))).all()
        assert set(bars) == {older.date(), newest.date()}
        saved = await get_session(db, older.date(), "close:NSE")
        assert saved.revision == original[older.date()]
        assert "bar_rows" not in saved.payload
        repaired = await get_session(db, older.date(), "archive-attempt:NSE")
        assert repaired.payload["status"] == "bars_verified"
        assert repaired.payload["receipt_revision"] == saved.revision


@pytest.mark.anyio
async def test_archive_preparation_uses_the_completed_calendar_for_each_venue(audit_db, monkeypatch):
    def schedule(*closes):
        return {close.date().isoformat(): close.isoformat() for close in closes}

    bse_close = STAMP - timedelta(days=1)
    calendars = {"NSE": schedule(STAMP, STAMP + timedelta(days=1)), "BSE": schedule(bse_close)}
    calls = []

    async def venue(self, client, name, identities, *, day, force):
        assert self.calendar == calendars[name]
        calls.append((name, day, identities, force))
        return {"verified": {}}

    monkeypatch.setattr(ClosingInputs, "venue", venue)
    inputs = ClosingInputs(audit_db.sessions, STAMP + timedelta(days=1), {})
    master = {"NSE:ABC": {"isin": FIRST}, "BSE:123": {"isin": SECOND}}
    async with FakeRedis(decode_responses=True) as cache:
        await preparation.warm_archive(None, cache, inputs, master, STAMP + timedelta(hours=2), calendars=calendars)
    assert calls == [
        ("NSE", STAMP.date(), {"NSE:ABC": FIRST}, False),
        ("BSE", bse_close.date(), {"BSE:123": SECOND}, False),
    ]


@pytest.mark.anyio
async def test_archive_preparation_and_catch_up_use_verified_historical_isin(audit_db, monkeypatch):
    from app.domains.bottom_fishing.archive_readiness import catch_up

    before = datetime.fromisoformat("2026-12-09T15:30:00+05:30")
    after = datetime.fromisoformat("2026-12-10T15:30:00+05:30")
    dates = {close.date().isoformat(): close.isoformat() for close in (before, after)}
    calls = []

    async def venue(self, client, name, identities, *, day, force):
        calls.append((name, day, identities["NSE:KAPSTON"], force))
        return {"verified": {}}

    monkeypatch.setattr(ClosingInputs, "venue", venue)
    inputs = ClosingInputs(audit_db.sessions, after, dates)
    master = {"NSE:KAPSTON": {"isin": "INE542Z01036"}}
    async with FakeRedis(decode_responses=True) as cache:
        await preparation.warm_archive(None, cache, inputs, master, after + timedelta(hours=2))
        await preparation.warm_archive(None, cache, inputs, master, after + timedelta(hours=2))
    assert calls == [("NSE", after.date(), "INE542Z01036", False),
                     ("NSE", before.date(), "INE542Z01028", False)]
    calls.clear()
    report = {"venues": {"NSE": {"sessions": [
        {"session": day, "close_at": close, "status": "receipt_missing", "last_attempt": None}
        for day, close in dates.items()]}}}
    async with FakeRedis(decode_responses=True) as cache:
        result = await catch_up(audit_db.sessions, None, cache, report, {"NSE:KAPSTON": "INE542Z01036"}, 2)
    assert len(result["attempts"]) == 2
    assert calls == [("NSE", after.date(), "INE542Z01036", False),
                     ("NSE", before.date(), "INE542Z01028", False)]
