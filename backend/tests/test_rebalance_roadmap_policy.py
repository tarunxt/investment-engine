from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import HTTPException
import pytest

from app.domains.runs.models import AutoRebalanceWorkflow
from app.domains.scorecards import rebalance_policy as policy, rebalance_progress, router, storage
from test_auto_rebalance_audit_durability import anyio_backend, audit_db


def candidate_gate(tmp_path, monkeypatch, *, current):
    path = tmp_path / "promotion.json"
    report = {
        "schema": 1, "method": policy.VERSION, "provenance": "observed",
        "generated_at": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
        "cohorts": {"india:og": {
            "passed": True, "candidate_version": policy.VERSION, "candidate_route": "lean-v1", "candidate_challenger": None,
            "checks": dict.fromkeys(policy.GATES, True),
            "holdout_cases": 15, "market_holdout_cases": 15, "same_coverage_cost_cases": 15,
            "reviewed_rows": 74, "warm_74_cases": 10, **current,
        }},
    }
    path.write_text(json.dumps({"promotion": report}))
    monkeypatch.setenv("CREDX_REBALANCE_PROMOTION_REPORT", str(path))
    monkeypatch.setenv("CREDX_REBALANCE_CANARY_COHORTS", "india:og")
    monkeypatch.setenv("CREDX_REBALANCE_CANARY_OWNERS", "7")
    return path


def test_rebalance_policy_limits_candidate_to_validated_market_strategy_owner(tmp_path, monkeypatch):
    candidate_gate(tmp_path, monkeypatch, current={})
    selected = policy.resolve("india", "og", 7, profile="Moderately aggressive / 3–6 months")
    assert selected["mode"] == "candidate"
    assert policy.batch_options(selected) == {
        "rebalance_route": "lean-v1", "rebalance_request_limit": 12,
        "rebalance_profile": "Moderately aggressive / 3–6 months",
        "rebalance_horizon_weeks": [13, 26],
    }
    assert policy.resolve("india", "bfs", 7)["mode"] == "shadow"
    assert policy.resolve("us", "og", 7)["mode"] == "shadow"
    assert policy.resolve("india", "og", 8)["mode"] == "shadow"
    assert policy.resolve("india", "og", 7, requested="shadow")["mode"] == "shadow"
    assert policy.resolve("india", None, 7) is None
    with pytest.raises(ValueError, match="frozen Stage 2"):
        policy.resolve("india", None, 7, requested="candidate")
    monkeypatch.setenv("CREDX_REBALANCE_CANARY_COHORTS", "")
    assert policy.resolve("india", "og", 7)["mode"] == "shadow"


@pytest.mark.parametrize("invalid", [
    {"checks": {}}, {"passed": False}, {"holdout_cases": True},
    {"warm_74_cases": 0}, {"market_holdout_cases": 14}, {"candidate_version": "outdated"},
    {"candidate_route": "incumbent"}, {"candidate_challenger": "deepseek-v4-pro"},
])
def test_rebalance_policy_does_not_promote_failed_or_incomplete_gates(tmp_path, monkeypatch, invalid):
    candidate_gate(tmp_path, monkeypatch, current=invalid)
    assert policy.resolve("india", "og", 7)["mode"] == "shadow"
    with pytest.raises(ValueError, match="promotion"):
        policy.resolve("india", "og", 7, requested="candidate")


@pytest.mark.anyio
@pytest.mark.parametrize("market, portfolio, listing", [
    ("india", "india", "NSE:EXAMPLE"), ("us", "indmoney_us", "NASDAQ:EXAMPLE"),
])
async def test_read_only_shadow_preserves_incumbent_without_provider_calls(audit_db, monkeypatch, market, portfolio, listing):
    owner = SimpleNamespace(id=7)
    cutoff = "2026-12-02T16:00:00+00:00"
    extra = listing.split(":")[0] + ":EXTRA"
    rows = [{"listing": listing, "score": 77.0, "coverage": "Partial", "raw_rows": [{"unused": "legacy detail"}]}]
    projector = lambda manifest, jobs, research, mode: {
        "rows": [{"listing": listing, "score": 0, "rubric_shadow": {"score": 52.0}},
                 {"listing": extra, "score": None, "rubric_shadow": {"score": None}}], "rubric_version": "fixture",
    }
    monkeypatch.setattr(rebalance_progress, "project_records", projector)
    calls = AsyncMock(side_effect=AssertionError("No provider dispatch on read"))
    monkeypatch.setattr(router.CreateRunUseCase, "execute", calls)
    async with audit_db.sessions() as db:
        workflow = AutoRebalanceWorkflow(user_id=owner.id, portfolio=portfolio, sequence=2, label="Fixture")
        db.add(workflow)
        await db.flush()
        m = {"market": market, "as_of": cutoff, "stocks": [{"listing": listing}, {"listing": extra}]}
        revision = await storage.append(db, workflow.id, "revision", "test", {"manifest": m, "digest": "m"})
        research = {"version": 4, "packets": {listing: {"price": 22}}}
        packet = await storage.append(db, workflow.id, "packet", "p", {"research": research}, revision_id=revision.id)
        attempt = await storage.append(db, workflow.id, "attempt", "rebalance/test", {
            "card": "rebalance", "settings": {"packet_id": packet.id},
            "result": {"card": "rebalance", "rebalance_version": 2, "rows": rows},
        }, revision_id=revision.id)
        await db.commit()
        view = await router.rebalance_shadow(portfolio, attempt.id, db, owner)
        assert view["rows"] == [{**rows[0], "rubric_shadow": {"score": 52.0}}]
        assert view["shadow_receipt"]["paid_requests"] == 0
        assert view["rebalance_policy"]["market"] == market
        compact = await router.rebalance_shadow(portfolio, attempt.id, db, owner, view="compact")
        assert compact["id"] == attempt.id and compact["revision_id"] == revision.id
        assert compact["shadow_receipt"] == view["shadow_receipt"]
        assert compact["rows"] == [
            {"listing": listing, "score": 77.0, "action": None,
             "coverage": "Partial", "rubric_shadow": {"score": 52.0}},
            {"listing": extra, "score": None, "action": None,
             "coverage": "Unassessed", "rubric_shadow": {"score": None}},
        ]
        assert "model_tables" not in compact
        assert attempt.result_json["rows"] == rows
        with pytest.raises(HTTPException) as missing:
            await router.rebalance_shadow(portfolio, attempt.id, db, SimpleNamespace(id=8))
        assert missing.value.status_code == 404
    calls.assert_not_called()
