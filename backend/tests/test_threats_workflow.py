"""Exercise the two normal Threats entry points and worker lifecycle offline."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import select

from app.domains.jobs.models import Job
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, Run, RunJob
from app.domains.scorecards import router, storage, tasks, threat_sources, threat_us, threat_workflow
from app.shared.types import JobStatus

from test_auto_rebalance_audit_durability import anyio_backend, audit_db  # noqa: F401
from test_threats_evidence_coverage import CUTOFF, batch


@pytest.mark.anyio
@pytest.mark.parametrize("recovery_mode", ["0", "1"])
@pytest.mark.parametrize(("portfolio", "market", "venue"), [
    ("india", "india", "NSE"), ("indmoney_us", "us", "NASDAQ"),
])
async def test_threats_persists_manifest_and_recovers_exact_gaps(audit_db, monkeypatch, portfolio, market, venue, recovery_mode):
    monkeypatch.setenv("CREDX_RECOVERY_MODE", recovery_mode)
    monkeypatch.setenv("CREDX_THREATS_PROTOCOL_V1", "india,indmoney_us")
    broker = Mock()
    monkeypatch.setattr(tasks.process_threat_work, "apply_async", broker)
    monkeypatch.setattr(router, "_get_redis", lambda: AsyncMock())
    key, unknown = venue + ":ABC", venue + ":MISSING"
    manifest = {"market": market, "owner_id": 7, "as_of": CUTOFF, "stocks": [
        {"listing": key, "origin": "holding"}, {"listing": unknown, "origin": "candidate"}]}
    packet = batch({key: ["C6", "C7", "C8"], unknown: []})[-1]
    packet.update(notices=[], history_gaps={}, issuer_sources={})
    collector = AsyncMock(return_value=packet)
    monkeypatch.setattr(threat_sources if market == "india" else threat_us, "collect", collector)
    launches = []

    async def execute(self, command):
        db = self._session
        launches.append(command)
        run = Run(user_id=7, prompt=command.prompt, prompt_preview="test")
        db.add(run)
        await db.flush()
        attempt = await db.get(storage.Stage, command.scorecard_attempt_id)
        attempt.run_id = run.id
        for prompt, context in zip(command.batch_prompts, command.scorecard_batches):
            job = Job(user_id=7, provider="deepseek", model="deepseek-v4-flash", prompt=prompt,
                      request_context_json=context, status=JobStatus.PENDING)
            db.add(job)
            await db.flush()
            db.add(RunJob(run_id=run.id, job_id=job.id, stage=1))
        await db.commit()
        return run

    monkeypatch.setattr(threat_workflow.CreateRunUseCase, "execute", execute)
    req = router.Start(request_key="first", sequence=42,
                       targets=[{"provider": "deepseek", "model": "deepseek-v4-flash"}])
    user = SimpleNamespace(id=7, username="owner")

    async with audit_db.sessions() as db:
        if portfolio != "india":
            db.add(Workflow(id=7002, user_id=7, portfolio=portfolio, sequence=42, label="US Run"))
            await db.flush()
        rev = await storage.append(db, 7001 if portfolio == "india" else 7002, "revision", "test-revision",
                                   {"manifest": manifest, "digest": "test"})
        revision_id = rev.id
        await db.commit()
        async def start(body):
            if portfolio == "india":
                return await router.start(portfolio, revision_id, "threats", body, db, user)
            return await threat_workflow.admit(db, user, portfolio, rev, body, risk_only=True)
        queued = await start(req)
        initial = await router.attempt_result(portfolio, queued["id"], db, user)
        assert initial["status"] == "processing" and [r["listing"] for r in initial["rows"]] == [key, unknown]
        assert initial["rows"][0]["category_assessments"]["C6"]["status"] == "pending"
        collector.assert_not_awaited()
        broker.assert_called_once()
        await db.commit()

        await threat_workflow.advance(db, queued["id"])
        assert len(launches) == 1
        work = launches[0].scorecard_batches[0]["scorecard_batch"]
        assert work["threat_targets"] == {key: ["C6", "C8", "C7"]}
        live = await router.attempt_result(portfolio, queued["id"], db, user)
        assert live["status"] == "processing" and live["threat_counts"]["assigned_cells"] == 3
        assert len(live["rows"]) == 2 and live["run_id"] is not None

        job = await db.scalar(select(Job).join(RunJob).where(RunJob.run_id == live["run_id"]))
        job.status = JobStatus.PARTIAL
        job.response = json.dumps({"records": [{"id": key + "/C6", "status": "inconclusive",
                                                "reason": "The filing does not establish material issuer exposure."}]})
        await db.commit()
        partial = await router.attempt_result(portfolio, queued["id"], db, user)
        assert partial["status"] == "unassessed" and partial["scored"] == 0
        assert partial["rows"][0]["category_assessments"]["C7"]["status"] == "response_missing"
        assert partial["rows"][1]["category_assessments"]["C8"]["status"] == "source_unavailable"

        duplicate = await start(req.model_copy(update={"request_key": "new-key"}))
        assert duplicate["id"] == queued["id"] and len(launches) == 1

        evidence = await start(req.model_copy(update={
            "request_key": "free", "retry_attempt_id": queued["id"], "evidence_only": True}))
        await threat_workflow.advance(db, evidence["id"])
        assert len(launches) == 1
        evidence_result = await router.attempt_result(portfolio, evidence["id"], db, user)
        assert evidence_result["jobs"] == 0 and len(evidence_result["rows"]) == 2

        retry = await start(req.model_copy(update={
            "request_key": "retry", "retry_attempt_id": evidence["id"]}))
        await threat_workflow.advance(db, retry["id"])
        assert len(launches) == 2
        assert launches[1].scorecard_batches[0]["scorecard_batch"]["threat_targets"] == {key: ["C8", "C7"]}
