from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.domains.portfolio_events import exit_read, native_threat_read, technical_reference_read

NOW = datetime(2026, 12, 28, 6, tzinfo=UTC)


def request(trigger, status, *, published=None, digest="current", alerts=0):
    return SimpleNamespace(trigger=trigger, status=status, published_at=published,
                           result_digest="proof" if published else None,
                           capture_digest=digest,
                           result={"rows": [{"held": True, "alert": {} if not alerts else {"id": "event"}}]})


@pytest.mark.parametrize("market", ["india", "us"])
def test_periodic_projection_separates_running_stage_and_last_publication(monkeypatch, market):
    stage = request("stage2", "completed", published=NOW)
    running = request("periodic", "running")
    old = request("periodic", "partial", published=NOW-timedelta(hours=3), digest="old", alerts=1)
    failure = request("periodic", "failed", published=NOW)
    def receipt(row, now):
        return {"trigger":row.trigger, "status":row.status, "market":market,
                "holdings_quality":{"complete":0,"provisional":1,"unassessed":0} if row.published_at else None}
    monkeypatch.setattr(native_threat_read.relay, "receipt", receipt)
    result = native_threat_read.periodic_summary([stage,running], [stage,failure,old], "current", NOW, NOW+timedelta(hours=3))
    assert result["receipt"]["status"] == "running"
    assert result["last_publication"]["status"] == "partial"
    assert result["publication_matches_capture"] is False
    assert result["publication_urgent_holdings"] == 1
    assert result["next_scheduled_run"] == (NOW+timedelta(hours=3)).isoformat()
    missing = native_threat_read.periodic_summary([stage], [stage], "current", NOW, NOW+timedelta(hours=3))
    assert missing["receipt"] is None and missing["last_publication"] is None
    assert missing["publication_urgent_holdings"] is None


@pytest.mark.parametrize("market,venues", [("india",{"NSE","BSE"}),("us",{"NASDAQ"})])
def test_known_regular_calendar_off_hours(market, venues):
    sunday = datetime(2026,12,27,12,tzinfo=UTC)
    reference = technical_reference_read.calendar_reference(market,sunday,venues,[])
    assert reference["state"] == "Market Closed"
    assert datetime.fromisoformat(reference["next_open_at"]) > sunday


@pytest.mark.anyio
@pytest.mark.parametrize("market", ["india", "us"])
async def test_archive_reference_gap_preserves_existing_saved_proposals(monkeypatch, market):
    listing = "NSE:TEST" if market == "india" else "NASDAQ:TEST"
    saved = {"proposals":{"csv-scorecard":{"support":1,"review_only":True}}}
    row = {"listing":listing,"identity":"exact","shadow_proposals":saved,"active_level":None}
    projection = {"technical":{},"capture_valid":True,"rows":[row]}
    class DB:
        @asynccontextmanager
        async def begin_nested(self):
            yield
    monkeypatch.setattr(technical_reference_read.market_archive,"identity_matches",lambda *args:True)
    async def calendar(*args,**kw): return []
    monkeypatch.setattr(technical_reference_read,"read_verified_calendar_events",calendar)
    monkeypatch.setattr(technical_reference_read,"archive_schedule",lambda *args:{})
    async def history(*args,**kw):
        return {},{listing:{"reason":"Latest session missing"}}
    monkeypatch.setattr(technical_reference_read,"read_history",history)
    result = await technical_reference_read.add_technical_references(DB(),market,projection)
    assert result["rows"][0]["shadow_proposals"] is saved
    assert result["rows"][0]["reference_gap"] == "Latest session missing"
    assert result["rows"][0]["active_level"] is None
    assert "archive_references" not in row


@pytest.mark.anyio
@pytest.mark.parametrize("market", ["india", "us"])
async def test_previous_completed_reference_keeps_current_gap_and_review_only_status(monkeypatch, market):
    listing = "NSE:TEST" if market == "india" else "NASDAQ:TEST"
    row = {"listing": listing, "identity": "exact", "active_level": None}
    projection = {"technical": {"observed_at": NOW.isoformat(), "fresh_observations": 0},
                  "capture_valid": True, "rows": [row]}
    observation = {"archive_revision": "proof"}
    bar_at = (NOW - timedelta(days=1)).isoformat()
    proposal = {"review_only": True, "decision_at": bar_at, "last_completed_close": 100}

    class DB:
        @asynccontextmanager
        async def begin_nested(self):
            yield

    async def calendar(*args, **kwargs):
        return []

    async def history(*args, previous_session_reference, **kwargs):
        assert previous_session_reference
        return {listing: observation}, {listing: {"previous_completed_session": True,
                "expected_end": "2026-12-28", "session_end": "2026-12-27"}}

    monkeypatch.setattr(technical_reference_read.market_archive, "identity_matches", lambda *args: True)
    monkeypatch.setattr(technical_reference_read, "read_verified_calendar_events", calendar)
    monkeypatch.setattr(technical_reference_read, "archive_schedule", lambda *args: {})
    monkeypatch.setattr(technical_reference_read, "read_history", history)
    monkeypatch.setattr(technical_reference_read, "candidates", lambda *args, **kwargs: {"csv-scorecard": proposal})

    result = await technical_reference_read.add_technical_references(DB(), market, projection)
    assert result["technical"]["reference_archive"]["previous_completed_session_holdings"] == 1
    assert result["technical"]["fresh_observations"] == 0
    assert row["active_level"] is None
    assert row["archive_references"]["review_only"] is True
    assert row["archive_references"]["proposals"]["csv-scorecard"]["decision_at"] == bar_at
    assert "2026-12-28 unavailable" in row["reference_gap"]
    assert "historical references from 2026-12-27" in row["reference_gap"]


@pytest.mark.anyio
@pytest.mark.parametrize("market, listing", [("india", "NSE:TEST"), ("us", "NASDAQ:TEST")])
async def test_optional_archive_timeout_preserves_required_coverage(monkeypatch, market, listing):
    snapshot = SimpleNamespace(captured_at=NOW, holdings_count=1)
    saved = {"proposals": {"csv-scorecard": {"support": 100, "review_only": True}}}
    row = {"listing": listing, "identity": "exact", "shadow_proposals": saved, "active_level": None}
    projection = {"technical": {}, "capture_valid": True, "rows": [row]}

    class DB:
        invalidated = False

        async def scalar(self, _):
            return snapshot

        @asynccontextmanager
        async def begin_nested(self):
            yield

    db = DB()

    async def roster(*args):
        return [], [], []

    async def shadow(*args, **kwargs):
        return projection

    async def runtime(db, *, owner, market, projection):
        assert not db.invalidated
        projection["technical"]["fresh_observations"] = 0
        projection["technical"]["observed_at"] = NOW.isoformat()
        return projection

    async def native(db, owner, market, snapshot, projection):
        assert not db.invalidated
        projection["threat"] = {"periodic": {"receipt": "owner-scoped-fixture"}}
        return projection

    async def history(db, *args, **kwargs):
        db.invalidated = True
        raise TimeoutError

    monkeypatch.setattr(exit_read, "capture_key", lambda *args: "exact-capture")
    monkeypatch.setattr(exit_read, "valid_capture", lambda *args: True)
    monkeypatch.setattr(exit_read, "saved_roster", roster)
    monkeypatch.setattr(exit_read, "project_exit_coverage", lambda **kwargs: projection)
    monkeypatch.setattr(exit_read, "add_current_shadow", shadow)
    monkeypatch.setattr(exit_read, "add_technical_runtime", runtime)
    monkeypatch.setattr(native_threat_read, "add_native_assessment", native)
    monkeypatch.setattr(technical_reference_read.market_archive, "identity_matches", lambda *args: True)
    monkeypatch.setattr(technical_reference_read, "archive_schedule", lambda *args: {})
    monkeypatch.setattr(technical_reference_read, "read_history", history)

    async def calendar(*args, **kwargs):
        return []

    monkeypatch.setattr(technical_reference_read, "read_verified_calendar_events", calendar)
    result = await exit_read.current_exit_coverage(db, 7, market, technical_references=True)
    assert db.invalidated
    assert result["technical"]["reference_archive"]["status"] == "Unavailable"
    assert result["technical"]["reference_archive"]["observed_at"] == NOW.isoformat()
    assert result["technical"]["fresh_observations"] == 0
    assert result["threat"]["periodic"]["receipt"] == "owner-scoped-fixture"
    assert result["rows"][0]["shadow_proposals"] is saved
    assert result["rows"][0]["active_level"] is None


@pytest.mark.parametrize("market", ["india", "us"])
def test_unassessed_news_report_is_latest_publication_not_legacy_clearance(monkeypatch, market):
    old = request("periodic", "completed", published=NOW-timedelta(hours=3))
    current = request("periodic", "unverified", published=NOW)
    current.result["assessment_type"] = "News-based LLM assessment"
    monkeypatch.setattr(native_threat_read.relay, "receipt", lambda row, now: {
        "trigger":row.trigger, "status":row.status, "market":market, "holdings_quality":None,
        "assessment_type":row.result.get("assessment_type")})
    result = native_threat_read.periodic_summary([current], [old,current], "current", NOW, NOW+timedelta(hours=3))
    assert result["last_publication"]["status"] == "unverified"
    assert result["last_publication"]["assessment_type"] == "News-based LLM assessment"
    assert result["publication_matches_capture"]
