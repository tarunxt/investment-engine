"""Offline relay, correlation, and receipt integration checks in both markets."""

from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

from fastapi import FastAPI
import httpx
from pydantic import SecretStr
import pytest
from sqlalchemy import func, select

from app.core.recovery import RecoveryMiddleware, recovery_http_allowed, recovery_tasks
from app.domains.auth.models import User
from app.domains.portfolio_events import exit_read, native_threat as relay, native_threat_read
from app.domains.portfolio_events import native_threat_router as routes, native_threat_tasks
from app.domains.portfolio_events.native_threat_evidence import SCORE_VERSION, Assessment, evaluate_row
from app.domains.portfolio_events.native_threat_model import NativeThreatRequest as Request
from app.domains.portfolio_events.native_threat_proof import ATTEMPT_HEADER, HEADER, receipt_path, worker_digest
from app.domains.portfolio_events.native_threat_read import add_native_assessment, stage3_status
from app.domains.portfolio_events.native_threat_tasks import TASK, wake_message
from app.domains.portfolio_events.risk_models import PortfolioRiskSnapshot
from app.domains.scorecards import router as scorecards, storage
from app.domains.scorecards.pair_delivery import relay_native_threat
from app.infrastructure.database.base import Base
from test_auto_rebalance_audit_durability import audit_db, anyio_backend  # noqa: F401

NOW = datetime(2026, 12, 25, 9, 32, tzinfo=UTC)
ISIN = "INE000A01012"
US_IDENTITY = 'us:["ABC-verified","XNAS","Common"]'
SECRET = "offline-native-relay-credential-fixture-only"
SCHEDULER = "Verified scheduled task fixture"


class Clock(datetime):
    @classmethod
    def now(cls, zone):
        return NOW.astimezone(zone)


@pytest.fixture
async def native(audit_db, monkeypatch):
    monkeypatch.setenv("CREDX_RECOVERY_MODE", "0")
    monkeypatch.setattr(relay, "datetime", Clock)
    monkeypatch.setattr(relay, "NEW_REQUEST_VERSION", SCORE_VERSION)
    monkeypatch.setattr(routes, "datetime", Clock)
    monkeypatch.setattr(native_threat_read, "datetime", Clock)
    monkeypatch.setattr(relay.settings, "native_threat_enabled", True)
    monkeypatch.setattr(relay.settings, "native_threat_recovery_enabled", False)
    monkeypatch.setattr(relay.settings, "native_threat_github_receipts_enabled", False)
    monkeypatch.setattr(relay.settings, "native_threat_owner_id", 7)
    monkeypatch.setattr(relay.settings, "native_threat_relay_secret", SecretStr(SECRET))
    monkeypatch.setattr(relay.settings, "smtp_from_email", "owner@example.test")
    monkeypatch.setattr(relay.settings, "smtp_host", "mail.example.test")
    monkeypatch.setattr(relay.settings, "bullpen_stage1_completion_recipient", "task@example.test")
    monkeypatch.setattr(native_threat_tasks.dispatch, "apply_async", Mock())
    monkeypatch.setattr(exit_read, "read_verified_listings", lambda _: {"listings": [{
        "instrument": "NASDAQ:ABC", "symbol": "ABC", "security_id": "ABC-verified",
        "listing_mic": "XNAS", "share_class": "Common",
    }]})
    monkeypatch.setattr("app.domains.scorecards.tasks.warm_rebalance_sources.delay", lambda *_: None)
    models = [Request, PortfolioRiskSnapshot, *relay.CAPTURE_MODELS.values()]
    async with audit_db.engine.begin() as conn:
        await conn.run_sync(lambda db: Base.metadata.create_all(db, tables=[model.__table__ for model in models]))
    captures = {}
    async with audit_db.sessions() as db:
        user = await db.get(User, 7)
        user.is_verified = True
        for market, model in relay.CAPTURE_MODELS.items():
            india = market == "india"
            holdings = [{"exchange": "NSE", "tradingsymbol": "ABC", "isin": ISIN, "quantity": 1}] if india else [
                {"symbol": "NASDAQ:ABC", "quantity": 1},
            ]
            capture = model(user_id=7, captured_at=NOW - timedelta(hours=1), snapshot_date=NOW.date(),
                            holdings=holdings, holdings_count=1, **({} if india else {"raw_text": "fixture"}))
            db.add(capture)
            await db.flush()
            captures[market] = capture
        db.add(storage.Workflow(user_id=7, portfolio="indmoney_us", sequence=42, label="US fixture", status="failed"))
        await db.commit()
    app = FastAPI()
    app.add_middleware(RecoveryMiddleware)
    app.include_router(routes.router)

    async def db_dependency():
        async with audit_db.sessions() as db:
            yield db

    app.dependency_overrides[routes.get_async_db] = db_dependency
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://credx.test",
                                 headers={"Authorization": f"Bearer {SECRET}"}) as client:
        yield audit_db.sessions, captures, client


def publication(packet, rows=()):
    body = {key: packet[key] for key in ("market", "revision_id", "lease", "roster_digest")}
    return {**body, "score_version": SCORE_VERSION, "rows": list(rows)}


def submitted(packet, *, recommendation="Urgent Exit Review", source=None):
    row = packet["rows"][0]
    return {**{key: row[key] for key in ("row_id", "listing", "identity")}, "recommendation": recommendation,
            "likelihood": 4, "impact": 4, "confidence": "medium", "sources": [source] if source else [],
            "analysis": "Review the verified disclosure for implications over the next two sessions."}


def test_single_ist_schedule_and_recovery_boundary(monkeypatch):
    midnight = datetime(2026, 12, 24, 18, 30, tzinfo=UTC)
    assert [relay.periodic_slot(midnight + timedelta(hours=hour, minutes=6)).astimezone(relay.INDIA).hour
            for hour in range(0, 24, 3)] == list(range(0, 24, 3))
    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    monkeypatch.setattr(relay.settings, "native_threat_recovery_enabled", False)
    assert "containment" in relay.admission(7)
    assert not recovery_http_allowed("POST", "/portfolio-threat-relay/claim")
    assert not recovery_http_allowed("POST", "/portfolio-threat-relay/requests/example/ready")
    assert TASK not in recovery_tasks()
    assert recovery_http_allowed("GET", "/portfolio-exit-scans/us")


def approve_contained_native(monkeypatch):
    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    monkeypatch.setattr(relay.settings, "native_threat_recovery_enabled", True)
    monkeypatch.setattr(relay.settings, "native_threat_scheduler_identity", SCHEDULER)


@pytest.mark.parametrize("approved", [False, True])
def test_cold_recovery_worker_loads_native_dispatch_only_when_approved(approved):
    # Importing the task in pytest would hide a missing worker loader entry.
    result = subprocess.run(
        [
            sys.executable, "-c", """
import sys
from app.core.recovery import ANALYSIS_QUEUE, NATIVE_THREAT_TASK
from app.infrastructure.messaging.celery_app import celery

approved = sys.argv[1] == "true"
celery.loader.import_default_modules()
assert (NATIVE_THREAT_TASK in celery.tasks) == approved
assert celery.conf.task_routes.get(NATIVE_THREAT_TASK) == ({"queue": ANALYSIS_QUEUE} if approved else None)
assert not celery.conf.beat_schedule
""", str(approved).lower(),
        ],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "CREDX_RECOVERY_MODE": "1", "NATIVE_THREAT_ENABLED": "true",
             "NATIVE_THREAT_RECOVERY_ENABLED": str(approved).lower()},
        capture_output=True, text=True, timeout=45,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.anyio
async def test_containment_adds_only_verified_native_work(native, monkeypatch):
    _, _, client = native
    prior_tasks = recovery_tasks()
    approve_contained_native(monkeypatch)
    assert recovery_tasks() == prior_tasks | {TASK}
    prefix = "/portfolio-threat-relay/requests/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    assert recovery_http_allowed("POST", "/portfolio-threat-relay/claim")
    assert recovery_http_allowed("POST", f"{prefix}/ready")
    assert recovery_http_allowed("POST", f"{prefix}/publish")
    assert recovery_http_allowed("GET", f"{prefix}/receipt")
    assert not recovery_http_allowed("GET", f"{prefix}/publish")
    assert not recovery_http_allowed("POST", f"{prefix}/receipt")
    assert not recovery_http_allowed("POST", "/portfolio-threat-relay/requests/other/publish")
    assert not recovery_http_allowed("POST", "/zerodha/orders")
    assert not recovery_http_allowed("POST", "/polymarket/orders")
    response = await client.post("/portfolio-threat-relay/claim", json={"trigger": "periodic"},
                                 headers={"Authorization": "Bearer invalid"})
    assert response.status_code == 401
    app = Mock()
    relay_native_threat(app)
    app.send_task.assert_called_once_with(TASK, expires=25, retry=False)
    app.reset_mock()
    monkeypatch.setattr(relay.settings, "native_threat_scheduler_identity", None)
    relay_native_threat(app)
    app.send_task.assert_not_called()
    response = await client.post("/portfolio-threat-relay/claim", json={"trigger": "periodic"})
    assert response.status_code == 503 and "identity" in response.json()["detail"]


@pytest.mark.anyio
async def test_repository_worker_proof_is_private_to_one_dispatched_request(native, monkeypatch):
    sessions, _, client = native
    approve_contained_native(monkeypatch)
    monkeypatch.setattr(relay.settings, "native_threat_github_receipts_enabled", True)
    monkeypatch.setattr(relay.settings, "native_threat_relay_secret", None)
    async with sessions() as db:
        await relay.enqueue_periodic(db, 7, NOW)
        await db.commit()
        requests = (await db.scalars(select(Request).order_by(Request.market))).all()
        target, other = (UUID(request.id) for request in requests)
    token = "A" * 43
    valid = {HEADER: str(target), ATTEMPT_HEADER: "1", "Authorization": f"Bearer {token}"}
    attestation = AsyncMock(return_value=worker_digest(target, 1, token))
    monkeypatch.setattr(routes, "repository_digest", attestation)
    claim_url = "/portfolio-threat-relay/claim"
    response = await client.post(claim_url, headers=valid, json={"request_id": str(target)})
    assert response.status_code == 401
    attestation.assert_not_awaited()

    async with sessions() as db:
        row = await db.get(Request, str(target))
        row.wake_attempts = 1
        await db.commit()
    response = await client.post(claim_url, headers={**valid, "Authorization": "Bearer " + "B" * 43},
                                 json={"request_id": str(target)})
    assert response.status_code == 401
    for body in ({"request_id": str(other)}, {"trigger": "periodic"}):
        response = await client.post(claim_url, headers=valid, json=body)
        assert response.status_code == 401
    assert (await client.get(f"/portfolio-threat-relay/requests/{other}/receipt", headers=valid)).status_code == 401
    captured = await client.post(claim_url, headers=valid, json={"request_id": str(target)})
    assert captured.status_code == 200, captured.text
    entry, = captured.json()["requests"]
    assert entry["market"] == "india" and entry["request_id"] == str(target)
    response = await client.post(f"/portfolio-threat-relay/requests/{target}/publish", headers=valid,
                                 json=publication(entry))
    assert response.status_code == 200
    receipt = await client.get(f"/portfolio-threat-relay/requests/{target}/receipt", headers=valid)
    assert receipt.json() == response.json()
    assert receipt.json()["external_model_spend_paise"] == 0
    assert str(target) not in receipt_path(target, 1)
    assert token not in worker_digest(target, 1, token)
    assert receipt_path(target, 1) != receipt_path(target, 2)
    assert worker_digest(target, 1, token) != worker_digest(target, 2, token)
    async with sessions() as db:
        row = await db.get(Request, str(target))
        row.wake_attempts = 2
        await db.commit()
    assert (await client.get(f"/portfolio-threat-relay/requests/{target}/receipt", headers=valid)).status_code == 401


def test_worker_cli_prepares_only_an_opaque_proof_in_output(tmp_path):
    request_id = UUID("ef42ab60-be4e-4115-92dc-0af49b3c780a")
    script = Path(__file__).resolve().parents[2] / "scripts" / "native-threat-relay.py"
    work = tmp_path / "private"
    cmd = [sys.executable, str(script), "prepare", str(request_id), "--attempt", "1", "--work", str(work)]
    prepared = subprocess.check_output(cmd, text=True)
    assert prepared == subprocess.check_output(cmd, text=True)
    state = work / f"{request_id}-1.json"
    worker_token = json.loads(state.read_text())["token"]
    assert state.stat().st_mode & 0o077 == 0
    assert str(request_id) not in prepared
    assert worker_token not in prepared
    assert json.loads(prepared)["digest"] == worker_digest(request_id, 1, worker_token)


@pytest.mark.parametrize(("market", "listing", "identity", "host"), [
    ("india", "NSE:ABC", ISIN, "www.nseindia.com"),
    ("us", "NASDAQ:ABC", US_IDENTITY, "www.sec.gov"),
])
def test_critical_review_preserves_the_archived_citation_with_a_conflicting_report(
    market, listing, identity, host,
):
    row = {"row_id": "1", "listing": listing, "identity": identity, "held": True}
    url = f"https://{host}/fixture/suspension"
    published_at = NOW - timedelta(hours=1)
    received_at = published_at + timedelta(minutes=1)
    notice = {"source_url": url, "reason": "Suspension of trading in the fixture issuer.",
              "published_at": published_at.isoformat(), "received_at": received_at.isoformat()}
    report = Assessment.model_validate(submitted({"rows": [row]}, source={
        "url": url, "published_at": (published_at + timedelta(minutes=5)).isoformat(),
        "checked_at": NOW.isoformat(), "fact": "The task supplied an inconsistent notice timestamp.",
    }))

    result = evaluate_row(row, report, market=market, cutoff=NOW, now=NOW, archived={url: notice})

    assert result["recommendation"] == "Urgent Exit Review"
    assert result["score"] is None
    assert result["alert"]["source_url"] == url
    assert result["sources"] == [{
        "url": url, "fact": notice["reason"], "published_at": notice["published_at"],
        "checked_at": notice["received_at"], "primary": True, "archive_match": True,
    }]


@pytest.mark.parametrize(("market", "listing", "identity", "host"), [
    ("india", "NSE:ABC", ISIN, "www.nseindia.com"),
    ("us", "NASDAQ:ABC", US_IDENTITY, "www.sec.gov"),
])
def test_duplicate_source_does_not_inherit_another_publication_timestamp_match(
    market, listing, identity, host,
):
    row = {"row_id": "1", "listing": listing, "identity": identity, "held": True}
    url = f"https://{host}/fixture/outlook"
    published_at = NOW - timedelta(hours=1)
    notice = {"reason": "Outlook reduction for the fixture issuer.", "published_at": published_at.isoformat()}
    source = {"url": url, "checked_at": NOW.isoformat(), "fact": notice["reason"],
              "published_at": published_at.isoformat()}
    report = submitted({"rows": [row]}, recommendation="Monitor", source=source)
    report["sources"].append({**source, "published_at": (published_at + timedelta(minutes=5)).isoformat()})

    result = evaluate_row(row, Assessment.model_validate(report), market=market, cutoff=NOW, now=NOW,
                          archived={url: notice})

    assert result["score"] == 64
    assert [source["archive_match"] for source in result["sources"]] == [True, False]


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
@pytest.mark.parametrize("contained", [False, True])
async def test_accepting_stage2_creates_claim_at_merge_before_any_scorecard(native, monkeypatch, portfolio, contained):
    if contained:
        approve_contained_native(monkeypatch)
    sessions, captures, client = native
    market = relay.MARKETS[portfolio]
    capture = captures[market]
    manifest = {"owner_id": 7, "portfolio": portfolio, "market": market, "sequence": 42, "snapshot_id": capture.id,
                "snapshot_selection": "latest",
                "snapshot_at": capture.captured_at.isoformat(), "as_of": NOW.isoformat(), "swing_job_ids": [],
                "stocks": [{"listing": "NSE:ABC" if market == "india" else "NASDAQ:ABC", "origin": "holding",
                            "isin": ISIN, "identity": US_IDENTITY}],
                "unresolved": [{"origin": "contender", "reason": "Share class unavailable"}]}
    monkeypatch.setattr(scorecards, "publish_manifest", AsyncMock(return_value=manifest))
    monkeypatch.setattr("app.domains.scorecards.rebalance_identity.merge_dual_venues", AsyncMock(return_value=manifest))
    monkeypatch.setattr("app.domains.scorecards.screener_parameters.initialize", AsyncMock())
    async with sessions() as db:
        workflow = await db.scalar(select(storage.Workflow).where(storage.Workflow.portfolio == portfolio))
        workflow.status = "running"
        await db.commit()
        body = scorecards.Publication(sequence=42, request_key="workflow-42", swing_job_ids=[], include_run_parameters=True)
        record = await scorecards.publish(portfolio, body, db, SimpleNamespace(id=7))
        assert (await scorecards.publish(portfolio, body, db, SimpleNamespace(id=7)))["id"] == record["id"]
        assert await db.scalar(select(func.count()).select_from(Request)) == 1
        assert not await db.scalar(select(storage.Stage.id).where(storage.of_kind("attempt")))
        queued = await stage3_status(db, 7, market, 42)
        assert queued["status"] == "queued" and queued["revision_id"] == record["id"] and queued["expected"] == 2
        assert queued["holdings_expected"] == 1 and queued["holdings_quality"] is None
        assert (await stage3_status(db, 8, market, 42))["status"] == "blocked"
        # Request creation and all read projections share the fixture clock.
        # Advancing it must still expose actual expiry instead of weakening
        # the runtime gate to make a time-dependent fixture pass.
        class ExpiredClock(datetime):
            @classmethod
            def now(cls, zone):
                return (NOW + relay.REQUEST_TIME + timedelta(seconds=1)).astimezone(zone)

        with monkeypatch.context() as advanced:
            advanced.setattr(native_threat_read, "datetime", ExpiredClock)
            expired = await stage3_status(db, 7, market, 42)
            assert expired["status"] == "failed"
            assert expired["detail"] == "The native task did not publish before the request expired."
        assert (await stage3_status(db, 7, market, 42))["status"] == "queued"
    request_id = queued["request_id"]
    message = wake_message(request_id, 1, "task@example.test")
    assert message.get_content().splitlines() == ["Cred-X native Threat Analysis wake-up", f"Request-ID: {request_id}"]
    request = {"trigger": "stage2", "request_id": request_id}
    denied = await client.post("/portfolio-threat-relay/claim", json=request, headers={"Authorization": "Bearer wrong"})
    assert denied.status_code == 401
    claimed = await client.post("/portfolio-threat-relay/claim", json=request)
    assert claimed.status_code == 200, claimed.text
    packet = claimed.json()["requests"][0]
    assert packet["status"] == "running" and packet["market"] == market
    assert "lease" not in (await client.post("/portfolio-threat-relay/claim", json=request)).json()["requests"][0]
    publish = f"/portfolio-threat-relay/requests/{request_id}/publish"
    unsigned = publication(packet, [submitted(packet)])
    scope = {key: unsigned[key] for key in ("lease", "market", "revision_id", "roster_digest")}
    from app.domains.portfolio_events import native_threat_collection
    checkpoint = {"1": {"indices": [], "gap": "No verified index in this fixture", "digest": "b" * 64}}
    collector = AsyncMock(return_value=checkpoint)
    monkeypatch.setattr(native_threat_collection, "collect", collector)
    for _ in range(2):
        checked = await client.post(publish.removesuffix("publish") + "ready", json={**scope, "collect_rows": ["1"]})
        assert checked.status_code == 200 and checked.json()["evidence"] == checkpoint
    collector.assert_awaited_once()
    prepared = await client.post(publish.removesuffix("publish") + "ready", json=scope)
    assert prepared.status_code == 200 and prepared.json()["status"] == "awaiting_publication"
    assert prepared.json()["published_at"] is None and prepared.json()["holdings_quality"] is None
    assert "lease" not in (await client.post("/portfolio-threat-relay/claim", json=request)).json()["requests"][0]
    assert (await client.post(publish, json={**unsigned, "roster_digest": "0" * 64})).status_code == 409
    assert (await client.post(publish, json={**unsigned, "rows": [submitted(packet)] * 2})).status_code == 422
    accepted = await client.post(publish, json=unsigned)
    assert accepted.status_code == 200, accepted.text
    receipt = accepted.json()
    assert receipt["status"] == "unverified" and receipt["assessed"] == 0 and receipt["published_at"]
    assert receipt["holdings_expected"] == 1
    assert receipt["holdings_quality"] == {"complete": 0, "provisional": 0, "unassessed": 1}
    assert receipt["scheduler_identity"] == (SCHEDULER if contained else None)
    independent = await client.get(publish.removesuffix("publish") + "receipt")
    assert receipt == independent.json() == (await client.post(publish, json=unsigned)).json()
    async with sessions() as db:
        saved = await db.get(Request, request_id)
        assert len(saved.result["rows"]) == 2
        assert all(row["score"] is None and not row.get("alert") for row in saved.result["rows"])
        summary = await stage3_status(db, 7, market, 42)
        details = await stage3_status(db, 7, market, 42, include_rows=True)
        assert "rows" not in summary and details["rows"] == saved.result["rows"]
        assert "rows" not in await stage3_status(db, 8, market, 42, include_rows=True)
        assert saved.result["evidence_packet"] == checkpoint
        original_digest = saved.result_digest
        corrected_id = await relay.enqueue_evidence_replay(db, request_id, NOW + timedelta(seconds=1))
        assert corrected_id != request_id
        assert await relay.enqueue_evidence_replay(db, request_id, NOW + timedelta(seconds=1)) == corrected_id
        await db.commit()
        corrected = await db.get(Request, corrected_id)
        assert corrected.roster_digest == saved.roster_digest and corrected.requested_at == saved.requested_at
        assert saved.result_digest == original_digest and saved.published_at is not None
        assert (await stage3_status(db, 7, market, 42))["request_id"] == corrected_id
        assert (await stage3_status(db, 7, market, 42, request_id=request_id))["result_digest"] == original_digest
        current_capture = await relay.load_capture(db, 7, market)
        replacement = relay.CAPTURE_MODELS[market](
            user_id=7, captured_at=NOW + timedelta(days=1), snapshot_date=(NOW + timedelta(days=1)).date(),
            holdings=current_capture.holdings, holdings_count=current_capture.holdings_count,
            **({} if market == "india" else {"raw_text": "replacement offline fixture"}),
        )
        db.add(replacement)
        await db.commit()
        with pytest.raises(ValueError, match="superseded"):
            await relay.enqueue_evidence_replay(db, request_id, NOW + timedelta(days=1, seconds=2))
        assert (await db.get(Request, request_id)).result_digest == original_digest


@pytest.mark.anyio
async def test_periodic_uses_saved_holdings_on_closed_day_with_no_stage2_and_fences_capture(native):
    sessions, captures, client = native
    claim = await client.post("/portfolio-threat-relay/claim", json={"trigger": "periodic", "scheduled_for": "2026-12-25T15:00:00+05:30"})
    assert claim.status_code == 200, claim.text
    packets = {row["market"]: row for row in claim.json()["requests"]}
    assert set(packets) == {"india", "us"}
    assert all(packet["revision_id"] is None and packet["expected"] == 1 for packet in packets.values())
    async with sessions() as db:
        request = await db.get(Request, packets["india"]["request_id"])
        request.lease_until = NOW - timedelta(seconds=1)
        await db.commit()
    renewed = (await client.post("/portfolio-threat-relay/claim", json={"trigger": "periodic"})).json()["requests"][0]
    assert renewed["attempts"] == 2 and renewed["lease"] != packets["india"]["lease"]
    old_url = f"/portfolio-threat-relay/requests/{renewed['request_id']}/publish"
    assert (await client.post(old_url, json=publication(packets["india"]))).status_code == 409
    async with sessions() as db:
        india = await db.get(relay.CAPTURE_MODELS["india"], captures["india"].id)
        india.holdings = [{**india.holdings[0], "quantity": 2}]
        await db.commit()
    assert (await client.post(old_url, json=publication(renewed))).status_code == 409
    assert (await client.get(old_url.removesuffix("publish") + "receipt")).json()["status"] == "superseded"
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(Request)) == 2


@pytest.mark.anyio
async def test_partial_coverage_and_private_alert_uses_exact_archived_primary_notice(native):
    sessions, captures, client = native
    india = captures["india"]
    due = NOW - timedelta(minutes=30)
    url = "https://www.nseindia.com/companies/abc/announcement.pdf"
    notice = {"listing": "NSE:ABC", "reason": "Suspension of trading in ABC", "source_url": url,
              "published_at": due.isoformat(), "received_at": (due + timedelta(minutes=1)).isoformat()}
    async with sessions() as db:
        db.add(PortfolioRiskSnapshot(user_id=7, market="india", capture_key=india.snapshot_date.isoformat(),
               captured_at=india.captured_at, cutoff=due + timedelta(minutes=2), session_date=due.date(),
               slot="test-preopen", kind="preopen", version="test-primary",
               payload={"holdings": [{"listing": "NSE:ABC", "identity": ISIN}], "overnight": [notice]}))
        india = await db.get(relay.CAPTURE_MODELS["india"], india.id)
        india.holdings = [*india.holdings, {"exchange": "NSE", "tradingsymbol": "UNKNOWN", "quantity": 2}]
        india.holdings_count = 2
        await db.commit()
    packet = (await client.post("/portfolio-threat-relay/claim", json={"trigger": "periodic"})).json()["requests"][0]
    url = f"/portfolio-threat-relay/requests/{packet['request_id']}/publish"
    response = await client.post(url, json=publication(packet))
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "partial" and response.json()["assessed"] == 1
    assert response.json()["holdings_quality"] == {"complete": 0, "provisional": 1, "unassessed": 1}
    async with sessions() as db:
        saved = await db.get(Request, packet["request_id"])
        assert [row["recommendation"] for row in saved.result["rows"]] == ["Urgent Exit Review", "Unverified"]
        assert saved.result["rows"][0]["score"] is None
        projection = {"threat": {}, "capture_valid": True, "rows": [{"listing": "NSE:ABC", "identity": ISIN}]}
        view = await add_native_assessment(db, 7, "india", india, projection)
        assert view["rows"][0]["risk_exit_status"] == "Urgent Exit Review"
        assert view["native_threat_alerts"][0]["id"] == view["rows"][0]["native_threat_alert"]["id"]


@pytest.mark.anyio
@pytest.mark.parametrize("contained", [False, True])
async def test_periodic_mail_uses_one_authorized_relay_and_publication_accounts_for_each_market(native, monkeypatch, contained):
    sessions, _, client = native
    if contained:
        approve_contained_native(monkeypatch)
    delivered = []
    monkeypatch.setattr(native_threat_tasks, "datetime", Clock)
    monkeypatch.setattr(relay.settings, "native_threat_scheduler_identity", SCHEDULER)

    def send(message, **_settings):
        delivered.append(message.get_content().splitlines()[1].removeprefix("Request-ID: "))
        return SimpleNamespace(state="Accepted")

    monkeypatch.setattr(native_threat_tasks, "send_private_smtp", send)
    async with sessions() as db:
        await relay.enqueue_periodic(db, 7, NOW)
        await relay.enqueue_periodic(db, 7, NOW)
        await db.commit()

    for _ in range(3):
        await native_threat_tasks.dispatch_once(7, sessions=sessions)
    assert len(set(delivered)) == len(delivered) == 2

    async def archived(_db, request):
        listing, identity = [(row["listing"], row["identity"]) for row in request.roster][0]
        host = "www.nseindia.com" if request.market == "india" else "www.sec.gov"
        url = f"https://{host}/fictional-fixture/notice"
        due = (NOW - timedelta(hours=1)).isoformat()
        return {(listing, identity): {url: {"reason": "Illustrative forecast reduction for an offline fixture.",
                                               "source_url": url, "published_at": due, "received_at": due}}}

    monkeypatch.setattr(relay, "archived_evidence", archived)
    markets = set()
    for request_id in delivered:
        pickup = await client.post("/portfolio-threat-relay/claim", json={"request_id": request_id})
        assert pickup.status_code == 200
        packet = pickup.json()["requests"][0]
        markets.add(packet["market"])
        notice = packet["rows"][0]["saved_primary_evidence"][0]
        row = submitted(packet, recommendation="Monitor", source={
            "fact": notice["reason"], "url": notice["source_url"], "published_at": notice["published_at"],
            "checked_at": NOW.isoformat(),
        })
        publish = f"/portfolio-threat-relay/requests/{request_id}/publish"
        result = await client.post(publish, json=publication(packet, [row]))
        assert result.status_code == 200
        # A verified individual event can retain its score without claiming
        # full-window evidence coverage across the missing review channels.
        assert result.json()["status"] == "partial"
        assert result.json()["holdings_quality"] == {"complete": 0, "provisional": 1, "unassessed": 0}
        assert result.json()["scheduler_identity"] == relay.settings.native_threat_scheduler_identity
        assert result.json() == (await client.get(publish.removesuffix("publish") + "receipt")).json()
    assert markets == {"india", "us"}


@pytest.mark.anyio
async def test_missing_and_reported_failure_have_distinct_receipts(native, monkeypatch):
    _, _, client = native
    monkeypatch.setattr(relay.settings, "native_threat_scheduler_identity", SCHEDULER)
    response = await client.post("/portfolio-threat-relay/claim", json={"trigger": "periodic"})
    india, us = response.json()["requests"]
    india_route = f"/portfolio-threat-relay/requests/{india['request_id']}"
    failed = await client.post(india_route + "/publish", json={**publication(india), "failure": "plan_limit"})
    assert failed.json()["status"] == "failed" and failed.json()["published_at"] and "usage limits" in failed.json()["detail"]
    assert failed.json()["scheduler_identity"] == SCHEDULER

    class LateClock(datetime):
        @classmethod
        def now(cls, zone):
            return (NOW + timedelta(hours=2)).astimezone(zone)

    monkeypatch.setattr(routes, "datetime", LateClock)
    us_route = f"/portfolio-threat-relay/requests/{us['request_id']}"
    missing = (await client.get(us_route + "/receipt")).json()
    assert missing["status"] == "failed" and missing["published_at"] is None and missing["holdings_quality"] is None
    assert missing["scheduler_identity"] is None
    assert (await client.post(us_route + "/publish", json=publication(us))).status_code == 409



@pytest.mark.parametrize("market, listing, identity, channels", [
    ("india", "NSE:ABC", ISIN, ("NSE", "BSE")),
    ("us", "NASDAQ:ABC", US_IDENTITY, ("SEC EDGAR",)),
])
def test_native_evidence_receipt_allows_bounded_no_signal_and_keeps_partial_unknown(market, listing, identity, channels):
    from app.domains.portfolio_events.native_threat_collection import digest

    row = {"row_id": "1", "listing": listing, "identity": identity, "held": True}
    indices = [{"listing": listing, "identity": identity, "channel": channel,
                "window_start": (NOW - timedelta(days=7)).isoformat(), "window_end": NOW.isoformat(),
                "checked_at": NOW.isoformat(), "response_sha256": "a" * 64,
                "complete": True, "documents_complete": True, "records": []} for channel in channels]
    packet = {"indices": indices, "gap": None}
    packet["digest"] = digest(packet)
    data = submitted({"rows": [row]}, recommendation="No Exit Signal")
    data.update(impact=0, coverage_digest=packet["digest"], reviewed_channels=["issuer_ir", "regulators", "independent_news"])
    report = Assessment.model_validate(data)
    complete = evaluate_row(row, report, market=market, cutoff=NOW, now=NOW, archived={}, evidence=packet)
    assert complete["quality"] == "complete" and complete["score"] == 0
    assert complete["recommendation"] == "No Exit Signal" and "alert" not in complete
    partial = {**packet, "indices": [{**index, "complete": False} for index in indices]}
    result = evaluate_row(row, report, market=market, cutoff=NOW, now=NOW, archived={}, evidence=partial)
    assert result["quality"] == "provisional" and result["score"] is None
    assert result["analysis"].startswith("Partial official index coverage")
    for overrides, phrase in [
        ({"reviewed_channels": ["issuer_ir"]}, "Independent review not declared for: independent_news, regulators"),
        ({"likelihood": None, "impact": None, "confidence": None}, "Explicit zero impact not supported or submitted"),
        ({"recommendation": "Monitor"}, "Native recommendation does not establish No Exit Signal"),
    ]:
        incomplete = Assessment.model_validate({**data, **overrides})
        disposition = evaluate_row(row, incomplete, market=market, cutoff=NOW, now=NOW, archived={}, evidence=packet)
        assert disposition["quality"] == "provisional" and disposition["score"] is None
        assert "alert" not in disposition and disposition["analysis"].startswith("Bounded official indices and documents verified")
        assert phrase in disposition["analysis"]
    missing = evaluate_row(row, report, market=market, cutoff=NOW, now=NOW, archived={})
    assert missing["recommendation"] == "Unverified" and missing["score"] is None
    stale = {**packet, "indices": [{**index, "checked_at": (NOW - timedelta(days=1)).isoformat()} for index in indices]}
    assert evaluate_row(row, report, market=market, cutoff=NOW, now=NOW, archived={}, evidence=stale)["score"] is None


@pytest.mark.parametrize("market, listing, identity, channels, url", [
    ("india", "NSE:ABC", ISIN, ("NSE", "BSE"), "https://nsearchives.nseindia.in/corporate/fixture.pdf"),
    ("us", "NASDAQ:ABC", US_IDENTITY, ("SEC EDGAR",), "https://www.sec.gov/Archives/edgar/data/123/fixture.htm"),
])
def test_native_unassessed_matched_filings_explain_actual_assessment_gap(market, listing, identity, channels, url):
    from app.domains.portfolio_events.native_threat_evidence import evaluate

    row = {"row_id": "1", "listing": listing, "identity": identity, "held": True}
    at = (NOW - timedelta(hours=1)).isoformat()
    citation = {"url": url, "published_at": at, "checked_at": NOW.isoformat(),
                "fact": "Routine ownership disclosure, with no verified exit event."}
    record = {"listing": listing, "identity": identity, "source_url": url, "published_at": at,
              "received_at": NOW.isoformat(), "reason": citation["fact"], "document_sha256": "b" * 64}
    indices = [{"listing": listing, "identity": identity, "channel": channel,
                "window_start": (NOW - timedelta(days=7)).isoformat(), "window_end": NOW.isoformat(),
                "checked_at": NOW.isoformat(), "response_sha256": "a" * 64,
                "complete": True, "documents_complete": True, "records": [record] if i == 0 else []}
               for i, channel in enumerate(channels)]
    packet = {"digest": "c" * 64, "indices": indices}
    data = submitted({"rows": [row]}, recommendation="Monitor", source=citation)
    data.update(coverage_digest=packet["digest"], likelihood=None, impact=None, confidence=None,
                reviewed_channels=["issuer_ir"])
    cases = [
        (data, packet, True, "Bounded official indices and documents verified",
         ["Assessment confidence not submitted", "Assessment likelihood not submitted",
          "Assessment impact not submitted", "Independent review not declared for: independent_news, regulators"]),
        (dict(data, coverage_digest=None), packet, True, "Bounded official indices and documents verified",
         ["Coverage digest missing or mismatched"]),
        (dict(data, sources=[], coverage_digest=None), packet, False, "Bounded official indices and documents verified",
         ["No submitted citation matched a retained primary publication", "Coverage digest missing or mismatched"]),
        (dict(data, sources=[], coverage_digest=None), {**packet, "indices": [{**i, "records": []} for i in indices]},
         False, "Bounded official indices and documents verified",
         ["Bounded official indices contain no in-window documents to cite", "Coverage digest missing or mismatched"]),
        (data, {**packet, "indices": [{**i, "complete": False} for i in indices]}, True,
         "Matched primary publications retained", ["Assessment impact not submitted"]),
        (dict(data, recommendation="No Exit Signal", impact=0, confidence="medium", likelihood=1,
              coverage_digest=None), packet, True, "Bounded official indices and documents verified",
         ["Coverage digest missing or mismatched"]),
        (dict(data, sources=[]), {}, False, "No matching primary publication", ["Assessment impact not submitted"]),
    ]
    for submission, coverage, matched, prefix, reasons in cases:
        report = SimpleNamespace(rows=[Assessment.model_validate(submission)], market=market, failure=None)
        status, receipt = evaluate([row], report, cutoff=NOW, now=NOW, archived={}, evidence={"1": coverage})
        saved = receipt["rows"][0]
        assert status == "unverified" and saved["quality"] == "unassessed"
        assert saved["recommendation"] == "Unverified" and saved["score"] is None and "alert" not in saved
        assert any(s.get("archive_match") for s in saved["sources"]) is matched
        assert saved["analysis"].startswith(prefix)
        assert all(reason in saved["analysis"] for reason in reasons)
        if matched:
            assert "No matching primary publication" not in saved["analysis"]
    # Preserve the model's explicit Unverified result and event-score path.
    explicit = evaluate_row(row, Assessment.model_validate(dict(data, recommendation="Unverified")),
                            market=market, cutoff=NOW, now=NOW, archived={}, evidence=packet)
    assert explicit["analysis"] == data["analysis"] and explicit["score"] is None
    scored = evaluate_row(row, Assessment.model_validate(dict(data, likelihood=2, impact=3, confidence="medium")),
                          market=market, cutoff=NOW, now=NOW, archived={}, evidence=packet)
    assert scored["score"] == 24 and "alert" not in scored


def test_bpcl_fixture_window_uses_broadcast_not_filename_and_keeps_context():
    from app.domains.portfolio_events.native_threat_collection import india_index

    cutoff = datetime.fromisoformat("2026-12-26T13:30:58+05:30")
    row = {"listing": "NSE:BPCL", "identity": "INE029A01011"}
    first = "https://archives.nseindia.com/corporate/BPCL26_18122026163714_stexinimationtaxscn181226sd.pdf"
    second = "https://nsearchives.nseindia.in/corporate/BPCL26_23122026100727_SEintimationpressrelease23122026sd.pdf"
    receipts = india_index(row, [
        {"symbol": "BPCL", "exchdisstime": "18-Dec-2026 16:37:59", "an_dt": "18-Dec-2026 16:37:14", "attchmntFile": first,
         "desc": "Show cause notices concerning proposed tax penalty"},
        {"symbol": "BPCL", "exchdisstime": "23-Dec-2026 10:10:47", "an_dt": "23-Dec-2026 10:07:27", "attchmntFile": second,
         "desc": "Clarification concerning the same proposed penalty"},
    ], "NSE", "BPCL", "https://www.nseindia.com/api/corporate-announcements", cutoff, cutoff)
    assert len(receipts["records"]) == len(receipts["context_records"]) == 1
    assert receipts["records"][0]["source_url"] == second
    assert receipts["records"][0]["published_at"] == "2026-12-23T10:10:47+05:30"
    assert receipts["context_records"][0]["source_url"] == first
    assert not receipts["records"][0]["critical_eligible"]


def test_bhel_date_only_never_invents_dissemination_time():
    from app.domains.portfolio_events.native_threat_collection import india_index

    row = {"listing": "NSE:BHEL", "identity": "INE257A01026"}
    index = india_index(row, [{"symbol": "BHEL", "an_dt": "2026-12-22",
                               "attchmntFile": "https://nsearchives.nseindia.com/corporate/BHEL_22122026171811_TBGfine22122026.pdf",
                               "desc": "GST demand order"}], "NSE", "BHEL",
                        "https://www.nseindia.com/api/corporate-announcements", NOW, NOW)
    assert not index["complete"] and not index["records"]


@pytest.mark.parametrize(("market", "listing", "identity", "host"), [
    ("india", "NSE:ABC", ISIN, "www.nseindia.com"),
    ("us", "NASDAQ:ABC", US_IDENTITY, "www.sec.gov"),
])
def test_index_without_document_and_discovery_context_are_not_archived_matches(market, listing, identity, host):
    row = {"row_id": "1", "listing": listing, "identity": identity, "held": True}
    url = f"https://{host}/fixture/outlook"
    at = (NOW - timedelta(hours=1)).isoformat()
    source = {"url": url, "checked_at": NOW.isoformat(), "fact": "Issuer lowered its outlook.",
              "published_at": at}
    data = submitted({"rows": [row]}, recommendation="Monitor", source=source)
    index_record = {"listing": listing, "identity": identity, "source_url": url,
                    "published_at": at, "received_at": NOW.isoformat(), "reason": source["fact"]}
    packet = {"indices": [{"listing": listing, "identity": identity, "records": [index_record]}],
              "context_records": [{**index_record, "document_sha256": "a" * 64}]}
    result = evaluate_row(row, Assessment.model_validate(data), market=market,
                          cutoff=NOW, now=NOW, archived={}, evidence=packet)
    assert result["score"] is None and result["recommendation"] == "Unverified"
    assert not result["sources"][0]["archive_match"] and result["sources"][0]["rejection"]
    assert "alert" not in result


def test_sec_index_accepts_exact_edgar_xml_path_but_rejects_traversal():
    from app.domains.portfolio_events.native_threat_collection import sec_index

    row = {"listing": "NASDAQ:ABC", "identity": 'us:["SEC:123:ABC","XNAS","ABC"]'}
    payload = {"cik": 123, "tickers": ["ABC"], "exchanges": ["Nasdaq"],
               "filings": {"recent": {"acceptanceDateTime": [
                   (NOW - timedelta(hours=1)).isoformat(), (NOW - timedelta(days=8)).isoformat()],
                   "form": ["144", "8-K"], "accessionNumber": ["0000000123-26-000001", "0000000123-26-000002"],
                   "primaryDocument": ["xsl144X01/primary_doc.xml", "ordinary.htm"]}}}
    result = sec_index(row, payload, 123, NOW, NOW)
    assert result["complete"] and len(result["records"]) == 1
    assert result["records"][0]["source_url"] == "https://www.sec.gov/Archives/edgar/data/123/000000012326000001/xsl144X01/primary_doc.xml"
    for doc in ("../primary_doc.xml", "xsl/../../secret.xml", "https://example.test/primary_doc.xml", "xsl/%2e%2e.xml"):
        payload["filings"]["recent"]["primaryDocument"][0] = doc
        result = sec_index(row, payload, 123, NOW, NOW)
        assert not result["complete"] and not result["records"]


def test_sec_identity_requires_unique_directory_and_exact_issuer_venue():
    from app.domains.portfolio_events.native_threat_collection import sec_identity_candidates, sec_identity_row

    directory = {"fields": ["cik", "ticker", "name", "exchange"], "data": [
        [123, "ABC", "Fixture ABC", "Nasdaq"], [456, "XYZ", "Fixture XYZ", "NYSE"],
        [789, "XYZ", "Other share class", "Nasdaq"]]}
    matches = sec_identity_candidates(directory, [("US", "ABC"), ("US", "XYZ"), ("NYSE", "XYZ"), ("US", "OTHER")])
    assert matches == {("US", "ABC"): ("NASDAQ", "XNAS", 123), ("NYSE", "XYZ"): ("NYSE", "XNYS", 456)}
    proof = {"directory_url": "https://www.sec.gov/files/company_tickers_exchange.json", "issuer_url": "https://data.sec.gov/submissions/CIK0000000123.json"}
    row = sec_identity_row("ABC", matches[("US", "ABC")], {"cik": 123, "tickers": ["ABC"], "exchanges": ["Nasdaq"]}, proof)
    assert row["identity"]["security_id"] == "SEC:123:ABC" and row["identity_proof"] == proof
    assert sec_identity_row("ABC", matches[("US", "ABC")], {"cik": 123, "tickers": ["ABC"], "exchanges": ["NYSE"]}, proof) is None
    assert sec_identity_row("ABC", matches[("US", "ABC")], {"cik": 124, "tickers": ["ABC"], "exchanges": ["Nasdaq"]}, proof) is None


@pytest.mark.anyio
async def test_periodic_sec_identity_preserves_proof_without_mutating_broker_registry(native, monkeypatch):
    from app.domains.portfolio_events import native_threat_collection
    from app.domains.scorecards import csv_import_identity

    sessions, captures, _ = native
    proof = {"directory_url": "https://www.sec.gov/files/company_tickers_exchange.json",
             "issuer_url": "https://data.sec.gov/submissions/CIK0000000123.json"}
    verified = {"identity": {"instrument": "NASDAQ:DEF", "symbol": "DEF", "listing_mic": "XNAS",
                             "security_id": "SEC:123:DEF", "share_class": "DEF"},
                "identity_proof": proof}
    sec = AsyncMock(return_value=[verified])
    wider = AsyncMock(return_value=([], []))
    monkeypatch.setattr(native_threat_collection, "sec_identity_rows", sec)
    monkeypatch.setattr(csv_import_identity, "directory_for", wider)
    async with sessions() as db:
        capture = await db.get(relay.CAPTURE_MODELS["us"], captures["us"].id)
        capture.holdings = [{"symbol": "DEF", "quantity": 1}]
        await db.flush()
        rows = await relay.periodic_rows(db, 7, "us", capture, NOW)
        assert len(rows) == 1 and rows[0]["listing"] == "NASDAQ:DEF"
        assert rows[0]["identity_proof"] == proof and rows[0]["held"]
        assert "DEF" not in str(exit_read.read_verified_listings(7))
    sec.assert_awaited_once()
    wider.assert_not_awaited()


def test_nse_receipt_time_without_broadcast_is_context_only():
    from app.domains.portfolio_events.native_threat_collection import india_index

    cutoff = datetime.fromisoformat("2026-12-26T13:30:58+05:30")
    row = {"listing": "NSE:BPCL", "identity": "INE029A01011"}
    receipt = india_index(row, [{"symbol": "BPCL", "an_dt": "23-Dec-2026 10:07:27",
        "attchmntFile": "https://archives.nseindia.com/corporate/fixture.pdf",
        "desc": "Proposed penalty clarification"}], "NSE", "BPCL",
        "https://www.nseindia.com/api/corporate-announcements", cutoff, cutoff)
    assert not receipt["complete"] and not receipt["records"]
    context = receipt["context_records"][0]
    assert context["published_at"] is None
    assert context["discovery_timestamp"] == "2026-12-23T10:07:27+05:30"
    assert not context["critical_eligible"]


def test_bhel_official_date_only_is_context_and_identity_fenced():
    from app.domains.portfolio_events.native_threat_collection import issuer_context, ISSUER_ARCHIVES

    cutoff = datetime.fromisoformat("2026-12-26T13:30:58+05:30")
    row = {"listing": "NSE:BHEL", "identity": "INE257A01026"}
    url = ISSUER_ARCHIVES[row["identity"]]
    raw = b"""<ul><li><div><span><a href="/sites/default/files/TBGfine22122026.pdf"><span>GST order</span></a></span></div><div><span>Published on :</span><div>22-12-2026</div></div></li>
       <li><a href="https://example.com/other.pdf">Other document</a><span>Published on : 22-12-2026</span></li>
       <li><a href="/sites/default/files/future.pdf">Future document</a><span>Published on : 27-12-2026</span></li></ul>"""
    records = issuer_context(row, raw, url, cutoff, cutoff)
    assert len(records) == 1
    assert records[0]["source_url"] == "https://www.bhel.com/sites/default/files/TBGfine22122026.pdf"
    assert records[0]["publication_date"] == "2026-12-22"
    assert records[0]["published_at"] is None and not records[0]["critical_eligible"]
    assert not issuer_context({**row, "listing": "NSE:OTHER"}, raw, url, cutoff, cutoff)


def test_secondary_discovery_never_qualifies_as_primary_dissemination():
    from app.domains.portfolio_events.native_threat_collection import discovery_context

    cutoff = datetime.fromisoformat("2026-12-26T13:30:58+05:30")
    row = {"listing": "BSE:BPCL", "identity": "INE029A01011"}
    raw = b"""<div id="company-announcements-tab">
      <a href="https://www.bseindia.com/stock-share-price/bpcl/500547/corp-announcements/">BSE</a>
      <a href="https://www.bseindia.com/stockinfo/AnnPdfOpen.aspx?Pname=00000000-0000-0000-0000-000000000001.pdf">Clarification<time datetime="2026-12-23T10:08:32+05:30"></time></a></div>"""
    context = discovery_context(row, raw, "500547", "https://www.screener.in/company/BPCL/", cutoff, cutoff)
    assert len(context) == 1
    assert context[0]["published_at"] is None and not context[0]["critical_eligible"]
    assert context[0]["discovery_timestamp"] == "2026-12-23T10:08:32+05:30"
    assert not discovery_context(row, raw, "123456", "https://www.screener.in/company/BPCL/", cutoff, cutoff)


@pytest.mark.anyio
async def test_evidence_checkpoint_is_fenced_persisted_and_idempotent(native, monkeypatch):
    from app.domains.portfolio_events import native_threat_collection

    sessions, _, client = native
    packet = (await client.post("/portfolio-threat-relay/claim", json={"trigger": "periodic"})).json()["requests"][0]
    result = {"1": {"indices": [], "gap": "Fixture unavailable", "digest": "a" * 64}}
    collector = AsyncMock(return_value=result)
    monkeypatch.setattr(native_threat_collection, "collect", collector)
    route = f"/portfolio-threat-relay/requests/{packet['request_id']}"
    body = {key: packet[key] for key in ("market", "revision_id", "lease", "roster_digest")}
    assert (await client.post(route + "/ready", json={**body, "collect_rows": ["2"]})).status_code == 422
    for _ in range(2):
        response = await client.post(route + "/ready", json={**body, "collect_rows": ["1"]})
        assert response.status_code == 200 and response.json()["evidence"] == result
    collector.assert_awaited_once()
    await client.post(route + "/publish", json=publication(packet))
    async with sessions() as db:
        saved = await db.get(Request, packet["request_id"])
        assert saved.result["evidence_packet"] == result
        assert saved.result["rows"][0]["quality"] == "unassessed"


@pytest.mark.parametrize(("market", "listing", "identity", "url", "index"), [
    ("india", "NSE:ABC", ISIN, "https://nsearchives.nseindia.in/corporate/fixture.pdf", "https://www.nseindia.in/companies-listing/corporate-filings-announcements"),
    ("us", "NASDAQ:ABC", US_IDENTITY, "https://www.sec.gov/Archives/edgar/data/123/fixture.htm", "https://data.sec.gov/submissions/CIK0000000123.json"),
])
def test_native_research_without_server_match_is_provisional_only(market, listing, identity, url, index):
    row = {"row_id": "1", "listing": listing, "identity": identity, "held": True}
    at = (NOW - timedelta(hours=1)).isoformat()
    citation = {"url": url, "published_at": at, "checked_at": NOW.isoformat(),
                "fact": "A native-researched adverse event is not a verified critical event."}
    research = {"digest": "a" * 64, "sources": [{**citation, "index_url": index, "primary": True, "eligible_context": True}]}
    data = submitted({"rows": [row]}, source=citation)
    report = Assessment.model_validate({**data, "research_digest": research["digest"]})
    result = evaluate_row(row, report, market=market, cutoff=NOW, now=NOW, archived={}, research=research)
    assert result["quality"] == "provisional" and result["score"] is None
    assert result["recommendation"] == "Monitor" and "alert" not in result
    invalid = {**research, "sources": [{**research["sources"][0], "eligible_context": False}]}
    assert evaluate_row(row, report, market=market, cutoff=NOW, now=NOW, archived={}, research=invalid)["recommendation"] == "Unverified"


def test_cold_native_replay_cli_registers_canonical_models_without_database_connection():
    backend = Path(__file__).resolve().parents[1]
    script = backend.parent / "scripts" / "native-threat-evidence-replay.py"
    result = subprocess.run(
        [sys.executable, "-c", """
import runpy
import sys
from sqlalchemy.orm import configure_mappers

runpy.run_path(sys.argv[1])
configure_mappers()
""", str(script)],
        cwd=backend, env=dict(os.environ), capture_output=True, text=True, timeout=45,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.anyio
@pytest.mark.parametrize("market", ["india", "us"])
@pytest.mark.parametrize("count", [0, 4, 9, 11, 12, 13])
async def test_native_official_documents_use_bounded_citation_capacity(market, count):
    from app.domains.portfolio_events.native_threat_collection import read_index_documents
    records = [{"source_url": f"https://example.invalid/{market}/{i}"} for i in range(count)]
    receipt = {"records": records}
    async def document(row):
        row["document_sha256"] = "a" * 64
    await read_index_documents(receipt, document)
    assert sum(bool(r.get("document_sha256")) for r in records) == min(12, count)
    assert receipt["documents_complete"] == (count <= 12)
    assert all(r.get("document_error") for r in records[12:])


@pytest.mark.anyio
async def test_native_official_document_failure_never_completes_index():
    from app.domains.portfolio_events.native_threat_collection import read_index_documents
    receipt = {"records": [{"source_url": "https://example.invalid/filing"}]}
    async def document(row):
        row["document_error"] = "HTTP 403"
    await read_index_documents(receipt, document)
    assert receipt["documents_complete"] is False
    assert receipt["records"][0]["document_error"] == "HTTP 403"


@pytest.mark.parametrize("market, listing, identity", [
    ("india", "NSE:ABC", ISIN),
    ("us", "NASDAQ:ABC", US_IDENTITY),
])
def test_native_rejected_review_preserves_diagnostics_without_promoting_score(market, listing, identity):
    from app.domains.portfolio_events.native_threat_evidence import evaluate
    row = {"row_id": "1", "listing": listing, "identity": identity, "held": True}
    data = submitted({"rows": [row]}, recommendation="Unverified")
    data.update(coverage_digest="a" * 64, reviewed_channels=["issuer_ir"])
    report = SimpleNamespace(rows=[Assessment.model_validate(data)], market=market, failure=None)
    packet = {"digest": "a" * 64, "indices": []}
    status, result = evaluate([row], report, cutoff=NOW, now=NOW, archived={}, evidence={"1": packet})
    saved = result["rows"][0]
    assert status == "unverified" and saved["quality"] == "unassessed" and saved["score"] is None
    assert saved["qualification_diagnostics"] == {
        "submitted_recommendation": "Unverified",
        "declared_reviewed_channels": ["issuer_ir"],
        "missing_review_channels": ["independent_news", "regulators"],
        "submitted_likelihood": 4,
        "submitted_impact": 4,
        "submitted_confidence": "medium",
        "coverage_digest_matches": True,
        "research_digest_matches": False,
        "official_documents": 0,
        "official_documents_cited_and_matched": 0,
    }
    assert "alert" not in saved and "reviewed_channels" not in saved


@pytest.mark.anyio
@pytest.mark.parametrize("market", ["india", "us"])
async def test_engine_targeted_recovery_preserves_old_checkpoint_and_is_idempotent(native, monkeypatch, market):
    from app.domains.portfolio_events import native_threat_collection, native_threat_engine as engine
    sessions, _, client = native
    packet = next(r for r in (await client.post("/portfolio-threat-relay/claim", json={"trigger":"periodic"})).json()["requests"] if r["market"] == market)
    assert packet["evidence_engine_protocol"] == engine.VERSION
    row = packet["rows"][0]
    key = row["row_id"]
    channels = sorted(engine.CHANNELS[market])
    initial = {"indices": [{"listing":row["listing"],"identity":row["identity"],"channel":ch,"records":[],
                            "complete":False,"reason":"Primary index unavailable: HTTP 503" if i==0 else "HTTP 403"}
                           for i,ch in enumerate(channels)]}
    initial["digest"] = engine.digest(initial)
    improved = {"indices":[{**i,"complete":True,"documents_complete":True,"response_sha256":"a"*64} if idx==0 else i
                           for idx,i in enumerate(initial["indices"])]}
    improved["digest"] = engine.digest(improved)
    collector = AsyncMock(side_effect=[{key:initial},{key:improved}])
    monkeypatch.setattr(native_threat_collection,"collect",collector)
    route = f"/portfolio-threat-relay/requests/{packet['request_id']}"
    body = {k:packet[k] for k in ("market","revision_id","lease","roster_digest")}
    assert (await client.post(route+"/ready",json={**body,"recover_rows":[key]})).status_code==409
    first=(await client.post(route+"/ready",json={**body,"collect_rows":[key]})).json()["evidence"][key]
    assert first==initial
    recovered=(await client.post(route+"/ready",json={**body,"recover_rows":[key]})).json()["evidence"][key]
    assert recovered["recovered_from_digest"]==initial["digest"] and engine.valid_packet(recovered)
    assert collector.await_args.kwargs["recovery"]=={key:initial}
    duplicate=(await client.post(route+"/ready",json={**body,"recover_rows":[key]})).json()["evidence"][key]
    assert duplicate==recovered and collector.await_count==2
    resumed=await client.post(route+"/ready",json={**body,"resume_rows":[key]})
    assert resumed.status_code==200 and resumed.json()["evidence_packet"][key]==recovered
    assert collector.await_count==2
    assert (await client.post(route+"/ready",json={**body,"resume_rows":["not-in-roster"]})).status_code==422
    result=await client.post(route+"/publish",json=publication(packet))
    assert result.status_code==200
    async with sessions() as db:
        saved=await db.get(Request,packet["request_id"])
        assert saved.result["evidence_history"][key]==initial
        assert saved.result["evidence_packet"][key]==recovered
    assert (await client.post(route+"/ready",json={**body,"recover_rows":[key]})).status_code==409


@pytest.mark.anyio
@pytest.mark.parametrize("market",["india","us"])
async def test_engine_research_repair_is_digest_fenced_and_keeps_original(native, market):
    from app.domains.portfolio_events import native_threat_engine as engine
    from app.domains.portfolio_events.native_threat_evidence import LOOKBACK
    sessions, _, client=native
    packet=next(r for r in (await client.post("/portfolio-threat-relay/claim",json={"trigger":"periodic"})).json()["requests"] if r["market"]==market)
    row={k:packet["rows"][0][k] for k in ("row_id","listing","identity")}
    key=row["row_id"]
    cutoff=datetime.fromisoformat(packet["requested_at"])
    body={k:packet[k] for k in ("market","revision_id","lease","roster_digest")}
    route=f"/portfolio-threat-relay/requests/{packet['request_id']}"
    first={**row,"sources":[],"reviews":[{"channel":"independent_news","outcome":"incomplete","window_start":(cutoff-LOOKBACK).isoformat(),
                    "window_end":cutoff.isoformat(),"checked_at":NOW.isoformat(),"urls":[],"notes":"Synthetic initial source was unavailable for this offline fixture."}]}
    response=await client.post(route+"/ready",json={**body,"research_rows":[first]})
    assert response.status_code==200,response.text
    original=response.json()["research_digests"][key]
    assert response.json()["review_channels"][key]==[]
    repair={**first,"base_digest":"f"*64,"reviews":[{**first["reviews"][0],"outcome":"complete","urls":["https://www.reuters.com/markets/"],
             "notes":"Synthetic full-window review receipt for an offline fixture only."}]}
    assert (await client.post(route+"/ready",json={**body,"research_rows":[repair]})).status_code==409
    repair["base_digest"]=original
    response=await client.post(route+"/ready",json={**body,"research_rows":[repair]})
    assert response.status_code==200,response.text
    assert response.json()["review_channels"][key]==["independent_news"]
    updated=response.json()["research_digests"][key]
    assert updated!=original
    retry=await client.post(route+"/ready",json={**body,"research_rows":[repair]})
    assert retry.status_code==200 and retry.json()["research_digests"][key]==updated
    resumed=await client.post(route+"/ready",json={**body,"resume_rows":[key]})
    assert resumed.status_code==200 and resumed.json()["research_packet"][key]["digest"]==updated
    assert (await client.post(route+"/publish",json=publication(packet))).status_code==200
    async with sessions() as db:
        saved=await db.get(Request,packet["request_id"])
        assert saved.result["research_history"][key]["digest"]==original
        assert saved.result["research_packet"][key]["digest"]==updated
        assert engine.valid_packet(saved.result["research_packet"][key])


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
@pytest.mark.parametrize("source_only", [False, True])
async def test_terminal_partial_native_threat_preserves_capture_and_containment(native, monkeypatch, portfolio, source_only):
    approve_contained_native(monkeypatch)
    sessions, captures, _ = native
    market = relay.MARKETS[portfolio]
    capture = captures[market]
    async with sessions() as db:
        workflow = await db.scalar(select(storage.Workflow).where(storage.Workflow.portfolio == portfolio))
        workflow.status = "interrupted"
        workflow.completed_at = NOW
        manifest = {"owner_id": 7, "portfolio": portfolio, "market": market, "sequence": workflow.sequence,
                    "snapshot_id": None if source_only else capture.id,
                    "snapshot_at": None if source_only else capture.captured_at.isoformat(),
                    "analysis_only": True,
                    "stage2_coverage": {"status": "partial", "holdings_available": not source_only},
                    "stocks": [{"listing": "NSE:ABC" if market == "india" else "NASDAQ:ABC",
                                "origin": "contender" if source_only else "holding",
                                "isin": ISIN, "identity": US_IDENTITY}], "unresolved": []}
        revision = await storage.append(db, workflow.id, "revision", "candidate-only" if source_only else "partial",
                                        {"digest": "native-test", "manifest": manifest})
        if source_only:
            no_capture = AsyncMock(side_effect=AssertionError("candidate-only native receipt must not read latest holdings"))
            monkeypatch.setattr(relay, "load_capture", no_capture)
        request_id = await relay.enqueue_stage(db, workflow, revision)
        assert request_id
        assert await relay.enqueue_stage(db, workflow, revision) is None
        await db.commit()
        saved = await db.get(Request, request_id)
        assert await db.scalar(select(func.count()).select_from(Request)) == 1
        assert saved.revision_id == revision.id and saved.workflow_id == workflow.id
        assert workflow.status == "interrupted"
        result = await stage3_status(db, 7, market, workflow.sequence)
        assert result["status"] == ("unverified" if source_only else "queued")
        if source_only:
            no_capture.assert_not_awaited()
            assert saved.capture_id is None and saved.capture_digest is None and saved.wake_after is None
            assert saved.holdings_expected is None
            assert not await relay.request_is_current(db, saved)
        else:
            assert saved.capture_id == capture.id and saved.capture_digest
            assert await relay.request_is_current(db, saved)
        assert (await stage3_status(db, 8, market, workflow.sequence))["status"] == "blocked"


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
@pytest.mark.parametrize("source_only", [False, True])
async def test_resume_exact_existing_partial_native_receipt_only(native, monkeypatch, portfolio, source_only):
    from app.domains.scorecards import degraded_stage2
    from app.domains.scorecards.universe import digest
    from app.core.deployment_bridge import DeploymentBridgeMiddleware
    from app.domains.auth import dependencies as auth
    from app.domains.auth.models import ActivityLog
    from app.domains.scorecards.screener_runs import PENDING

    approve_contained_native(monkeypatch)
    sessions, captures, _ = native
    market = relay.MARKETS[portfolio]
    capture = captures[market]
    async with sessions() as db:
        workflow = await db.scalar(select(storage.Workflow).where(storage.Workflow.portfolio == portfolio))
        workflow.status = "interrupted"
        workflow.completed_at = NOW
        coverage = {"status": "partial", "analysis_only": True, "holdings_available": not source_only}
        manifest = {"owner_id": 7, "portfolio": portfolio, "market": market, "sequence": workflow.sequence,
                    "snapshot_id": None if source_only else capture.id,
                    "snapshot_at": None if source_only else capture.captured_at.isoformat(),
                    "analysis_only": True, "stage2_coverage": coverage,
                    "stocks": [{"listing": "NSE:ABC" if market == "india" else "NASDAQ:ABC",
                                "origin": "contender" if source_only else "holding",
                                "isin": ISIN, "identity": US_IDENTITY}], "unresolved": []}
        revision = await storage.append(db, workflow.id, "revision", "historical-partial",
                                        {"digest": digest(manifest), "manifest": manifest})
        rows = [{"listing": manifest["stocks"][0]["listing"], "analysis_only": True,
                 "trade_eligible": False, "action": None, "suggested_units": None}]
        result = {"revision_id": revision.id, "manifest_hash": revision.digest, "analysis_only": True,
                  "stage2_coverage": coverage, "rows": rows}
        final = await storage.append(db, workflow.id, "final", "historical-partial",
                                     {"digest": digest(result), "result": result}, revision_id=revision.id)
        final.row.status = "partial"
        await db.commit()
        revision_id, final_id, workflow_id, sequence = revision.id, final.id, workflow.id, workflow.sequence
        original_manifest = json.dumps(revision.manifest, sort_keys=True)
        original_final = json.dumps(final.result_json, sort_keys=True)
        original_stages = await db.scalar(select(func.count()).select_from(storage.Stage).where(
            storage.Stage.workflow_id == workflow_id))
    # Exact native-only route must not reach any new merger, scorer or model.
    monkeypatch.setattr(degraded_stage2, "recover", AsyncMock(side_effect=AssertionError("must not re-merge")))
    if source_only:
        no_capture = AsyncMock(side_effect=AssertionError("must not read latest capture"))
        monkeypatch.setattr(relay, "load_capture", no_capture)
    app = FastAPI()
    app.include_router(scorecards.router)
    app.add_middleware(RecoveryMiddleware)
    app.add_middleware(DeploymentBridgeMiddleware)
    monkeypatch.setenv("CREDX_DEPLOYMENT_BRIDGE", "0")
    monkeypatch.setattr(auth, "is_auth_disabled", lambda: False)

    async def db_dependency():
        async with sessions() as db:
            yield db

    app.dependency_overrides[scorecards.get_async_db] = db_dependency
    current = SimpleNamespace(id=7)
    app.dependency_overrides[auth.get_current_user] = lambda: current
    path = f"/runs/scorecards/{portfolio}/workflows/{sequence}/degraded-merge"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://credx.test") as client:
        current.id = 8
        assert (await client.post(path, params={"resume_native_revision_id": revision_id})).status_code == 404
        current.id = 7
        assert (await client.post(path, params={"resume_native_revision_id": 0})).status_code == 422
        assert (await client.post(path, params={"resume_native_revision_id": 999999})).status_code == 404
        other_portfolio = "indmoney_us" if portfolio == "india" else "india"
        assert (await client.post(f"/runs/scorecards/{other_portfolio}/workflows/{sequence}/degraded-merge",
                                  params={"resume_native_revision_id": revision_id})).status_code in (404, 409)
        async with sessions() as db:
            active = ActivityLog(user_id=7, resource_id=workflow_id, resource_type="test", action=PENDING,
                                 details=json.dumps({"status": "queued"}))
            db.add(active)
            await db.commit()
            active_id = active.id
        refused = await client.post(path, params={"resume_native_revision_id": revision_id})
        assert refused.status_code == 409 and "active worker receipts" in refused.text
        async with sessions() as db:
            await db.delete(await db.get(ActivityLog, active_id))
            final = await storage.lookup(db, 7, portfolio, "final", final_id)
            original_data = json.loads(json.dumps(final.data))
            final.row.summary_json = {**original_data, "result": {**original_data["result"],
                "rows": [{**original_data["result"]["rows"][0], "suggested_units": 1}]}}
            await db.commit()
        refused = await client.post(path, params={"resume_native_revision_id": revision_id})
        assert refused.status_code == 409 and "order fence" in refused.text
        async with sessions() as db:
            final = await storage.lookup(db, 7, portfolio, "final", final_id)
            final.row.summary_json = original_data
            await db.commit()
            assert await db.scalar(select(func.count()).select_from(Request)) == 0
        monkeypatch.setenv("CREDX_DEPLOYMENT_BRIDGE", "1")
        assert (await client.post(path, params={"resume_native_revision_id": revision_id})).status_code == 503
        monkeypatch.setenv("CREDX_DEPLOYMENT_BRIDGE", "0")
        monkeypatch.setattr(relay.settings, "native_threat_recovery_enabled", False)
        refused = await client.post(path, params={"resume_native_revision_id": revision_id})
        assert refused.status_code == 409 and "containment" in refused.text
        monkeypatch.setattr(relay.settings, "native_threat_recovery_enabled", True)
        async with sessions() as db:
            workflow = await db.get(storage.Workflow, workflow_id)
            workflow.status = "cancelled"
            await db.commit()
        assert (await client.post(path, params={"resume_native_revision_id": revision_id})).status_code == 409
        async with sessions() as db:
            workflow = await db.get(storage.Workflow, workflow_id)
            workflow.status = "interrupted"
            await db.commit()
        first = await client.post(path, params={"resume_native_revision_id": revision_id})
        assert first.status_code == 200, first.text
        second = await client.post(path, params={"resume_native_revision_id": revision_id})
        assert second.status_code == 200 and second.json() == first.json()
        assert first.json()["revision_id"] == revision_id and first.json()["final_id"] == final_id
        assert first.json()["native_status"] == ("unverified" if source_only else "queued")
    async with sessions() as db:
        saved = await db.get(Request, first.json()["native_request_id"])
        assert saved.workflow_id == workflow_id and saved.revision_id == revision_id
        assert saved.capture_id == (None if source_only else capture.id)
        assert await db.scalar(select(func.count()).select_from(Request)) == 1
        assert await db.scalar(select(func.count()).select_from(storage.Stage).where(
            storage.Stage.workflow_id == workflow_id)) == original_stages
        revision = await storage.lookup(db, 7, portfolio, "revision", revision_id)
        final = await storage.lookup(db, 7, portfolio, "final", final_id)
        assert json.dumps(revision.manifest, sort_keys=True) == original_manifest
        assert json.dumps(final.result_json, sort_keys=True) == original_final
        assert (await db.get(storage.Workflow, workflow_id)).status == "interrupted"
    degraded_stage2.recover.assert_not_awaited()
    native_threat_tasks.dispatch.apply_async.assert_not_called()
    if source_only:
        no_capture.assert_not_awaited()
