import json
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.domains.auth.models import User
from app.domains.jobs.models import Job
from app.domains.runs.models import Run, RunJob
from app.domains.scorecards import coverage, final_recovery, pair_evidence, pair_plan, pair_work, router, storage
from test_auto_rebalance_audit_durability import anyio_backend, audit_db
from test_pairwise_recovery import votes

CUTOFF = "2026-12-02T20:00:00+00:00"


def fixture(venue, market, size=8):
    keys = [f"{venue}:S{i}" for i in range(size)]
    manifest = {
        "market": market, "sequence": 42, "as_of": CUTOFF, "evidence": [],
        "stocks": [{"listing": key, "origin": "holding", "units": 1, "settled": 1} for key in keys],
    }
    research = {
        "version": 2, "as_of": CUTOFF,
        "packets": {key: {"features": {"return_5_pct": 0}, "sources": {
            "1": {"url": f"https://example.test/{key}", "as_of": CUTOFF, "kind": "daily_bar"},
        }} for key in keys},
    }
    return keys, manifest, research


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio,venue,market", [("india", "NSE", "india"), ("indmoney_us", "NASDAQ", "us")])
async def test_active_pairwise_projects_all_stocks_and_repairs_only_lost_batch(audit_db, monkeypatch, portfolio, venue, market):
    keys, manifest, research = fixture(venue, market)
    dispatched = []

    async def dispatch(use_case, command):
        db = use_case._session
        attempt = await storage.lookup(db, 7, portfolio, "attempt", command.scorecard_attempt_id)
        run = Run(user_id=7, prompt="fixture", prompt_preview="fixture", status="processing")
        db.add(run)
        await db.flush()
        attempt.row.run_id = run.id
        linked = []
        # Reverse insertion to prove the linkage uses an explicit receipt, not ID order.
        for i in reversed(range(len(command.batch_prompts))):
            context = command.scorecard_batches[i]
            pairs = context["scorecard_batch"]["pairs_v2"]
            prompt = command.batch_prompts[i]
            response = "\n".join(json.dumps([n, "T", "M", 1, 1] if "[PAIR_RECORDS_V3]" in prompt else
                                             [n, "TIE", "Synthetic tie", ["1"], ["1"]])
                                 for n in range(1, len(pairs) + 1))
            job = Job(user_id=7, provider="deepseek", model="fixture", auto_rebalance_portfolio=portfolio,
                      prompt=prompt, response=response if i == 0 else None, request_context_json=context,
                      status="completed" if i == 0 else "pending")
            db.add(job)
            await db.flush()
            link = RunJob(run_id=run.id, job_id=job.id, stage=1)
            db.add(link)
            await db.flush()
            linked.append(link.id)
        dispatched.append((linked, attempt.data["settings"]["assignments"]))
        await db.commit()
        return run

    monkeypatch.setattr(router.CreateRunUseCase, "execute", dispatch)
    monkeypatch.setattr(router, "_get_redis", lambda: AsyncMock())
    async with audit_db.sessions() as db:
        workflow = await db.get(storage.Workflow, 7001)
        workflow.portfolio = portfolio
        rev = await storage.append(db, workflow.id, "revision", "market-revision",
                                   {"manifest": manifest, "digest": "market-revision"})
        await storage.append(db, workflow.id, "packet", "pairwise-v3", {"research": research}, revision_id=rev.id)
        user = await db.get(User, 7)
        request = router.Start(sequence=42, request_key="fixture", targets=[{"provider": "deepseek", "model": "fixture"}])
        queued = await router.start_scorecard(portfolio, rev.id, "pairwise", request, db, user)
        work = await db.scalar(select(storage.Stage).where(storage.of_kind("pair_work", rev.id)))
        assert work is not None  # No explicit budget or incomplete inputs.
        receipt = await storage.lookup(db, user.id, portfolio, "attempt", queued["id"])
        assert len(receipt.data["preview"]["rows"]) == len(keys)
        assert (await coverage.available(db, user.id, portfolio, 42))["cards"]["pairwise"]["preview"]
        preview = await router.attempt_result(portfolio, queued["id"], db, user)
        assert preview["status"] == "processing"
        assert preview["completed"] == 1
        assert [row["listing"] for row in preview["rows"]] == keys
        assert preview["pair_counts"]["judged"] == 24

        await db.delete(await db.get(RunJob, dispatched[0][0][0]))
        (await db.get(Run, queued["run_id"])).status = "completed"
        await db.commit()
        partial = await router.attempt_result(portfolio, queued["id"], db, user)
        assert partial["status"] == "partial"
        assert partial["completed"] == 1
        assert partial["pair_counts"]["judged"] == 24
        assert [d["code"] for d in partial["batch_diagnostics"]] == ["assignment_missing"]
        await pair_work.advance(db, work.id)
        assert len(dispatched) == 2
        assert dispatched[1][1][0][1] == [tuple(pair) for pair in dispatched[0][1][1][1]]


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio,venue,market", [("india", "NSE", "india"), ("indmoney_us", "NASDAQ", "us")])
async def test_saved_preview_without_pairwise_adopts_only_its_recovery_descendant(audit_db, portfolio, venue, market):
    keys, manifest, research = fixture(venue, market)
    async with audit_db.sessions() as db:
        workflow = await db.get(storage.Workflow, 7001)
        workflow.portfolio = portfolio
        rev = await storage.append(db, workflow.id, "revision", "stage-four", {"manifest": manifest, "digest": "stage-four"})
        user = await db.get(User, 7)
        technical = await storage.append(db, workflow.id, "attempt", "technical/workflow-42", {
            "card": "technical", "result": {"rows": [
                {"listing": key, "score": 80, "coverage": "Complete"} for key in keys
            ]},
        }, revision_id=rev.id)
        technical.row.status = "completed"
        pair = await storage.append(db, workflow.id, "attempt", "pairwise/workflow-42",
                                    {"card": "pairwise", "settings": {}}, revision_id=rev.id)
        pair_evidence.finish(pair_plan.project_plan(manifest, research, "full", {"errors": []}), pair, research, rev.id)
        first = await router.finalize(portfolio, rev.id, router.Finalize(
            sequence=42, attempts={"technical": technical.id}, pending_cards=["pairwise"],
            weights={"rebalance": 0, "technical": 50, "threats": 0, "pairwise": 50}, redistribute_unavailable=True,
        ), db, user)
        assert first["pending_pairwise_id"] == pair.id
        assert first["attempts"] == {"technical": technical.id}
        complete = pair_plan.project_plan(manifest, research, "full", {"errors": [], "rows": votes(keys, len(keys))})

        async def save(identity, settings):
            attempt = await storage.append(db, workflow.id, "attempt", identity,
                                           {"card": "pairwise", "settings": settings}, revision_id=rev.id)
            pair_evidence.finish(complete, attempt, research, rev.id)
            return attempt

        unrelated = await save("different-lineage", {})
        await final_recovery.refresh_pair_final(db, user, unrelated, rev, portfolio=portfolio)
        assert (await storage.latest_final(db, user.id, portfolio, 42)).id == first["id"]

        repaired = await save("continuation", {"parent": pair.id})
        await final_recovery.refresh_pair_final(db, user, repaired, rev, portfolio=portfolio)
        latest = await storage.latest_final(db, user.id, portfolio, 42)
        assert latest.id != first["id"]
        assert latest.result_json["attempts"]["pairwise"] == repaired.id
        assert latest.result_json["pending_cards"] == []
        assert (await storage.lookup(db, user.id, portfolio, "final", first["id"])).result_json["attempts"] == {
            "technical": technical.id
        }
