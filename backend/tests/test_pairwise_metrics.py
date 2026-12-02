import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.domains.api_usage.models import ApiUsageAttemptEvent
from app.domains.jobs.models import Job
from app.domains.jobs.output_sources import SOURCE_CONTEXT_KIND
from app.domains.runs.models import Run, RunJob
from app.domains.scorecards import pair_metrics, pair_progress, storage
from test_auto_rebalance_audit_durability import anyio_backend, audit_db  # noqa: F401

START = datetime(2026, 8, 10, 19, tzinfo=timezone.utc)
LAST_CLOSE = "2026-08-10T15:30:00+05:30"
COUNTS = {"mode": "full", "listings": 2, "expected": 1, "eligible": 1, "judged": 1, "carried": 0}
TARGET = {"provider": "deepseek", "model": "fixture"}


async def save_attempt(db, workflow, revision, protocol, *, offset=0, model="fixture", billed=None, edges=None):
    start = START + timedelta(minutes=offset)
    edges = edges or ("NSE:A", "NSE:B")
    assignments = [[list(edges), [list(edges)]]]
    out = await storage.append(db, workflow.id, "attempt", f"{protocol}/{offset}", {
        "card": "pairwise",
        "settings": {"targets": [{**TARGET, "model": model}], "pair_mode": "full", "packet_id": 31,
                     "assignments": assignments},
        "result": {"pair_counts": COUNTS, "attempt_cost_inr": 2.5, "rows": [{"listing": "private-results-row"}],
                   "evidence_readiness": [{"listing": listing, "ready": True, "last_session": LAST_CLOSE}
                                          for listing in edges],
                   "runtime_evidence": {key: (start + timedelta(seconds=seconds)).isoformat()
                                        for key, seconds in [("preview_at", 1), ("scored_at", 20), ("terminal_at", 30)]}},
    }, revision_id=revision.id)
    run = Run(user_id=workflow.user_id, prompt="fixture", prompt_preview="fixture", status="completed",
              auto_rebalance_portfolio=workflow.portfolio)
    job = Job(user_id=workflow.user_id, auto_rebalance_portfolio=workflow.portfolio, provider="deepseek", model=model,
              prompt=f"[PAIR_RECORDS_{protocol.upper()}] private-prompt", status="completed", estimated_cost=0.03,
              request_context_json={"kind": SOURCE_CONTEXT_KIND, "market": "india" if workflow.portfolio == "india" else "us",
                                    "scorecard_batch": {"card": "pairwise", "pair_batch_id": pair_progress.batch_id(*assignments[0])}},
              created_at=start.replace(tzinfo=None), updated_at=(start + timedelta(seconds=25)).replace(tzinfo=None))
    db.add_all([run, job])
    await db.flush()
    out.row.run_id = run.id
    out.row.status = "completed"
    out.row.created_at = start.replace(tzinfo=None)
    db.add(RunJob(run_id=run.id, job_id=job.id, stage=1))
    call = dict(attempt_id=f"call-{job.id}", user_id=workflow.user_id, job_id=job.id, actual_provider="deepseek",
                requested_provider="deepseek", phase="request", started_at=start, instrumentation_scope="fixture")
    db.add(ApiUsageAttemptEvent(**call, event_id=f"start-{job.id}", event_kind="started", status="started"))
    db.add(ApiUsageAttemptEvent(**call, event_id=f"end-{job.id}", event_kind="finished", status="completed",
                               finished_at=start + timedelta(seconds=3), latency_ms=3000, actual_model=model,
                               tariff_estimated_cost_usd=0.04, provider_billed_cost_usd=billed,
                               reported_usage={"input_tokens": 100, "cache_read_input_tokens": 25}))
    await db.flush()
    return out, job, call


@pytest.mark.anyio
async def test_metrics_preserve_billing_gaps_and_match_exact_frozen_work(audit_db):
    async with audit_db.sessions() as db:
        workflow = await db.get(storage.Workflow, 7001)
        revision = await storage.append(db, workflow.id, "revision", "frozen-a", {
            "manifest": {"as_of": START.isoformat()},
        })
        baseline, _, _ = await save_attempt(db, workflow, revision, "v2", billed=0.05)
        await save_attempt(db, workflow, revision, "v3", offset=1, model="different", billed=0.05)
        await save_attempt(db, workflow, revision, "v3", offset=2, edges=("NSE:A", "NSE:C"), billed=0.05)
        current, job, call = await save_attempt(db, workflow, revision, "v3", offset=3)
        db.add(ApiUsageAttemptEvent(**{**call, "attempt_id": "duplicate"}, event_id="duplicate-end", event_kind="finished",
                                   status="completed", finished_at=START, tariff_estimated_cost_usd=30,
                                   provider_billed_cost_usd=20, duplicate_of_attempt_id=call["attempt_id"]))
        repair = await storage.append(db, workflow.id, "attempt", "recovery", {
            **current.data, "recovered_from": current.id,
        }, revision_id=revision.id)
        repair.row.run_id = current.row.run_id
        repair.row.status = "completed"
        link = RunJob(run_id=current.row.run_id, job_id=job.id, stage=1)
        db.add(link)
        await db.commit()

        dashboard = await pair_metrics.saved_metrics(db, 7, "india")
        rows = {row["attempt_id"]: row for row in dashboard["attempts"]}
        assert rows[repair.id]["cost_attributed_to_other_attempt"] is True
        assert rows[repair.id]["provider_estimated_usd"] is None
        assert rows[current.id]["provider_calls"] == 1
        assert rows[current.id]["provider_calls_billed"] == 0
        assert rows[current.id]["provider_estimated_usd"] == 0.04
        assert rows[current.id]["provider_billed_usd"] is None
        assert rows[current.id]["job_estimated_usd"] == 0.03
        assert rows[current.id]["job_estimated_inr"] == 2.5
        assert rows[current.id]["estimated_usd_per_judgment"] == 0.03
        assert rows[current.id]["cache_read_share"] == 0.25
        assert rows[current.id]["provider_latency_p95_ms"] == 3000
        assert rows[current.id]["market_date"] == "2026-08-11"
        assert rows[baseline.id]["provider_billed_usd"] == 0.05
        assert rows[baseline.id]["provider_billing_complete"] is True
        assert len(dashboard["matched"]) == 1
        matched = dashboard["matched"][0]
        assert matched["actual_model_match"] is True
        assert matched["job_assignment_match"] is True
        assert matched["evidence_session"] == "2026-08-10"
        assert matched["evidence_cutoff_at"] == START.isoformat()
        assert matched["baseline_attempt_id"] == baseline.id
        assert matched["current_attempt_id"] == current.id
        assert matched["baseline_first_preview_seconds"] == 1
        assert matched["current_first_scored_seconds"] == 20
        assert matched["current_terminal_seconds"] == 30
        assert matched["baseline_billing_complete"] is True and matched["current_billing_complete"] is False
        assert "private" not in json.dumps(dashboard) and "NSE:" not in json.dumps(dashboard)
        assert (await pair_metrics.saved_metrics(db, 7, "india", limit=1))["history_limited"] is True


@pytest.mark.anyio
async def test_us_scope_and_unfinished_transport_do_not_infer_actual_bills(audit_db, monkeypatch):
    async with audit_db.sessions() as db:
        workflow = storage.Workflow(user_id=7, portfolio="indmoney_us", sequence=42, label="US Run #42")
        unrelated = storage.Workflow(user_id=8, portfolio="indmoney_us", sequence=42, label="Other Run #42")
        db.add_all([workflow, unrelated])
        await db.flush()
        revision = await storage.append(db, workflow.id, "revision", "frozen-us", {"manifest": {"as_of": START.isoformat()}})
        other_revision = await storage.append(db, unrelated.id, "revision", "unrelated", {"manifest": {"as_of": START.isoformat()}})
        us, job, call = await save_attempt(db, workflow, revision, "v3", billed=0.05, edges=("NASDAQ:A", "NYSE:B"))
        await save_attempt(db, unrelated, other_revision, "v3", billed=99)
        db.add(ApiUsageAttemptEvent(**{**call, "attempt_id": "retry"}, event_id="retry-start", event_kind="started",
                                   status="started", retry_of_attempt_id=call["attempt_id"]))
        db.add(ApiUsageAttemptEvent(**{**call, "attempt_id": "wrong-owner", "user_id": 8}, event_id="wrong-owner-end",
                                   event_kind="finished", status="completed", finished_at=START, provider_billed_cost_usd=95))
        await db.commit()
        rows = (await pair_metrics.saved_metrics(db, 7, "indmoney_us"))["attempts"]
        assert [row["attempt_id"] for row in rows] == [us.id]
        assert rows[0]["market_date"] == "2026-08-10"
        assert rows[0]["provider_calls"] == 2
        assert rows[0]["provider_calls_finished"] == 1
        assert rows[0]["provider_calls_billed"] == 1
        assert rows[0]["provider_calls_retried"] == 1
        assert rows[0]["provider_billed_known_usd"] == 0.05
        assert rows[0]["provider_billed_usd"] is None
        assert (await pair_metrics.saved_metrics(db, 7, "india"))["attempts"] == []
        monkeypatch.setattr(pair_metrics, "MAX_EVENT_ROWS", 1)
        cutoff = await pair_metrics.saved_metrics(db, 7, "indmoney_us")
        assert cutoff["observation_truncated"] is True
        assert cutoff["attempts"][0]["provider_billed_usd"] is None


def test_runtime_preserves_first_saved_child_score_and_counts_observed_retry_rescues():
    attempt = SimpleNamespace(data={"preview": {"runtime_evidence": {
        "preview_at": START.isoformat(), "scored_at": (START + timedelta(seconds=4)).isoformat(),
    }}})
    pairs = [["NSE:A", "NSE:B"], ["NSE:A", "NSE:C"], ["NSE:A", "NSE:D"]]

    def row(*verdicts):
        return {"listing": "NSE:A", "comparisons": [{"opponent": b, "verdict": verdict,
                 "evidence": [{"slot": 1, "result": verdict}]} for (_, b), verdict in zip(pairs, verdicts)]}

    parent = {"attempted_pairs": pairs[:2], "rows": [row("UNKNOWN", "UNKNOWN", "UNKNOWN")],
              "batch_diagnostics": [{"pairs": [pairs[1]], "code": "assignment_missing"}]}
    result = {"rows": [row("TIE", "TIE", "UNKNOWN")], "attempted_pairs": pairs, "batch_diagnostics": [],
              "pair_counts": {"judged": 2, "carried": 0}}
    pair_progress._runtime(attempt, result, terminal=True, parent=parent)
    runtime = result["runtime_evidence"]
    assert runtime["preview_at"] == START.isoformat()
    assert runtime["scored_at"] == (START + timedelta(seconds=4)).isoformat()
    assert "terminal_at" in runtime
    assert runtime["abstained"] == 1
    assert runtime["retry_rescued"] == 1


def test_refresh_cannot_infer_first_milestones_from_an_archived_scored_preview():
    attempt = SimpleNamespace(data={"preview": {"pair_counts": {"judged": 3}}})
    result = {"pair_counts": {"judged": 4}}
    pair_progress._runtime(attempt, result, preview=True)
    assert result["runtime_evidence"] == {}
