from datetime import datetime, timedelta, timezone

import pytest

from app.domains.scorecards import market_archive, storage, technical_sources
from app.domains.scorecards.technical_v3 import BENCHMARK
from app.domains.swing_playbooks.benchmark import prior_benchmark
from test_auto_rebalance_audit_durability import audit_db, anyio_backend

CUTOFF = datetime.fromisoformat("2026-12-07T07:45:00+05:30")
ISIN = "INF204KB14I2"
SOURCE = {
    "instrument": ISIN, "master": market_archive.INDIA_MASTER, "calendar": technical_sources.HOLIDAYS,
    "actions": [],
    "action_url": (
        "https://www.nseindia.com/api/corporates-corporateActions"
        "?index=equities&from_date=01-08-2026&to_date=04-12-2026"
    ),
}


def rows(calendar):
    return [
        {
            "kind": "daily_bar", "as_of": close, "isin": ISIN, "basis": "venue-raw",
            "url": market_archive.india_bar_url("NSE", day),
            "received_at": (datetime.fromisoformat(close) + timedelta(hours=2)).isoformat(),
            "open": 101, "high": 103, "low": 100, "close": 102, "volume": 3000,
        }
        for day, close in calendar.items()
    ]


async def save_packet(db, identity, calendar, market_rows, closed, *, source=None):
    # This is the shape of a standard Technical packet for a held stock.
    # There is no separate benchmark scorecard ledger.
    saved = await storage.append(db, 7001, "packet", identity, {"research": {
        "version": 3, "calendars": {"NSE": calendar}, "listings": {BENCHMARK: market_rows},
        "technical": {
            "NSE:DIVISLAB": {"coverage": "Complete", "sources": {"benchmark": SOURCE if source is None else source}},
        },
    }}, revision_id=1)
    saved.row.created_at = closed.astimezone(timezone.utc).replace(tzinfo=None)
    await db.commit()
    return saved.row.id


@pytest.mark.anyio
async def test_recover_benchmark_from_scoped_technical_packets(audit_db):
    calendar = technical_sources.session_calendar(CUTOFF, "NSE", [], 61)
    candles = rows(calendar)
    async with audit_db.sessions() as db:
        recent = await save_packet(db, "recent", calendar, candles[1:], CUTOFF - timedelta(days=1))
        old = await save_packet(db, "old", calendar, candles[:50], CUTOFF - timedelta(days=2))
        reused = await prior_benchmark(db, 7, CUTOFF)
        assert reused["packetIds"] == [recent, old]
        assert reused["instrument"] == ISIN
        assert reused["stock"] == {}
        assert [row["as_of"] for row in reused["bars"]] == list(calendar.values())
        assert await prior_benchmark(db, 8, CUTOFF) is None


@pytest.mark.anyio
async def test_rejected_mismatched_and_post_cutoff_benchmark_records(audit_db):
    calendar = technical_sources.session_calendar(CUTOFF, "NSE", [], 61)
    candles = rows(calendar)
    original = candles[-1]
    bad = [
        {**original, "basis": "unverified-provider"},
        {**original, "isin": "INF000000101"},
        {**original, "url": "https://example.org/export"},
        {**original, "as_of": (datetime.fromisoformat(original["as_of"]) - timedelta(hours=1)).isoformat()},
        {**original, "received_at": (CUTOFF + timedelta(hours=1)).isoformat()},
    ]
    async with audit_db.sessions() as db:
        await save_packet(db, "bad", calendar, bad, CUTOFF - timedelta(hours=3))
        await save_packet(db, "missing-action-evidence", calendar, candles, CUTOFF - timedelta(hours=2),
                          source={**SOURCE, "action_url": None})
        await save_packet(db, "future", calendar, candles, CUTOFF + timedelta(seconds=1))
        assert await prior_benchmark(db, 7, CUTOFF) is None
