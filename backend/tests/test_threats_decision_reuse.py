"""Check exact frozen decision adoption through normal Threats attempts."""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.domains.jobs.models import Job
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, Run, RunJob
from app.domains.scorecards import router, storage, tasks, threat_sources, threat_workflow
from app.shared.types import JobStatus
from test_auto_rebalance_audit_durability import anyio_backend, audit_db  # noqa: F401
from test_threats_evidence_coverage import CUTOFF, batch


@pytest.mark.anyio
async def test_frozen_cross_workflow_reuse_respects_owner_cutoff_and_source(audit_db, monkeypatch):
    monkeypatch.setenv("CREDX_THREATS_PROTOCOL_V1", "india")
    monkeypatch.setattr(tasks.process_threat_work, "apply_async", Mock())
    monkeypatch.setattr(router, "_get_redis", lambda: AsyncMock())
    key = "NSE:ABC"
    packet = batch({key: ["C6"]})[-1]
    packet.update(notices=[], history_gaps={}, issuer_sources={})
    collector = AsyncMock(return_value=packet)
    monkeypatch.setattr(threat_sources, "collect", collector)
    launched = []

    async def execute(self, command):
        db = self._session
        run = Run(user_id=command.user_id, prompt=command.prompt, prompt_preview="fixture")
        db.add(run)
        await db.flush()
        attempt = await db.get(storage.Stage, command.scorecard_attempt_id)
        attempt.run_id = run.id
        job = Job(user_id=command.user_id, provider="deepseek", model="deepseek-v4-flash",
                  prompt=command.prompt, request_context_json=command.scorecard_batches[0],
                  auto_rebalance_portfolio=command.auto_rebalance_portfolio, status=JobStatus.COMPLETED,
                  response=json.dumps({"records": [{"id": key + "/C6", "status": "inconclusive",
                                                   "reason": "Source does not support a downside band."}]}))
        db.add(job)
        await db.flush()
        db.add(RunJob(run_id=run.id, job_id=job.id, stage=1))
        launched.append(job.id)
        await db.commit()
        return run

    monkeypatch.setattr(threat_workflow.CreateRunUseCase, "execute", execute)

    async def run(db, owner, seq, *, cutoff=CUTOFF):
        user = SimpleNamespace(id=owner, username="owner")
        wf = await db.get(Workflow, 7001)
        if seq != 42:
            wf = Workflow(user_id=owner, portfolio="india", sequence=seq, label="Fixture")
            db.add(wf)
            await db.flush()
        manifest = {"market": "india", "owner_id": owner, "as_of": cutoff, "stocks": [
            {"listing": key, "origin": "holding", "isin": "IN1111111111"}]}
        rev = await storage.append(db, wf.id, "revision", "same-capture", {"manifest": manifest, "digest": "fixture"})
        await db.commit()
        req = router.Start(request_key="start", sequence=seq,
                           targets=[{"provider": "deepseek", "model": "deepseek-v4-flash"}])
        attempt = await router.start("india", rev.id, "threats", req, db, user)
        await threat_workflow.advance(db, attempt["id"])
        return await router.attempt_result("india", attempt["id"], db, user)

    async with audit_db.sessions() as db:
        first = await run(db, 7, 42)
        assert len(launched) == 1 and first["threat_metrics"]["requests_reused"] == 0
        second = await run(db, 7, 43)
        assert len(launched) == 1 and second["job_ids"] == first["job_ids"]
        assert second["threat_metrics"]["requests_reused"] == 1 and second["run_id"] is None
        assert second["rows"][0]["category_assessments"]["C6"]["status"] == "inconclusive"
        await run(db, 8, 44)
        await run(db, 7, 45, cutoff="2026-12-02T09:12:00+05:30")
        assert len(launched) == 3
        different = deepcopy(packet)
        next(iter(different["sources"].values()))["excerpt"] = "Later audit carries a different passage."
        collector.return_value = different
        await run(db, 7, 46)
        assert len(launched) == 4
