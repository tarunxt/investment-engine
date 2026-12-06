"""Exercise scoped requests and persisted worker results without contacting providers."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.core.recovery import RecoveryMiddleware, SWING_PLAYBOOKS_TASK, recovery_tasks
from app.domains.auth import dependencies as auth
from app.domains.auth.models import UserRole
from app.domains.runs.models import AutoRebalanceWorkflow
from app.domains.swing_playbooks import evidence, inputs, router, service, tasks
from app.domains.swing_playbooks.models import SwingPlaybooksRun, SwingPlaybooksSettings
from app.infrastructure.database.base import Base
from app.infrastructure.database.session import get_async_db

from test_auto_rebalance_audit_durability import anyio_backend, audit_db


@pytest.mark.anyio
async def test_scoped_queued_and_completed_workflow(audit_db, monkeypatch):
    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    monkeypatch.setattr(auth, "is_auth_disabled", lambda: False)
    assert SWING_PLAYBOOKS_TASK in recovery_tasks()
    async with audit_db.engine.begin() as con:
        await con.run_sync(lambda db: Base.metadata.create_all(
            db, tables=[SwingPlaybooksRun.__table__, SwingPlaybooksSettings.__table__],
        ))

    application = FastAPI()
    application.include_router(router.router)
    application.add_middleware(RecoveryMiddleware)
    actor = SimpleNamespace(id=7, role=UserRole.USER)

    async def session():
        async with audit_db.sessions() as db:
            yield db

    application.dependency_overrides[get_async_db] = session
    dispatched = AsyncMock()
    monkeypatch.setattr(router, "dispatch_analysis", dispatched)
    source = AsyncMock(return_value={"universe": [], "portfolio": {}, "sourceIssues": ["No verified CSV intake."]})
    monkeypatch.setattr(inputs, "collect_inputs", source)
    base = "/swing-playbooks"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application), base_url="http://test") as client:
        assert (await client.get(base)).status_code == 401
        assert (await client.post(base + "/runs", json={})).status_code == 401
        assert (await client.post(base + "/runs/" + "a" * 32 + "/orders", json={})).status_code == 503
        application.dependency_overrides[auth.get_current_user] = lambda: actor
        original = await client.get(base)
        assert original.headers["cache-control"] == "private, no-store"
        assert original.json()["latestRun"] is None
        assert original.json()["capabilities"]["orderSubmission"] is False

        bad_budget = {"cashFloor": 0, "maxIssuerValue": 5000, "maxSectorValue": 9000,
                      "maxTotalRisk": 1000, "maxTradeRisk": 2000,
                      "shares": {"Momentum": 40, "Base Breakout": 40, "Reversal": 20}}
        invalid = await client.put(base + "/settings", json={"revision": 0, "riskBudget": bad_budget})
        assert invalid.status_code == 422
        settings = {"revision": 0, "holdingStops": {"NSE:TEST": 321.50}}
        assert (await client.put(base + "/settings", json=settings)).json()["revision"] == 1
        assert (await client.put(base + "/settings", json=settings)).status_code == 409
        assert (await client.post(base + "/runs", json={"settingsRevision": 0})).status_code == 409

        queued = await client.post(base + "/runs", json={"settingsRevision": 1})
        assert queued.status_code == 202
        run_id = queued.json()["id"]
        assert queued.json()["status"] == "queued"
        assert (await client.post(base + "/runs", json={})).json()["id"] == run_id
        dispatched.assert_awaited_once_with(run_id)

        actor.id = 8
        assert (await client.get(base + "/runs/" + run_id)).status_code == 404
        assert (await client.get(base + "/runs")).json()["runs"] == []
        assert (await client.get(base)).json()["settings"]["revision"] == 0
        actor.role = UserRole.VIEWER
        assert (await client.post(base + "/runs", json={})).status_code == 403
        actor.id, actor.role = 7, UserRole.USER

        await tasks.advance(audit_db.sessions, run_id)
        await tasks.advance(audit_db.sessions, run_id)
        source.assert_awaited_once()
        assert source.await_args.kwargs["owner_id"] == 7
        assert source.await_args.kwargs["settings"]["revision"] == 1
        detail = (await client.get(base + "/runs/" + run_id)).json()
        assert detail["status"] == "completed"
        assert detail["result"]["sourceIssues"] == ["No verified CSV intake."]
        assert detail["result"]["basket"]["placeOrderEnabled"] is False
        assert detail["result"]["basket"]["rows"] == []
        assert detail["result"]["savedRunId"] == run_id
        history = (await client.get(base + "/runs")).json()["runs"]
        assert len(history) == 1 and "result" not in history[0]

    async with audit_db.sessions() as db:
        original_workflow = await db.scalar(select(AutoRebalanceWorkflow))
        assert original_workflow.sequence == 42 and original_workflow.label == "India Run #42"
        record = await db.get(SwingPlaybooksRun, run_id)
        assert record.inputs["sourceIssues"] == ["No verified CSV intake."]


def test_incomplete_sources_and_fabricated_evidence_cannot_clear_gate():
    docs = {"NSE:TEST": [
        {"id": "D1", "text": "The company released consolidated quarterly financial results on Thursday.",
         "url": "https://nsearchives.nseindia.com/one.pdf", "publishedAt": "2026-12-01T09:15:00+00:00",
         "title": "Consolidated results", "hash": "f" * 64},
        {"id": "D2", "text": "The company defaulted on a loan repayment and no waiver was obtained.",
         "url": "https://nsearchives.nseindia.com/two.pdf", "publishedAt": "2026-12-02T09:15:00+00:00",
         "title": "Debt default disclosure", "hash": "e" * 64},
    ]}
    timestamp = datetime.now(UTC).isoformat()
    valid_excerpt = docs["NSE:TEST"][1]["text"]
    row = evidence.Finding(
        listing="NSE:TEST", status="Verified material event", document="D2",
        reviewedDocuments=["D2"], excerpt=valid_excerpt,
    )
    def reviewed(*rows, issues=()):
        payload = evidence.Findings(rows=list(rows)).model_dump_json()
        return evidence._review_response(payload, docs, "model", timestamp, list(issues))

    assert reviewed(row)[0]["document"] == docs["NSE:TEST"][1]["url"]
    assert reviewed(row.model_copy(update={"excerpt": "The company defaulted on two large bond payments."})) == []
    assert reviewed(row, row) == []
    clearance = row.model_copy(update={
        "status": "Reviewed · no blocker", "document": "D1", "excerpt": docs["NSE:TEST"][0]["text"],
    })
    assert reviewed(clearance) == []
    assert reviewed(clearance.model_copy(update={"reviewedDocuments": ["D1", "D2"]})) == []
    docs["NSE:TEST"].pop()
    all_reviewed = clearance.model_copy(update={"reviewedDocuments": ["D1"]})
    assert reviewed(all_reviewed, issues=["Issuer collection deadline"]) == []
    assert reviewed(all_reviewed)[0]["status"] == "Reviewed · no blocker"


def test_expired_run_projects_as_failed():
    old = datetime.now(UTC) - timedelta(minutes=7)
    row = SwingPlaybooksRun(
        id="a" * 32, owner_id=1, status="queued", stage="queued", cutoff=old, created_at=old,
        updated_at=old, settings={}, result=None, summary=None, error=None,
    )
    state = service.project(row, detail=True)
    assert state["status"] == "failed" and state["error"] == service.WORKER_TIMEOUT
