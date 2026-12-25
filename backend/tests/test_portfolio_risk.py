from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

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


def test_contained_worker_only_nominates_named_task_during_risk_windows(monkeypatch):
    from app.core.config import settings
    from app.core.recovery import PORTFOLIO_RISK_TASK
    from app.domains.scorecards.pair_delivery import relay_portfolio_risk

    app = SimpleNamespace(send_task=Mock())
    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    monkeypatch.setattr(settings, "portfolio_held_risk_enabled", True)
    monkeypatch.setattr(settings, "portfolio_overnight_risk_enabled", True)
    for non_window in ("2026-12-12T03:25:30Z", "2026-12-11T14:30:00Z", "2026-12-25T14:25:30Z"):
        relay_portfolio_risk(app, stamp(non_window))
    app.send_task.assert_not_called()
    for scheduled in ("2026-12-11T03:25:30Z", "2026-12-11T14:15:30Z", "2026-12-11T14:25:30Z", "2026-12-11T21:30:30Z"):
        relay_portfolio_risk(app, stamp(scheduled))
        app.send_task.assert_called_once_with(PORTFOLIO_RISK_TASK, expires=45, retry=False)
        app.send_task.reset_mock()
    monkeypatch.setenv("CREDX_RECOVERY_MODE", "0")
    relay_portfolio_risk(app, stamp("2026-12-11T14:25:30Z"))
    app.send_task.assert_not_called()


@pytest.mark.asyncio
async def test_contained_risk_does_not_reach_providers_without_redis_admission(monkeypatch):
    from app.domains.portfolio_events import risk_service

    class Clock(datetime):
        @classmethod
        def now(cls, zone):
            return stamp("2026-12-11T03:25:30Z").astimezone(zone)

    class Denied:
        set = AsyncMock(return_value=False)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

    denied = Denied()
    provider = AsyncMock(side_effect=AssertionError("unadmitted provider call"))
    monkeypatch.setattr(risk_service, "datetime", Clock)
    monkeypatch.setattr(risk_service, "redis_client", lambda: denied)
    monkeypatch.setattr(risk_service, "scheduled_inputs", provider)
    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    assert await risk_service.run_scheduled() == 0
    denied.set.assert_awaited_once_with(risk_service.RECOVERY_ADMISSION_KEY, "1", nx=True, ex=85)
    provider.assert_not_awaited()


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


def test_every_india_broker_row_accounted_including_unverified_and_over_limit(monkeypatch):
    from app.domains.portfolio_events import risk_evidence

    monkeypatch.setattr(risk_evidence, "MAX_HOLDINGS", 1)
    def row(symbol, quantity=1, isin="INABCDEFGHI1", t1_quantity=0):
        return {"exchange": "NSE", "tradingsymbol": symbol, "quantity": quantity,
                "isin": isin, "t1_quantity": t1_quantity}
    snapshot = SimpleNamespace(user_id=1, holdings=[
        row("A"), row("B"), row("C"), row("C"), row("D", None),
        row("E", isin=None), row("", 1), row("F", 0, t1_quantity=1), None,
    ])
    holdings, gaps = risk_evidence.snapshot_holdings_with_gaps(snapshot, "india")
    assert [item.listing for item in holdings] == ["NSE:A"]
    assert [row["snapshot_row"] for row in gaps] == list(range(2, 10))
    assert all(row["status"] == "Unverified" for row in gaps)
    assert "limit" in gaps[0]["reason"]
    assert all("Duplicate" in row["reason"] for row in gaps[1:3])
    assert len(holdings) + len(gaps) == len(snapshot.holdings)


def test_us_listing_gaps_never_reach_evidence_collectors():
    from app.domains.portfolio_events.risk_evidence import snapshot_holdings_with_gaps

    directory = [{"instrument": "NASDAQ:TEST", "symbol": "TEST",
                  "security_id": "SEC:123:TEST", "listing_mic": "XNAS", "share_class": "TEST"}]
    snapshot = SimpleNamespace(user_id=1, holdings=[
        {"symbol": "TEST", "quantity": 1.5},
        {"symbol": "UNKNOWN", "quantity": 1},
        {"symbol": "NYSE:OTHER", "quantity": 1},
        {"symbol": "INVALID", "quantity": float("nan")},
    ])
    holdings, gaps = snapshot_holdings_with_gaps(snapshot, "us", directory)
    assert [(item.listing, item.units) for item in holdings] == [("NASDAQ:TEST", 1.5)]
    assert [row["snapshot_row"] for row in gaps] == [2, 3, 4]
    assert all(row["status"] == "Unverified" for row in gaps)
    assert "identity unverified" in gaps[0]["reason"]


def test_coverage_gaps_are_preserved_in_stored_read_schema():
    from app.domains.portfolio_events.risk_router import Coverage, HeldObservation

    gap = {"listing": "Unverified holding row 2", "status": "Unverified",
           "reason": "Listing identity unverified", "snapshot_row": 2}
    coverage = Coverage(checked=1, holdings=2, gaps=[gap])
    assert coverage.model_dump()["gaps"] == [gap]
    assert HeldObservation(**gap).snapshot_row == 2
    assert Coverage(checked=1, holdings=1).gaps is None


def test_duplicate_us_alias_with_invalid_quantity_does_not_certify_other_row():
    from app.domains.portfolio_events.risk_evidence import snapshot_holdings_with_gaps

    directory = [{"instrument": "NASDAQ:TEST", "symbol": "TEST",
                  "security_id": "SEC:123:TEST", "listing_mic": "XNAS", "share_class": "TEST"}]
    snapshot = SimpleNamespace(user_id=1, holdings=[
        {"symbol": "TEST", "quantity": 1.5}, {"symbol": "NYSE:TEST", "quantity": None},
    ])
    holdings, gaps = snapshot_holdings_with_gaps(snapshot, "us", directory)
    assert holdings == []
    assert len(gaps) == 2
    assert all("Duplicate" in row["reason"] for row in gaps)


from app.domains.portfolio_events.exit_projection import project_exit_coverage


EXIT_TEST_AT = datetime(2026, 12, 24, 10, tzinfo=UTC)
EXIT_TEST_HOLDING = SimpleNamespace(listing="NYSE:ABC", identity="verified-id", units=2)


def projection(records=(), holdings=(EXIT_TEST_HOLDING,), gaps=(), expected=1, valid=True):
    return project_exit_coverage(market="us", capture_key="15", captured_at=EXIT_TEST_AT,
                                 holdings=holdings, gaps=gaps, expected=expected,
                                 records=records, capture_valid=valid)


def snapshot(identity, kind, **kwargs):
    return SimpleNamespace(version="legacy-revision", cutoff=EXIT_TEST_AT, kind=kind,
                           payload={"holdings": [{"listing": EXIT_TEST_HOLDING.listing, "identity": identity}], **kwargs})


def test_legacy_support_break_never_becomes_live_breach():
    result = projection([snapshot(EXIT_TEST_HOLDING.identity, "close", held=[
        {"listing": EXIT_TEST_HOLDING.listing, "identity": EXIT_TEST_HOLDING.identity, "status": "Confirmed support break", "support": 90}
    ])])
    row = result["rows"][0]
    assert row["technical_evidence"]["support"] == 90
    assert row["active_level"] is None and row["verified_ltp"] is None
    assert row["risk_exit_status"] == "Evidence Pending"
    assert result["urgent_count"] is None and result["technical"]["assessed"] == 0


def test_identity_mismatch_excludes_old_evidence_and_no_event_is_not_no_risk():
    result = projection([snapshot("different-id", "preopen", overnight=[
        {"listing": EXIT_TEST_HOLDING.listing, "status": "Event risk", "reason": "8-K"}
    ])])
    assert not result["rows"][0]["filings"]
    assert result["threat"]["assessed"] == 0
    assert result["threat"]["next_scheduled_run"] is None
    assert result["rows"][0]["threat_score"] is None


def test_full_roster_gaps_preserved_and_incomplete_capture_explicit():
    result = projection(gaps=[{"listing": "Unverified holding row 2", "reason": "Identity conflict"}], expected=3)
    assert len(result["rows"]) == 2
    assert result["expected_holdings"] == 3 and result["unaccounted_holdings"] == 1
    assert result["rows"][1]["identity"] is None
    assert result["rows"][1]["technical_status"] == "Unverified"
    assert projection(holdings=[], expected=3, valid=False)["capture_valid"] is False


def test_filing_evidence_remains_a_filing_not_an_urgent_exit():
    result = projection([snapshot(EXIT_TEST_HOLDING.identity, "preopen", overnight=[
        {"listing": EXIT_TEST_HOLDING.listing, "status": "Event risk", "reason": "8-K"}
    ])])
    assert result["rows"][0]["filings"][0]["evidence_revision"] == "legacy-revision"
    assert result["rows"][0]["threat_status"] == "Evidence Pending"
    assert result["notifications_status"] == "Unavailable"


@pytest.mark.asyncio
async def test_current_exit_coverage_latest_owner_capture_and_exact_evidence(monkeypatch):
    from app.domains.portfolio_events.exit_read import current_exit_coverage
    from app.domains.portfolio_events.protective_models import ProtectivePosition, ProtectiveLevelRevision, ProtectiveEvent, ProtectiveEventUpdate, ProtectiveMail
    from app.domains.runs.models import AutoRebalanceWorkflow, AutoRebalanceWorkflowStage
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all, tables=[User.__table__, ZerodhaPortfolioSnapshot.__table__, PortfolioRiskSnapshot.__table__, AutoRebalanceWorkflow.__table__, AutoRebalanceWorkflowStage.__table__, ProtectivePosition.__table__, ProtectiveLevelRevision.__table__, ProtectiveEvent.__table__, ProtectiveEventUpdate.__table__, ProtectiveMail.__table__])
        factory = async_sessionmaker(engine, expire_on_commit=False)
        at = stamp("2026-12-10T22:00:00Z")
        def capture(owner, captured, symbol):
            return ZerodhaPortfolioSnapshot(user_id=owner, snapshot_date=captured.date(), captured_at=captured,
                holdings_count=1, holdings=[{"exchange":"NSE", "tradingsymbol":symbol, "quantity":1, "isin":"INABCDEFGHI1"}])
        async with factory() as db:
            db.add_all([capture(1, at, "OLD"), capture(1, at+timedelta(days=1), "NEW"), capture(2, at, "PRIVATE")])
            await db.commit()
            owner = await current_exit_coverage(db, 1, "india")
            assert [row["listing"] for row in owner["rows"]] == ["NSE:NEW"]
            assert owner["reconciled_holdings"] == 1 and owner["technical"]["assessed"] == 0
            other = await current_exit_coverage(db, 2, "india")
            assert [row["listing"] for row in other["rows"]] == ["NSE:PRIVATE"]
            assert not (await current_exit_coverage(db, 3, "india"))["capture_valid"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_us_exit_registry_reuses_only_exact_owner_capture_and_held_roles(monkeypatch):
    from app.domains.portfolio_events import exit_read
    from app.domains.portfolio_events.risk_evidence import snapshot_holdings_with_gaps

    at = stamp("2026-12-10T22:00:00Z")
    snapshot = SimpleNamespace(id=42, user_id=1, captured_at=at, holdings=[{"symbol":"ABC","quantity":2}])
    def document(owner=1, capture=at, origin="both", security="SEC:42:ABC"):
        identity = 'us:["'+security+'","XNAS","COMMON"]'
        return SimpleNamespace(summary_json={"manifest":{"owner_id":owner,"market":"us","snapshot_at":capture.isoformat(),
            "stocks":[{"listing":"NASDAQ:ABC","identity":identity,"origin":origin}]}})
    monkeypatch.setattr(exit_read, "read_verified_listings", lambda owner: {"listings":[]})
    db = SimpleNamespace(scalars=AsyncMock(return_value=SimpleNamespace(all=lambda:[document(owner=2),
        document(capture=at-timedelta(days=1)),document(origin="contender"),document()])))
    registry = await exit_read.saved_us_registry(db, 1, snapshot, [])
    assert len(registry) == 1
    holdings, gaps = snapshot_holdings_with_gaps(snapshot, "us", registry)
    assert [row.listing for row in holdings] == ["NASDAQ:ABC"] and not gaps
    db.scalars.return_value = SimpleNamespace(all=lambda:[document(),document(security="SEC:99:ABC")])
    registry = await exit_read.saved_us_registry(db, 1, snapshot, [])
    assert len(registry) == 2
    holdings, gaps = snapshot_holdings_with_gaps(snapshot, "us", registry)
    assert not holdings and len(gaps) == 1


def test_shadow_setup_support_does_not_use_decision_candle_or_activate_level():
    from app.domains.portfolio_events.protective_setups import candidates, CARDS

    start = stamp("2026-09-01T20:00:00Z")
    bars = []
    schedule = {}
    for i in range(70):
        at = start + timedelta(days=i)
        day = at.date().isoformat()
        center = 100 + i / 10
        low = center - 1
        if i == 45:
            low = 88
        if i == 60:
            low = 96
        if i == 69:
            low = 70  # the decision candle cannot become its own support
        bars.append((day, (center, center+1, low, center, 100)))
        schedule[day] = at.isoformat()
    evidence = {"bars":bars, "session_times":schedule, "basis":"provider-split-adjusted",
                "source":"https://example.test/verified", "decision_at":at.isoformat(), "received_at":at.isoformat()}
    result = candidates("us", "NASDAQ:ABC", "us:test", evidence, cutoff=at)
    assert set(result) == set(CARDS)
    assert result[CARDS[0]]["support"] == 88
    assert result[CARDS[0]]["support_date"] == bars[45][0]
    assert result[CARDS[1]]["support"] == 96
    assert result[CARDS[1]]["support_date"] == bars[60][0]
    assert all(row["proposed_stop"] is None and row["review_only"] for row in result.values())
    assert all(row["atr14"] for row in result.values())
    evidence["basis"] = "unverified-provider"
    assert all(row["status"] == "Unverified" for row in candidates("us", "NASDAQ:ABC", "us:test", evidence, cutoff=at).values())


def test_shadow_output_full_universe_even_if_numeric_rows_omitted():
    from app.domains.scorecards.protective_shadow import card_output
    from app.domains.portfolio_events.protective_setups import CARDS

    manifest = {"market":"india", "stocks":[{"listing":"NSE:A","isin":"INABCDEFGHI1"},
                                          {"listing":"NSE:B","isin":"INABCDEFGHI2"}]}
    result = card_output(manifest, CARDS[2])
    assert result["input_count"] == 2
    assert {row["listing"] for row in result["rows"]} == {"NSE:A", "NSE:B"}
    assert result["known_supports"] == 0
    assert all(row["status"] == "Unverified" for row in result["rows"])


@pytest.mark.asyncio
async def test_shadow_receipt_exact_owner_capture_identity_only(monkeypatch):
    from app.domains.portfolio_events.exit_read import add_current_shadow
    from app.domains.scorecards import storage
    from app.domains.scorecards import protective_recovery
    monkeypatch.setattr(protective_recovery, "latest", AsyncMock(return_value=None))
    monkeypatch.setattr(storage, "by_key", AsyncMock(return_value=None))

    at = stamp("2026-12-10T22:00:00Z")
    snapshot = SimpleNamespace(id=42, captured_at=at)
    def document(owner=1, capture=at):
        return SimpleNamespace(id=17, workflow_id=12, summary_json={"manifest":{"owner_id":owner,"market":"india","snapshot_at":capture.isoformat(),
            "stocks":[{"listing":"NSE:ABC","isin":"INABCDEFGHI1","origin":"both",
                       "protective_setup_proposals":{"review_only":True, "active_level":None, "proposals":{}}}]}})
    projection = {"rows":[{"listing":"NSE:ABC","identity":"INABCDEFGHI1"},
                           {"listing":"NSE:ABC","identity":"INABCDEFGHI2"},
                           {"listing":"BSE:ABC","identity":"INABCDEFGHI1"},
                           {"listing":"NSE:OTHER","identity":None}]}
    db = SimpleNamespace(scalars=AsyncMock(return_value=SimpleNamespace(all=lambda:[document(owner=2),
        document(capture=at-timedelta(days=1)),document()])))
    result = await add_current_shadow(db, 1, "india", snapshot, projection)
    assert result["rows"][0]["shadow_proposals"]["input_revision"] == 17
    from app.domains.portfolio_events.protective_setups import CARDS
    assert result["shadow_coverage"] == {"exact_matches":1,"evidence_gaps":3,"total_rows":4}
    for row in result["rows"][1:]:
        gap = row["shadow_proposals"]
        assert gap["projection_only"] and gap["receipt_id"] is None and gap["source_receipt_id"] == 17
        assert set(gap["proposals"]) == set(CARDS)
        for proposal in gap["proposals"].values():
            assert proposal["identity"] == row["identity"] and proposal["listing"] == row["listing"]
            assert proposal["status"] == "Unverified" and proposal["support"] is None and proposal["proposed_stop"] is None
    assert "NSE:ABC" in result["rows"][2]["shadow_proposals"]["reason"]


@pytest.mark.asyncio
async def test_manual_shadow_receipt_is_idempotent_and_never_mutates_input(monkeypatch):
    from app.domains.portfolio_events import exit_read
    from app.domains.scorecards import protective_shadow, storage
    from app.domains.scorecards import protective_recovery
    monkeypatch.setattr(protective_recovery, "latest", AsyncMock(return_value=None))

    snapshot = SimpleNamespace(id=42, holdings=[], holdings_count=0)
    parent = SimpleNamespace(id=12)
    doc = SimpleNamespace(id=15, workflow_id=12)
    manifest = {"market":"india","stocks":[{"listing":"NSE:A","isin":"INABCDEFGHI1"}]}
    original = {"market":"india","stocks":[{"listing":"NSE:A","isin":"INABCDEFGHI1"}]}
    db = SimpleNamespace(scalar=AsyncMock(side_effect=[snapshot,parent,snapshot,parent]), commit=AsyncMock())
    monkeypatch.setattr(exit_read, "matching_current_manifest", AsyncMock(return_value=(doc,manifest)))
    from app.domains.portfolio_events.protective_research import VERSION as research_version
    from app.domains.portfolio_events.protective_setups import VERSION as base_version
    ledger = {}
    async def append(db, workflow_id, kind, key, payload, *, revision_id):
        row = SimpleNamespace(id=17 if key == base_version else 18, data=payload)
        ledger[key] = row
        return row
    async def by_key(db, kind, key, **kwargs):
        return ledger.get(key)
    monkeypatch.setattr(storage, "by_key", AsyncMock(side_effect=by_key))
    monkeypatch.setattr(storage, "append", AsyncMock(side_effect=append))
    monkeypatch.setattr(protective_shadow, "freeze_shadow", AsyncMock(return_value=[{"listing":"NSE:A","protective_setup_proposals":{"active_level":None}}]))
    monkeypatch.setattr(exit_read, "saved_roster", AsyncMock(return_value=([],[],[])))
    monkeypatch.setattr(exit_read, "capture_key", lambda *args: "fixture")
    snapshot.captured_at = stamp("2026-12-10T22:00:00Z")
    first = await exit_read.build_current_shadow(db, 1, "india")
    repeat = await exit_read.build_current_shadow(db, 1, "india")
    assert first == {"receipt_id":17,"research_receipt_id":18,"revision_id":15,"reused":False}
    assert repeat == {"receipt_id":17,"research_receipt_id":18,"revision_id":15,"reused":True}
    assert manifest == original
    assert storage.append.await_count == 2
    assert ledger[research_version].data["capture_key"] == "fixture"
    assert ledger[research_version].data["coverage"]["total_rows"] == 0
    protective_shadow.freeze_shadow.assert_awaited_once()
    db.commit.assert_awaited_once()
