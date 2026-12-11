"""Real route/transaction checks for versioned source recomputation."""
from copy import deepcopy
import hashlib
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from sqlalchemy import select

# Reuse the existing isolated SQLite/no-network route fixture and its writers.
from test_auto_rebalance_audit_durability import FINISH, OWNER, audit_db, write
from test_final_recompute import inputs as calculation_inputs, capture
from app.domains.jobs.models import Job
from app.domains.runs.models import AutoRebalanceWorkflow, Run, RunJob, AutoRebalanceWorkflowStage
from app.domains.runs.final_recompute import source_calculations
from app.shared.types import JobStatus


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_verify_terminal_independent_final_with_unassessed_listings(audit_db):
    from app.domains.runs.router import verify_saved_india_score
    from app.domains.scorecards import storage

    async with audit_db.sessions() as db:
        workflow = await db.get(AutoRebalanceWorkflow, 7001)
        result = {"schema": "independent-scorecards-v1", "sequence": 42,
                  "rows": [{"status": "Complete", "final": 75}, {"status": "Unassessed", "final": None}]}
        final = await storage.append(db, workflow.id, "final", "independent", {"result": result})
        capture = {"schema": result["schema"], "final_id": final.id, "workflow_sequence": 42}
        actionables = AutoRebalanceWorkflowStage(workflow_id=workflow.id, stage="actionables", status="partial",
                                                 completed_at=FINISH, summary_json={"frozen_final": capture})
        db.add(actionables)
        workflow.status = "running"
        await db.commit()
        assert not (await verify_saved_india_score(42, db, OWNER))["verified"]

        workflow.status, workflow.completed_at = "partial", FINISH
        await db.commit()
        verified = await verify_saved_india_score(42, db, OWNER)
        assert verified["verified"] and verified["record"]["rows"] == result["rows"]
        assert verified["record"]["id"] == final.id

        final.row.summary_json = {"result": {**result, "pending_cards": ["csv-scorecard"]}}
        await db.commit()
        waiting = await verify_saved_india_score(42, db, OWNER)
        assert not waiting["verified"] and "waiting for additional scorecards" in waiting["reason"]


@pytest.fixture
async def stored_capture(audit_db, calculation_inputs):
    payload, context = calculation_inputs
    async with audit_db.sessions() as db:
        for source in context['sources']:
            stage = 'Technical' if source.id == 20 else 'Rebalance'
            db.add(Run(id=source.id, user_id=7, prompt=source.prompt, prompt_preview='synthetic', status=JobStatus.PARTIAL,
                       auto_rebalance_portfolio='india', auto_rebalance_sequence=42,
                       auto_rebalance_label=f'India Run #42 ({stage} Scan)'))
            for job in context['jobs_by_run'][source.id]:
                db.add(Job(id=job.id, user_id=7, prompt='synthetic', response=job.response, provider='test', model='test',
                           status=JobStatus(job.status)))
        await db.flush()
        for source in context['sources']:
            for job in context['jobs_by_run'][source.id]:
                db.add(RunJob(run_id=source.id, job_id=job.id, stage=1))
        await db.commit()
    calculations = source_calculations(payload, **context)
    frozen = capture(payload, calculations[('NSE', 'FIXTUREEQ')])
    frozen.update(schema='workflow-final-v2', formula_version='score-matrix-v1', scorePolicy='score-matrix-raw-effective-v2',
                  response_hashes={str(job.id): hashlib.sha256(job.response.encode()).hexdigest()
                                   for jobs in context['jobs_by_run'].values() for job in jobs})
    return frozen


@pytest.mark.anyio
async def test_v2_route_recomputes_raw_effective_and_preserves_first_snapshot(audit_db, stored_capture):
    before = deepcopy(stored_capture)
    first = await write(audit_db, 'actionables', 'completed', summary={'frozen_final': stored_capture})
    assert first.summary['frozen_final']['rows'][0]['rawScore'] == 74 / 24
    assert first.summary['frozen_final']['rows'][0]['score'] == 74 / 24
    assert first.summary['frozen_final']['rows'][0]['effectiveScore'] == 3
    replay = await write(audit_db, 'actionables', 'completed', summary={'frozen_final': stored_capture})
    assert replay.summary['frozen_final'] == {**before, 'sizing_policy': 'directional-v2'}
    assert stored_capture == before
    forged = deepcopy(stored_capture)
    forged['rows'][0]['effectiveScore'] = 2
    with pytest.raises(HTTPException, match='effectiveScore') as error:
        await write(audit_db, 'actionables', 'completed', summary={'frozen_final': forged})
    assert error.value.status_code == 422
    async with audit_db.sessions() as db:
        stage = (await db.execute(select(AutoRebalanceWorkflowStage).where(AutoRebalanceWorkflowStage.stage == 'actionables'))).scalar_one()
        assert stage.summary_json['frozen_final'] == {**before, 'sizing_policy': 'directional-v2'}


@pytest.mark.anyio
@pytest.mark.parametrize('mutation', ['raw', 'inputs', 'weight', 'count', 'revision', 'policy', 'formula_version', 'legacy_downgrade'])
async def test_v2_route_rejects_forgery_without_persisting_capture(audit_db, stored_capture, mutation):
    payload = deepcopy(stored_capture)
    if mutation == 'raw': payload['rows'][0]['rawScore'] = 1
    elif mutation == 'inputs': payload['rows'][0]['formula_inputs']['calculatedUnitsChange'] = 100
    elif mutation == 'weight': payload['rows'][0]['formula_inputs']['detailedRationaleRows'][0]['multiplier'] = 100
    elif mutation == 'count': payload['final_listing_count'] = 0
    elif mutation == 'revision': payload['response_hashes'] = {}
    elif mutation == 'policy': payload['scorePolicy'] = 'unregistered'
    elif mutation == 'formula_version': payload['formula_version'] = 'unregistered'
    elif mutation == 'legacy_downgrade': payload['schema'] = 'workflow-final-v1'
    with pytest.raises(HTTPException) as error:
        await write(audit_db, 'actionables', 'completed', summary={'frozen_final': payload})
    assert error.value.status_code in {409, 422}
    async with audit_db.sessions() as db:
        assert (await db.execute(select(AutoRebalanceWorkflowStage).where(AutoRebalanceWorkflowStage.stage == 'actionables'))).scalar_one_or_none() is None


@pytest.mark.anyio
async def test_running_sources_fail_before_arithmetic(audit_db, stored_capture):
    async with audit_db.sessions() as db:
        job = await db.get(Job, 11)
        job.status = JobStatus.PROCESSING
        await db.commit()
    with pytest.raises(HTTPException) as error:
        await write(audit_db, 'actionables', 'completed', summary={'frozen_final': stored_capture})
    assert (error.value.status_code, error.value.detail) == (409, 'Final source jobs must be terminal')


@pytest.mark.anyio
async def test_reconcile_exact_sources_twice(audit_db, stored_capture, monkeypatch):
    from test_auto_rebalance_audit_durability import OWNER, snapshot
    from app.domains.runs.router import reconcile_auto_rebalance
    async with audit_db.sessions() as db:
        technical = await db.get(Run, 20)
        technical.status = JobStatus.COMPLETED
        technical.prompt += '\n[TECHNICAL_REBALANCE_SOURCES_V1]{"run_ids":[10],"job_ids":[11]}[/TECHNICAL_REBALANCE_SOURCES_V1]'
        await db.commit()
    for stage in ('sync', 'threats', 'swing'):
        await write(audit_db, stage, 'skipped')
    await write(audit_db, 'rebalance', 'partial', run_id=10)
    await write(audit_db, 'technical', 'completed', run_id=20, summary={
        'final_inputs': {key: stored_capture[key] for key in ('formula', 'rebalance_run_ids', 'response_hashes')}})
    await write(audit_db, 'actionables', 'processing')
    results = []
    for _ in range(2):
        async with audit_db.sessions() as db:
            result = await reconcile_auto_rebalance('india', 42, db, OWNER)
            results.append(result.summary['frozen_final'])
            if len(results) == 1:
                first_dispatch_count = audit_db.dispatch.call_count
    assert results[0] == results[1]
    assert results[0]['rows'][0]['rawScore'] == 74 / 24
    workflow, count, _ = await snapshot(audit_db)
    assert (workflow.status, count) == ('partial', 6)
    assert audit_db.dispatch.call_count == first_dispatch_count

    # The corrected calculation is stored separately and is idempotent, including after reload.
    from app.core.recovery import RecoveryMiddleware
    from app.domains.runs import router as routes

    async def get_db():
        async with audit_db.sessions() as db:
            yield db

    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    app = FastAPI()
    app.include_router(routes.router)
    app.add_middleware(RecoveryMiddleware)
    app.dependency_overrides[routes.get_async_db] = get_db
    path = "/runs/auto-rebalance-history/india/42/replay-score-v2"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        us_path = path.replace("/india/", "/indmoney_us/")
        assert (await client.post(us_path)).status_code in {401, 403}
        assert (await client.post(path)).status_code in {401, 403}
        app.dependency_overrides[routes.get_current_user] = lambda: SimpleNamespace(id=8)
        assert (await client.post(path)).status_code == 404
        app.dependency_overrides[routes.get_current_user] = lambda: OWNER
        assert (await client.post(us_path)).status_code == 404  # India workflow with the same sequence stays isolated.
        for _ in range(2):
            response = await client.post(path)
            assert response.status_code == 200, response.text
            assert response.json() == {"formula_version": "score-matrix-v2", "listings": 1, "sequence": 42}
        verification = path.replace("replay-score-v2", "score-verification")
        for _ in range(2):
            response = await client.get(verification)
            assert response.status_code == 200, response.text
            assert response.json()["verified"] is True
            assert response.json()["record"]["workflow_sequence"] == 42
        app.dependency_overrides[routes.get_current_user] = lambda: SimpleNamespace(id=8)
        assert (await client.get(verification)).status_code == 404
        app.dependency_overrides[routes.get_current_user] = lambda: OWNER
        for blocked in (us_path.replace("replay-score-v2", "reconcile"), us_path + "/extra", path.replace("/india/", "/us/"), path.replace("/42/", "/0/"),
                        path.replace("replay-score-v2", "reconcile"), path + "/extra",
                        "/runs/auto-rebalance-completion-email"):
            response = await client.post(blocked)
            assert response.status_code == 503 and response.json()["code"] == "RECOVERY_CONTAINMENT"
    async with audit_db.sessions() as db:
        final = (await db.execute(select(AutoRebalanceWorkflowStage).where(
            AutoRebalanceWorkflowStage.stage == "actionables"))).scalar_one()
        assert final.summary_json["frozen_final"] == results[0]
        coverage = final.summary_json["corrected_final_v2"]["rows"][0]["source_coverage"][0]
        assert coverage["job_id"] == 11 and len(coverage["used_fields"]) == 6
    assert audit_db.dispatch.call_count == first_dispatch_count


@pytest.mark.anyio
async def test_untagged_icici_replay_keeps_verified_formula_and_archives_old_units(audit_db, stored_capture):
    """Exercise historical verification, replay, and the basket's verification receipt."""
    from test_auto_rebalance_audit_durability import OWNER
    from app.domains.runs.router import replay_india_score, verify_saved_india_score

    async with audit_db.sessions() as db:
        model = await db.get(Job, 11)
        technical_job = await db.get(Job, 21)
        technical = await db.get(Run, 20)
        technical.status = JobStatus.COMPLETED
        technical.prompt += '\n[TECHNICAL_REBALANCE_SOURCES_V1]{"run_ids":[10],"job_ids":[11,12]}[/TECHNICAL_REBALANCE_SOURCES_V1]'
        model.response = model.response.replace("NSE", "BSE").replace("FIXTUREEQ", "ICICIBANK")
        headers, separator, data = model.response.splitlines()
        def trim_response(change):
            columns = [v.strip() for v in headers.strip("|").split("|")]
            values = [v.strip() for v in data.strip("|").split("|")]
            for name, value in {"Current Units":"34", "Units Change":str(change), "Final Units":str(34+change),
                                "Action (Buy/Add/Sell All/Trim/Hold/Buy New)":"Trim", "Price Per Unit":"1600"}.items():
                values[columns.index(name)] = value
            return "\n".join([headers, separator, "| " + " | ".join(values) + " |"])
        model.response = trim_response(-10)
        second = Job(id=12, user_id=7, prompt="synthetic", response=trim_response(-12), provider="test", model="test", status=JobStatus.PARTIAL)
        db.add(second)
        await db.flush()
        db.add(RunJob(run_id=10, job_id=12, stage=1))
        technical_job.response = technical_job.response.replace("NSE", "BSE").replace("FIXTUREEQ", "ICICIBANK")
        hashes = {str(j.id):hashlib.sha256(j.response.encode()).hexdigest() for j in (model,second,technical_job)}
        await db.commit()
    for stage in ("sync", "threats", "swing"):
        await write(audit_db, stage, "skipped")
    await write(audit_db, "rebalance", "partial", run_id=10)
    await write(audit_db, "technical", "completed", run_id=20, summary={"final_inputs":{
        "formula":stored_capture["formula"], "rebalance_run_ids":[10], "response_hashes":hashes}})
    await write(audit_db, "actionables", "processing")
    async with audit_db.sessions() as db:
        await replay_india_score(42, db, OWNER)
        stage = (await db.scalars(select(AutoRebalanceWorkflowStage).where(AutoRebalanceWorkflowStage.stage=="actionables"))).one()
        old = deepcopy(stage.summary_json["corrected_final_v2"])
        old.pop("sizing_policy")
        row = old["rows"][0]
        assert row["action"] == "Add more" and row["estimate"]["units"] is None
        row["estimate"].update(units=11, amount=17600)
        row["formula_inputs"]["calculatedUnitsChange"] = 11
        row["formula_inputs"]["rows"][-1]["unitsChange"] = 11
        stage.summary_json = {"corrected_final_v2":old}
        await db.commit()
        first = await verify_saved_india_score(42, db, OWNER)
        assert first["verified"] and first["record"]["sizing_policy"] == "absolute-mean-v1"
        await replay_india_score(42, db, OWNER)
        new = await verify_saved_india_score(42, db, OWNER)
        assert new["verified"] and new["record"]["sizing_policy"] == "directional-v2"
        result = new["record"]["rows"][0]
        assert result["estimate"]["units"] is None and result["estimate"]["amount"] is None
        assert result["effectiveScore"] == row["effectiveScore"]
        assert new["record"]["formula"] == old["formula"]
        assert result["formula_inputs"]["detailedRationaleDenominator"] == row["formula_inputs"]["detailedRationaleDenominator"]
        assert stage.summary_json["previous_sizing_replay"] == old
        await replay_india_score(42, db, OWNER)
        assert stage.summary_json["corrected_final_v2"] == new["record"]
        bad = deepcopy(stage.summary_json)
        bad["corrected_final_v2"]["rows"][0]["estimate"]["units"] = 99
        stage.summary_json = bad
        await db.commit()
        error = await verify_saved_india_score(42, db, OWNER)
        assert not error["verified"] and "BSE:ICICIBANK estimate.units: saved 99, recomputed None" in error["reason"]


@pytest.mark.anyio
async def test_snapshot_valuation_revision_preserves_both_archives(audit_db, stored_capture):
    from test_auto_rebalance_audit_durability import OWNER
    from app.domains.runs.router import replay_india_score, verify_saved_india_score
    prompt = """[ZERODHA_THREATS]
[THREAT_CAPTURED_AT=2026-01-02T08:00:00+00:00]
- Holdings count: 1
Portfolio holdings table:
| Exchange | Stock Symbol | Settled Units | Live Price |
| --- | --- | --- | --- |
| NSE | FIXTUREEQ | 10 | 15.25 |
"""
    async with audit_db.sessions() as db:
        db.add(Job(id=31, user_id=7, prompt=prompt, response="No scored observations", provider="test", model="test",
                   status=JobStatus.COMPLETED, auto_rebalance_portfolio="india", auto_rebalance_sequence=42,
                   auto_rebalance_label="India Run #42 (Threats Scan)"))
        technical = await db.get(Run, 20)
        technical.status = JobStatus.COMPLETED
        technical.prompt += '\n[TECHNICAL_REBALANCE_SOURCES_V1]{"run_ids":[10],"job_ids":[11]}[/TECHNICAL_REBALANCE_SOURCES_V1]'
        technical.prompt += '\n[WORKFLOW_SCORECARDS_V1]{"job_id":31,"rows":[]}'
        await db.commit()
    for name in ("sync", "swing"):
        await write(audit_db, name, "skipped")
    await write(audit_db, "threats", "completed", job_id=31)
    await write(audit_db, "rebalance", "partial", run_id=10)
    await write(audit_db, "technical", "completed", run_id=20, summary={"final_inputs":{
        "formula":stored_capture["formula"], "rebalance_run_ids":[10], "response_hashes":stored_capture["response_hashes"]}})
    await write(audit_db, "actionables", "processing")
    async with audit_db.sessions() as db:
        await replay_india_score(42, db, OWNER)
        stage = (await db.scalars(select(AutoRebalanceWorkflowStage).where(AutoRebalanceWorkflowStage.stage=="actionables"))).one()
        result = await verify_saved_india_score(42, db, OWNER)
        assert result["verified"], result
        row = result["record"]["rows"][0]
        assert row["estimate"]["currentInvestmentAmount"] == 152.5
        assert row["position_valuation"]["price"] == 15.25
        previous = deepcopy(result["record"])
        previous.pop("position_policy")
        previous["rows"][0].pop("position_valuation")
        stage.summary_json = {"corrected_final_v2": previous, "previous_sizing_replay": {"version":"original"}}
        await db.commit()
        await replay_india_score(42, db, OWNER)
        assert stage.summary_json["previous_valuation_replay"] == previous
        assert stage.summary_json["previous_sizing_replay"] == {"version":"original"}
        saved = deepcopy(stage.summary_json)
        await replay_india_score(42, db, OWNER)
        assert saved == stage.summary_json


@pytest.mark.anyio
@pytest.mark.parametrize("rejected", [True, False])
async def test_failed_actionables_only_replays_confirmed_verification_rejections(audit_db, stored_capture, rejected):
    from test_auto_rebalance_audit_durability import OWNER, snapshot
    from app.domains.runs.router import replay_india_score
    async with audit_db.sessions() as db:
        technical = await db.get(Run, 20)
        technical.status = JobStatus.COMPLETED
        technical.prompt += '\n[TECHNICAL_REBALANCE_SOURCES_V1]{"run_ids":[10],"job_ids":[11]}[/TECHNICAL_REBALANCE_SOURCES_V1]'
        await db.commit()
    for stage in ('sync', 'threats', 'swing'):
        await write(audit_db, stage, 'skipped')
    await write(audit_db, 'rebalance', 'partial', run_id=10)
    await write(audit_db, 'technical', 'completed', run_id=20, summary={
        'final_inputs': {key: stored_capture[key] for key in ('formula', 'rebalance_run_ids', 'response_hashes')}})
    await write(audit_db, 'actionables', 'processing')
    reason = 'Final calculation could not be verified: unaudited setup' if rejected else 'Model request failed'
    await write(audit_db, 'actionables', 'failed', error_message=reason)
    async with audit_db.sessions() as db:
        if rejected:
            assert (await replay_india_score(42, db, OWNER))['listings'] == 1
        else:
            with pytest.raises(HTTPException, match='eligible for reconciliation'):
                await replay_india_score(42, db, OWNER)
    workflow, _, _ = await snapshot(audit_db)
    assert workflow.status == 'failed'


@pytest.mark.anyio
async def test_stage2_publication_source_ownership_and_frozen_independent_final(audit_db, monkeypatch):
    from datetime import datetime, timezone
    from app.domains.scorecards import router as cards
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot as Snapshot
    from app.infrastructure.database.base import Base
    from app.domains.scorecards.final import DEFAULT_WEIGHTS
    from unittest.mock import AsyncMock
    from contextlib import asynccontextmanager
    from app.infrastructure.database.outbox.models import OutboxMessage
    from sqlalchemy.dialects.sqlite.base import SQLiteTypeCompiler
    monkeypatch.setattr(SQLiteTypeCompiler,"visit_JSONB",SQLiteTypeCompiler.visit_JSON,raising=False)
    from app.domains.runs.use_cases import create_run
    @asynccontextmanager
    async def local_lock(*args, **kwargs):
        yield
    from app.domains.scorecards import technical_output, technical_sources, technical_v3
    from datetime import date, timedelta
    keys=["NSE:ABC"]
    days=[(date(2026,9,1)+timedelta(days=i)).isoformat() for i in range(5)]
    observations=[{"kind":"daily_bar","url":"https://example.org/chart","as_of":day+"T15:30:00+05:30",
                   "open":10,"high":11,"low":9,"close":10,"volume":100} for day in days]
    factors={k:{"value":0,"points":-50*w,"weight":w,"inputs":{},"reason":None} for k,w in technical_v3.WEIGHTS.items()}
    ledger={**technical_v3.summarize(factors),"factors":factors,"sources":{"stock":{"last_bar":observations[-1]}},
            "flags":[],"reason":"","readiness":{},"input_hash":"frozen-test"}
    research={"version":3,"listings":{keys[0]:observations},"technical":{keys[0]:ledger},"notices":[],
              "calendars":{"NSE":dict.fromkeys(days)}}
    monkeypatch.setattr(technical_sources,"collect",AsyncMock(return_value=research))
    monkeypatch.setattr(cards, "_get_redis", lambda: SimpleNamespace(aclose=AsyncMock()))
    monkeypatch.setattr(cards, "RedisLock", lambda redis: SimpleNamespace(acquire=local_lock))
    monkeypatch.setattr(create_run, "filter_recently_available_targets", AsyncMock(side_effect=lambda db,targets:(targets,[])))
    monkeypatch.setattr(create_run, "dispatch_one", AsyncMock())
    stamp = datetime(2026, 10, 1, 9, tzinfo=timezone.utc)
    async with audit_db.engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=[Snapshot.__table__, OutboxMessage.__table__]))
    async with audit_db.sessions() as db:
        db.add(Snapshot(id=1,user_id=7,captured_at=stamp,snapshot_date=stamp.date(),holdings_count=1,
                        holdings=[{"exchange":"NSE","tradingsymbol":"ABC","quantity":2,"last_price":100}]))
        await db.commit()
        body = cards.Publication(sequence=42,request_key="once",snapshot_id=1,captured_at=stamp,swing_job_ids=[])
        rev = await cards.publish("india",body,db,OWNER)
        assert (await cards.publish("india",body,db,OWNER))["id"] == rev["id"]
        assert rev["manifest"]["stocks"][0]["listing"] == "NSE:ABC"
        with pytest.raises(HTTPException) as denied:
            await cards.detail("india",rev["id"],db,SimpleNamespace(id=8))
        assert denied.value.status_code == 404
        target = {"provider":"test","model":"sample"}
        start = cards.Start(sequence=42,request_key="only-once",targets=[target,target])
        owner = SimpleNamespace(id=OWNER.id, username="fixture")
        monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
        with pytest.raises(HTTPException) as extra:
            await cards.start("india",rev["id"],"technical",start,db,owner)
        assert extra.value.status_code==422
        start=start.model_copy(update={"targets":[start.targets[0]]})
        queued = await cards.start("india",rev["id"],"technical",start,db,owner)
        assert (await cards.start("india",rev["id"],"technical",start,db,owner)) == queued
        jobs=(await db.execute(select(Job).join(RunJob,RunJob.job_id==Job.id).where(RunJob.run_id==queued["run_id"]))).scalars().all()
        assert len(jobs)==1 and create_run.dispatch_one.await_count==1
        header=technical_output.COLUMNS
        response="\n".join("|"+"|".join(row)+"|" for row in (header,["---"]*len(header),
            [keys[0],"0","Complete","Range","Held below","Trend","Volume","10","PRICE","-3"]))
        for job in jobs:
            assert job.prompt.startswith("[INDEPENDENT_SCORECARD:india:technical:")
            from app.domains.jobs.output_sources import scorecard_batch_for_job
            assert scorecard_batch_for_job(job) == {"kind":"equity_scorecard_batch_v1", "card":"technical", "listings":["NSE:ABC"], "absent_contenders":[],"technical_v3":{keys[0]:["STATUS","PRICE","BENCH"]}}
            job.status=JobStatus.COMPLETED
            job.response=response
        await db.commit()
        output=await cards.attempt_result("india",queued["id"],db,OWNER)
        assert output["status"]=="completed" and output["rows"][0]["score"]==0
        request = cards.Finalize(sequence=42,attempts={"technical":queued["id"]},weights=DEFAULT_WEIGHTS)
        result = await cards.finalize("india",rev["id"],request,db,OWNER)
        assert result["rows"][0]["final"] == 0
        assert result["rows"][0]["status"] == "Provisional"
        assert (await cards.finalize("india",rev["id"],request,db,OWNER))["id"] == result["id"]
        from app.domains.recommendation_audit.schemas import Formula
        preview = await cards.finalize("india",rev["id"],request.model_copy(update={"compare_with":Formula()}),db,OWNER)
        assert preview["comparison"][0]["Selected weights /100"] == 0

        assert (await cards.saved_policy("india",db,OWNER)) == result["policy"]
        assert (await cards.latest_final("india",42,db,OWNER))["id"] == result["id"]
        detail = await cards.detail("india",rev["id"],db,OWNER)
        assert detail["attempts"] == [{"id":queued["id"],"card":"technical","run_id":queued["run_id"]}]
        assert detail["finals"][0]["id"] == result["id"]
    from sqlalchemy.orm import selectinload
    from app.domains.runs.models import AutoRebalanceWorkflow as Workflow
    async with audit_db.sessions() as db:
        wf=await db.scalar(select(Workflow).where(Workflow.id==7001).options(selectinload(Workflow.stages)))
        assert all(not stage.stage.startswith("sc1.") for stage in wf.stages)
