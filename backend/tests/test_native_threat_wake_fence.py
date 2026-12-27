"""Offline, no-provider acceptance for the native wake and claim race."""
from datetime import UTC, datetime, timedelta
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from test_native_threat_relay import native, audit_db, anyio_backend, NOW, SCHEDULER, publication
from app.domains.portfolio_events import native_threat as relay, native_threat_router as routes, native_threat_tasks as tasks
from app.domains.portfolio_events.native_threat_model import NativeThreatRequest as Request
from app.domains.portfolio_events.native_threat_proof import HEADER, ATTEMPT_HEADER, worker_digest


@pytest.mark.anyio
@pytest.mark.parametrize("market", ["india", "us"])
@pytest.mark.parametrize("trigger", ["periodic", "stage2"])
async def test_delayed_start_proof_ack_heartbeat_and_expired_attempt(native, monkeypatch, market, trigger):
    sessions, captures, client = native
    stamp = NOW
    class Clock(datetime):
        @classmethod
        def now(cls, zone):
            return stamp.astimezone(zone)
    for module in (relay, routes, tasks):
        monkeypatch.setattr(module, "datetime", Clock)
    monkeypatch.setattr(relay.settings, "native_threat_github_receipts_enabled", True)
    monkeypatch.setattr(relay.settings, "native_threat_scheduler_identity", SCHEDULER)
    # The other acceptance suites exercise real revision/capture admission.
    # Here isolate the transport fence on all four canonical trigger scopes.
    monkeypatch.setattr(relay, "request_is_current", AsyncMock(return_value=True))
    receipts = {}
    async def proof(r, a):
        return receipts.get((r, a))
    monkeypatch.setattr(routes, "repository_digest", proof)
    sent = []
    def send(message, **_):
        sent.append(message["Message-ID"])
        return SimpleNamespace(state="Accepted", code="SMTP_ACCEPTED")
    monkeypatch.setattr(tasks, "send_private_smtp", send)
    async with sessions() as db:
        cap = captures[market]
        request_id = await relay.enqueue(db, owner=7, market=market, trigger=trigger,
            key=f"test:{market}:{trigger}", now=stamp,
            rows=await relay.periodic_rows(db, 7, market, cap, stamp), capture=cap)
        await db.commit()
    uid = UUID(request_id)
    def headers(attempt, token):
        return {HEADER: request_id, ATTEMPT_HEADER: str(attempt), "Authorization": f"Bearer {token}"}
    a = headers(1, "A"*43)
    b = headers(2, "B"*43)
    async def claim(h, **extra):
        return await client.post("/portfolio-threat-relay/claim", headers=h, json={"request_id":request_id, **extra})
    route = f"/portfolio-threat-relay/requests/{request_id}"
    await tasks.dispatch_once(7, sessions=sessions)
    stamp += timedelta(minutes=5)
    await tasks.dispatch_once(7, sessions=sessions)
    assert len(sent) == 1
    assert (await claim(a)).status_code == 401
    receipts[uid, 1] = worker_digest(uid, 1, "A"*43)
    stamp = NOW + timedelta(minutes=12, seconds=1)
    await tasks.dispatch_once(7, sessions=sessions)
    assert len(sent) == 1
    assert (await claim(headers(1, "C"*43))).status_code == 401
    ack = (await claim(a, acknowledge_only=True)).json()["requests"][0]
    assert ack["status"] == "queued" and not ack["claimed_at"] and not ack.get("lease")
    packet = (await claim(a)).json()["requests"][0]
    again = (await claim(a)).json()["requests"][0]
    assert packet["lease"] == again["lease"] and again["attempts"] == 1
    assert again["relay_attempt_history"]["1"]["worker_ack_at"]
    stamp += timedelta(minutes=18)
    scope = {k:packet[k] for k in ("market","revision_id","lease","roster_digest")}
    beat = await client.post(route+"/ready", headers=a, json={**scope,"heartbeat":True})
    assert beat.status_code == 200 and beat.json()["lease_until"] > packet["lease_until"]
    await tasks.dispatch_once(7, sessions=sessions)
    assert len(sent) == 1
    # The original lease truly expires, allowing exactly one fenced retry.
    stamp += relay.LEASE_TIME + timedelta(seconds=1)
    stale = (await claim(a)).json()["requests"][0]
    assert not stale.get("lease") and stale["status"] == "queued"
    await tasks.dispatch_once(7, sessions=sessions)
    await tasks.dispatch_once(7, sessions=sessions)
    assert len(sent) == 2
    assert (await claim(a)).status_code == 401
    receipts[uid, 2] = worker_digest(uid, 2, "B"*43)
    retry = (await claim(b)).json()["requests"][0]
    assert retry["lease"] != packet["lease"] and retry["attempts"] == 2
    assert retry["roster_digest"] == packet["roster_digest"]
    assert (await client.post(route+"/publish", headers=b, json=publication(packet))).status_code == 409
    # This is an intentionally unassessed offline publication; it verifies
    # immutable transport receipt, not genuine market evidence coverage.
    published = await client.post(route+"/publish", headers=b, json=publication(retry))
    assert published.status_code == 200, published.text
    result = published.json()
    assert result["published_at"] and result["result_digest"] and result["status"] == "unverified"
    assert result == (await client.get(route+"/receipt",headers=b)).json()
    assert result == (await client.post(route+"/publish",headers=b,json=publication(retry))).json()
    assert "lease" not in (await claim(b)).json()["requests"][0]
    await tasks.dispatch_once(7, sessions=sessions)
    assert len(sent) == 2


@pytest.mark.anyio
async def test_missing_proof_retry_and_probe_error_fail_closed(native, monkeypatch):
    sessions, _, _ = native
    stamp = NOW
    class Clock(datetime):
        @classmethod
        def now(cls, zone):
            return stamp.astimezone(zone)
    monkeypatch.setattr(tasks, "datetime", Clock)
    monkeypatch.setattr(relay.settings, "native_threat_github_receipts_enabled", True)
    monkeypatch.setattr(relay.settings, "native_threat_scheduler_identity", SCHEDULER)
    monkeypatch.setattr(tasks, "send_private_smtp", lambda *a, **kw: SimpleNamespace(state="Accepted"))
    async with sessions() as db:
        await relay.enqueue_periodic(db, 7, NOW)
        await db.commit()
    await tasks.dispatch_once(7,sessions=sessions)
    await tasks.dispatch_once(7,sessions=sessions)
    stamp += relay.WAKE_GRACE + timedelta(seconds=1)
    lookup = AsyncMock(side_effect=HTTPException(503,"unavailable"))
    monkeypatch.setattr(routes,"repository_digest",lookup)
    await tasks.dispatch_once(7,sessions=sessions)
    await tasks.dispatch_once(7,sessions=sessions)
    async with sessions() as db:
        rows=(await db.scalars(select(Request))).all()
        assert len(rows)==2 and all(r.wake_attempts==1 for r in rows)
    lookup.side_effect=None
    lookup.return_value=None
    stamp += timedelta(minutes=1)
    await tasks.dispatch_once(7,sessions=sessions)
    await tasks.dispatch_once(7,sessions=sessions)
    async with sessions() as db:
        rows=(await db.scalars(select(Request))).all()
        assert all(r.wake_attempts==2 for r in rows)


def test_proof_path_preflight_does_not_create_private_state(tmp_path):
    script=Path(__file__).resolve().parents[2]/"scripts"/"native-threat-relay.py"
    work=tmp_path/"state"
    output=subprocess.check_output([sys.executable,str(script),"proof-path","ef42ab60-be4e-4115-92dc-0af49b3c780a","--attempt","1","--work",str(work)],text=True)
    assert "receipts/" in output and "digest" not in output and not work.exists()


@pytest.mark.anyio
async def test_registered_but_unclaimed_proof_is_bounded_and_superseded_request_never_wakes(native, monkeypatch):
    sessions, _, client = native
    stamp = NOW
    class Clock(datetime):
        @classmethod
        def now(cls, zone):
            return stamp.astimezone(zone)
    monkeypatch.setattr(tasks,"datetime",Clock)
    monkeypatch.setattr(routes,"datetime",Clock)
    monkeypatch.setattr(relay.settings,"native_threat_github_receipts_enabled",True)
    monkeypatch.setattr(relay.settings,"native_threat_scheduler_identity",SCHEDULER)
    delivered=[]
    monkeypatch.setattr(tasks,"send_private_smtp",lambda m,**kw: (delivered.append(m["Message-ID"]) or SimpleNamespace(state="Accepted")))
    async with sessions() as db:
        await relay.enqueue_periodic(db,7,NOW)
        await db.commit()
        first, second=(await db.scalars(select(Request).order_by(Request.id))).all()
        rid, other=first.id, second.id
        first.wake_after=NOW
        second.wake_after=NOW+timedelta(seconds=5)
        await db.commit()
    async def current(db, request):
        return request.id == rid
    monkeypatch.setattr(relay,"request_is_current",current)
    await tasks.dispatch_once(7,sessions=sessions)
    stamp+=timedelta(seconds=6)
    await tasks.dispatch_once(7,sessions=sessions)
    async with sessions() as db:
        assert (await db.get(Request,other)).status=="superseded"
    token="A"*43
    monkeypatch.setattr(routes,"repository_digest",AsyncMock(return_value=worker_digest(UUID(rid),1,token)))
    stamp=NOW+relay.WAKE_GRACE+timedelta(seconds=1)
    await tasks.dispatch_once(7,sessions=sessions)
    assert len(delivered)==1
    stamp=NOW+relay.PROOF_GRACE+timedelta(seconds=1)
    await tasks.dispatch_once(7,sessions=sessions)
    assert len(delivered)==2
    stale=await client.post("/portfolio-threat-relay/claim",json={"request_id":rid},headers={HEADER:rid,ATTEMPT_HEADER:"1","Authorization":"Bearer "+token})
    assert stale.status_code==401
    async with sessions() as db:
        row=await db.get(Request,rid)
        assert row.wake_attempts==2 and row.attempts==0
        assert row.result[relay.RELAY_HISTORY]["1"]["proof_observed_at"]
