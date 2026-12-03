import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fakeredis.aioredis import FakeRedis

from app.domains.bottom_fishing import closing_edition, cloud_screen, issuer_bulk, store
from app.domains.bottom_fishing.closing_inputs import ClosingInputs, observation, save_session
from test_auto_rebalance_audit_durability import audit_db, anyio_backend


@pytest.mark.anyio
async def test_shadow_counts_independent_rejections_without_certifying_its_fallback(audit_db, monkeypatch, tmp_path):
    stamp = datetime.fromisoformat("2026-02-16T15:30:00+05:30")
    offsets = [stamp - timedelta(days=offset) for offset in range(1, 16)]
    previous = [when for when in offsets if when.weekday() < 5][:10]
    calendar = {when.date().isoformat(): when.isoformat() for when in [*reversed(previous), stamp]}
    day = stamp.date()
    settings = store.Settings(screen_query="Current price > 100 AND Sales growth 3Years > 10").model_dump()
    isins = {"A": "INE179A01014", "B": "INE018A01030", "C": "INE121A01024", "D": "INE154A01025"}
    master = {f"NSE:{symbol}": dict(isin=isin, series="EQ", name=symbol) for symbol, isin in isins.items()}
    context = ClosingInputs(audit_db.sessions, stamp, calendar)
    await context.universe(AsyncMock(return_value=master))
    await context.save_issuers([
        observation(isins[symbol], {"sales_3y": 15}, stamp, day, "native") for symbol in ("A", "D")
    ])
    async with audit_db.sessions.begin() as db:
        quotes = {"NSE_EQ|" + isin: {"price": 80 if symbol == "B" else 150} for symbol, isin in isins.items()}
        await save_session(db, day, "close:NSE", {"quotes": quotes}, stamp)

    source = "fixture-provider"
    snapshot = tmp_path / "issuer-snapshot.json"
    snapshot.write_text(json.dumps({
        "schema_version": 1, "source": source, "session": day.isoformat(),
        "rows": [dict(isin=isins[symbol], observed_at=stamp.isoformat(), basis="consolidated",
                      values={"sales_3y": growth}) for symbol, growth in {"A": 15, "C": 20, "D": 5}.items()],
    }), encoding="utf-8")
    monkeypatch.setenv("BOTTOM_FISHING_ISSUER_BULK_FILE", str(snapshot))
    monkeypatch.setenv("BOTTOM_FISHING_ISSUER_BULK_ACTIVE", "1")
    await issuer_bulk.ingest(audit_db.sessions, calendar, stamp + timedelta(minutes=5))

    no_provider = AsyncMock(side_effect=AssertionError("durable close must use saved market and issuer data"))
    monkeypatch.setattr(cloud_screen, "technical_instruments", no_provider)
    monkeypatch.setattr(cloud_screen, "quotes", no_provider)
    monkeypatch.setattr(cloud_screen.market, "archive_download", no_provider)
    monkeypatch.setattr(cloud_screen, "issuer", no_provider)
    async with FakeRedis(decode_responses=True) as cache:
        report, *_ = await cloud_screen.query_matches(None, cache, 7, settings, stamp, calendar,
                                                       closing_publication=True, closing_inputs=context)
        assert not report["complete"]
        assert report["bulk_issuer_decisions"] == {
            "NSE:A": "same", "NSE:B": "independent", "NSE:C": "unknown", "NSE:D": "different",
        }
        assert {row["symbol"] for row in report["rows"]} == {"A", "D"}
        shadow = report["bulk_issuer_shadow"]
        revision, _ = await issuer_bulk.read(audit_db.sessions, day)
        assert shadow == {"source_revision": revision, "parity_version": issuer_bulk.PARITY_VERSION,
                          "compared": 3, "matching": 2, "independent": 1, "different": 1, "unresolved": 1,
                          "source": source, "active": False}

        query = closing_edition.query_key(settings)
        past = issuer_bulk.shadow_summary({"NSE:A": "same", "NSE:B": "independent"}, 2, "past")
        async with audit_db.sessions.begin() as db:
            for when in previous:
                await save_session(db, when.date(), issuer_bulk.parity_key(query),
                                   {**past, "source": source, "query": query}, when)

        promoted, *_ = await cloud_screen.query_matches(None, cache, 7, settings, stamp, calendar, report,
                                                         closing_publication=True, closing_inputs=context)
        assert promoted["complete"]
        assert {row["symbol"] for row in promoted["rows"]} == {"A", "C", "D"}
        assert promoted["bulk_issuer_shadow"] == {**shadow, "active": True}
        assert promoted["bulk_issuer_decisions"]["NSE:C"] == "unknown"
    no_provider.assert_not_awaited()


@pytest.mark.anyio
async def test_bulk_ingest_preserves_cutoff_proof_and_does_not_refresh_aged_values(audit_db, monkeypatch, tmp_path):
    stamp = datetime.fromisoformat("2026-02-16T15:30:00+05:30")
    following = stamp + timedelta(days=1)
    calendar = {when.date().isoformat(): when.isoformat() for when in (stamp, following)}
    day = stamp.date()
    source = "fixture-provider"
    statement, stale, market = "INE179A01014", "INE018A01030", "INE121A01024"
    snapshot = tmp_path / "issuer-snapshot.json"
    monkeypatch.setenv("BOTTOM_FISHING_ISSUER_BULK_FILE", str(snapshot))

    async with audit_db.sessions.begin() as db:
        legacy = await save_session(db, day, issuer_bulk.SOURCE_KIND,
                                    dict(source=source, rows={stale: {"sales_3y": 15}}), stamp)
    assert await issuer_bulk.read(audit_db.sessions, day) == (None, {})

    boundary = stamp - timedelta(days=7)
    old = boundary - timedelta(seconds=1)
    rows = [dict(isin=isin, observed_at=observed.isoformat(), basis="consolidated", values=values)
            for isin, observed, values in (
                (statement, boundary, {"sales_3y": 14, "cap": 100}),
                (stale, old, {"sales_3y": 15}),
                (market, stamp.astimezone(timezone.utc), {"cap": 200}),
            )]
    feed = dict(schema_version=1, source=source, session=day.isoformat(), rows=rows)
    snapshot.write_text(json.dumps(feed), encoding="utf-8")
    await issuer_bulk.ingest(audit_db.sessions, calendar, stamp + timedelta(minutes=5))
    revision, payload = await issuer_bulk.read(audit_db.sessions, day)
    assert revision and revision != legacy
    assert payload["rows"] == {statement: {"sales_3y": 14}, stale: {}, market: {"cap": 200}}
    assert payload["observed_at"] == {statement: boundary.isoformat(), stale: old.isoformat(), market: stamp.isoformat()}
    assert payload["session_close"] == stamp.isoformat()
    assert await issuer_bulk.read(audit_db.sessions, day, revision=legacy) == (None, {})
    assert await issuer_bulk.read(audit_db.sessions, day, revision=revision) == (revision, payload)

    await issuer_bulk.ingest(audit_db.sessions, calendar, stamp + timedelta(minutes=10))
    assert await issuer_bulk.read(audit_db.sessions, day) == (revision, payload)

    next_day = following.date()
    assert await issuer_bulk.read(audit_db.sessions, next_day) == (None, {})
    snapshot.write_text(json.dumps({**feed, "session": next_day.isoformat()}), encoding="utf-8")
    await issuer_bulk.ingest(audit_db.sessions, calendar, following + timedelta(minutes=5))
    _, next_payload = await issuer_bulk.read(audit_db.sessions, next_day)
    assert next_payload["rows"] == {statement: {}, stale: {}, market: {}}

    future = {**rows[0], "observed_at": "2026-02-16T18:31:00+00:00"}
    snapshot.write_text(json.dumps({**feed, "rows": [future]}), encoding="utf-8")
    with pytest.raises(ValueError, match="later than its declared session"):
        await issuer_bulk.ingest(audit_db.sessions, calendar, following)
