from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from fakeredis.aioredis import FakeRedis

from app.domains.auth.models import User
from app.domains.bottom_fishing import closing_edition, cloud_screen, issuer_bulk, store
from app.domains.bottom_fishing.actionables import review_only_summary, screen_review_only
from app.domains.bottom_fishing.closing_inputs import ClosingInputs, observation, save_session
from test_auto_rebalance_audit_durability import audit_db, anyio_backend


STAMP = datetime.fromisoformat("2026-12-02T15:30:00+05:30")
FIRST = "INE179A01014"
SECOND = "INE018A01030"
THIRD = "INE121A01024"
PREVIOUS = (STAMP - timedelta(days=1)).date().isoformat()
CALENDAR = {PREVIOUS: (STAMP - timedelta(days=1)).isoformat(), STAMP.date().isoformat(): STAMP.isoformat()}


@pytest.mark.anyio
async def test_new_close_reuses_durable_inputs_after_cache_loss(audit_db, monkeypatch):
    settings = store.Settings(screen_query="Current price > 100 AND Sales growth 3Years > 10").model_dump()
    context = ClosingInputs(audit_db.sessions, STAMP, CALENDAR)
    master = {f"NSE:{symbol}": dict(isin=isin, series="EQ", name=symbol)
              for symbol, isin in zip(("A", "B", "C"), (FIRST, SECOND, THIRD), strict=True)}
    await context.universe(AsyncMock(return_value=master))
    await context.save_histories({"NSE_EQ|" + FIRST: [101.0] * 60}, PREVIOUS)
    await context.save_issuers([observation(FIRST, {"sales_3y": 15, "cap": 200},
                                            STAMP - timedelta(days=2), STAMP.date() - timedelta(days=2), "test")])
    async with audit_db.sessions.begin() as db:
        await save_session(db, STAMP.date(), "close:NSE", dict(quotes={
            "NSE_EQ|" + FIRST: {"price": 150},
            "NSE_EQ|" + SECOND: {"price": 80},
            "NSE_EQ|" + THIRD: {"price": 170},
        }), STAMP)
    new_context = ClosingInputs(audit_db.sessions, STAMP, CALENDAR)
    no_provider = AsyncMock(side_effect=AssertionError("durable close must use saved market data"))
    monkeypatch.setattr(cloud_screen, "technical_instruments", no_provider)
    monkeypatch.setattr(cloud_screen, "quotes", no_provider)
    monkeypatch.setattr(cloud_screen.market, "archive_download", no_provider)
    assert await new_context.history(["NSE_EQ|" + FIRST], PREVIOUS) == {"NSE_EQ|" + FIRST: [101.0] * 60}
    facts = await new_context.issuers([FIRST], STAMP + timedelta(minutes=15))
    assert facts[FIRST]["values"] == {"sales_3y": 15}
    async with FakeRedis(decode_responses=True) as cache:
        result, *_ = await cloud_screen.query_matches(None, cache, 7, settings, STAMP, CALENDAR,
                                                       closing_publication=True, closing_inputs=new_context)
        assert result["query_coverage"] == dict(universe=3, matched=1, rejected=1, unresolved=1, accounted=3)
        assert result["missing_counts"] == {"Sales growth 3Years": 1}
        assert not result["complete"]
        assert [r["symbol"] for r in result["rows"]] == ["A"]
        await new_context.save_issuers([observation(THIRD, {"sales_3y": 9}, STAMP, STAMP.date(), "test")])
        final, *_ = await cloud_screen.query_matches(None, cache, 7, settings, STAMP, CALENDAR, result,
                                                      closing_publication=True, closing_inputs=new_context)
        assert final["complete"] and final["query_coverage"]["rejected"] == 2
    no_provider.assert_not_awaited()


@pytest.mark.anyio
async def test_last_verified_receipt_never_enters_current_candidates(audit_db):
    settings = store.Settings(screen_query="Current price > 10").model_dump()
    stamp = STAMP - timedelta(days=1)
    signature = closing_edition.discovery_key(settings)
    async with audit_db.sessions.begin() as db:
        (await db.get(User, 7)).email = store.OWNER_EMAIL
        store.append(db, 7, closing_edition.verification_key(settings, signature),
                     dict(market_as_of=stamp.isoformat(), edition_id="previous", total=1, qualified=1,
                          rows=[dict(symbol="VERIFIED", exchange="NSE", qualified=True)]))
    async with audit_db.sessions() as db:
        edition = await closing_edition.read_with_review(db, settings, STAMP)
    state = closing_edition.state_for(settings, STAMP, edition)
    report = state["original_results"]
    assert state["screen_status"] == "partial" and report["last_verified"]["edition_id"] == "previous"
    assert report["rows"] == [] and screen_review_only(report)
    rows = [dict(symbol="A", qty=10, reason="Proposed buy")]
    assert review_only_summary(rows)["sized"] == 0 and "qty" not in rows[0]
    assert screen_review_only({"external_matches_only": True, "complete": True})


@pytest.mark.anyio
async def test_bulk_activation_requires_ten_consecutive_matching_sessions(audit_db, monkeypatch):
    source = "fixture-provider"
    query = "a" * 64
    monkeypatch.setenv("BOTTOM_FISHING_ISSUER_BULK_ACTIVE", "1")
    preceding = [STAMP - timedelta(days=offset) for offset in range(1, 21)]
    trading = [when for when in preceding if when.weekday() < 5][:11]
    calendar = {when.date().isoformat(): when.isoformat() for when in [STAMP, *trading]}
    missing = trading[4]
    complete = dict(source=source, query=query, compared=50, different=0, unresolved=0,
                    parity_version=issuer_bulk.PARITY_VERSION)
    async with audit_db.sessions.begin() as db:
        for when in trading:
            if when == missing:
                continue
            await save_session(db, when.date(), issuer_bulk.parity_key(query),
                               complete, when)
    assert not await issuer_bulk.ready(audit_db.sessions, STAMP.date(), query, source, calendar=calendar)
    async with audit_db.sessions.begin() as db:
        await save_session(db, missing.date(), issuer_bulk.parity_key(query), complete, missing)
    assert await issuer_bulk.ready(audit_db.sessions, STAMP.date(), query, source, calendar=calendar)
    assert not await issuer_bulk.ready(audit_db.sessions, STAMP.date(), query, "another-source", calendar=calendar)

    async with audit_db.sessions.begin() as db:
        await save_session(db, missing.date(), issuer_bulk.parity_key(query), {**complete, "independent": 50},
                           missing + timedelta(minutes=5))
    assert not await issuer_bulk.ready(audit_db.sessions, STAMP.date(), query, source, calendar=calendar)

    async with audit_db.sessions.begin() as db:
        await save_session(db, missing.date(), issuer_bulk.parity_key(query), {**complete, "parity_version": 2},
                           missing + timedelta(minutes=10))
    assert not await issuer_bulk.ready(audit_db.sessions, STAMP.date(), query, source, calendar=calendar)
