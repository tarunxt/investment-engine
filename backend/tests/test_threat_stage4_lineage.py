from types import SimpleNamespace

import pytest

from app.domains.scorecards import router, storage
from app.domains.scorecards.basket_preview import latest_basket, recovered_basket_preview, us_basket_preview
from app.domains.scorecards.coverage import available
from app.domains.scorecards.market_policy import ThreatStage4Policy, threat_stage4
from app.domains.scorecards.prompts import CATEGORIES
from app.domains.scorecards.threat_lineage import admitted_rows, final_threats
from test_auto_rebalance_audit_durability import anyio_backend, audit_db


OLD = "2026-12-01T10:00:00+00:00"
CURRENT = "2026-12-02T10:00:00+00:00"


def evidence(impact, disposition="Accepted"):
    return {"Impact": impact, "Disposition": disposition, "As of": "2026-12-01",
            "Source": "https://example.org/filing"}


async def save(db, workflow, revision, key, card, rows, status, **fields):
    output = await storage.append(db, workflow, "attempt", key, {"card": card,
        "result": {"status": status, "rows": rows, "scored": sum(r["score"] is not None for r in rows), **fields}},
        revision_id=revision.id)
    output.row.status = status
    return output


@pytest.mark.anyio
@pytest.mark.parametrize(("portfolio", "listing"), [("india", "NSE:A"), ("indmoney_us", "NASDAQ:A")])
async def test_terminal_assessment_is_visible_without_stage4_score(audit_db, portfolio, listing):
    async with audit_db.sessions() as db:
        parent = await db.get(storage.Workflow, 7001)
        parent.portfolio = portfolio
        stock = {"listing": listing, "units": 0, "settled": 0}
        revision = await storage.append(db, parent.id, "revision", "source", {"digest": "fixture", "manifest": {
            "market": "india" if portfolio == "india" else "us", "as_of": CURRENT,
            "stocks": [stock], "snapshot_at": OLD, "snapshot_id": 1,
        }})
        threat = await save(db, parent.id, revision, "threat", "threats", [{"listing": listing,
            "score": None, "coverage": "Unassessed", "assessed": 1,
            "evidence": [evidence(5), evidence(5, "Excluded: Source unknown")],
        }], "unassessed", threat_counts={"expected": 1, "assigned": 1, "returned": 1,
            "verified_cells": 1, "scored": 0, "complete": 0, "jobs_passed": 1})
        technical = await save(db, parent.id, revision, "tech", "technical", [
            {"listing": listing, "score": 60, "coverage": "Complete"},
        ], "completed")
        rows = [{**stock, "scores": {"threats": None, "technical": 60}, "action": "Hold", "trade_eligible": False}]
        result = await final_threats(db, parent.id, revision, rows, {"weights": {"threats": 10}}, None)
        assert result["assessment_output_id"] == threat.id
        assert result["scoring_output_id"] is None and result["available_weight"] == 0
        assert result["assessment_freshness"] == "current"
        assert rows[0]["threats"]["severe"] and rows[0]["threats"]["effective_weight"] == 0
        assert rows[0]["threats"]["verified_categories"] == 1
        assert rows[0]["action"] == "Hold" and not rows[0]["trade_eligible"]
        coverage = (await available(db, parent.user_id, portfolio, parent.sequence))["cards"]["threats"]
        assert coverage["threat_returned"] == 1 and coverage["threat_counts"]["verified_cells"] == 1
        basket = await (latest_basket(db, parent.user_id, {"technical", "threats"}) if portfolio == "india"
                        else us_basket_preview(db, parent.user_id, parent.sequence))
        assert basket["threats"]["assessment_output_id"] == threat.id
        assert basket["rows"][0]["threats"]["severe"]
        final = await router.finalize(portfolio, revision.id, router.Finalize(
            sequence=parent.sequence, attempts={"technical": technical.id},
            weights={"technical": 80, "threats": 20, "rebalance": 0, "pairwise": 0},
            redistribute_unavailable=True,
        ), db, SimpleNamespace(id=parent.user_id))
        assert final["attempts"] == {"technical": technical.id}
        assert final["rows"][0]["final"] == 60
        assert final["threats"]["assessment_output_id"] == threat.id
        assert (await available(db, parent.user_id, portfolio, parent.sequence))["final_summary"]["threats"] == final["threats"]


def test_older_basket_cannot_attach_score_to_reused_listing_or_future_cutoff():
    old_a = {"listing": "NSE:A", "isin": "INE000000001"}
    old_b = {"listing": "NSE:B", "isin": "INE000000002"}
    revision = SimpleNamespace(id=1, manifest={"as_of": OLD, "stocks": [old_a, old_b]})
    assessment = SimpleNamespace(result_json={"rows": [
        {"listing": "NSE:A", "score": 33}, {"listing": "NSE:B", "score": 22},
    ]})
    stocks = {"NSE:A": ({**old_a, "isin": "INE000000003"}, 2), "NSE:B": (old_b, 2)}
    assert admitted_rows(assessment, revision, stocks, {2: CURRENT})["rows"] == [
        {"listing": "NSE:B", "score": 22},
    ]
    assert admitted_rows(assessment, revision, stocks, {2: "2026-11-30T10:00:00Z"})["rows"] == []


@pytest.mark.anyio
async def test_india_preview_labels_score_from_before_latest_unscored_assessment(audit_db, monkeypatch):
    async with audit_db.sessions() as db:
        parent = await db.get(storage.Workflow, 7001)
        stock = {"listing": "NSE:A", "isin": "INE000000001", "settled": 0, "units": 0}
        older = await storage.append(db, parent.id, "revision", "older", {"manifest": {
            "market": "india", "as_of": OLD, "stocks": [stock],
        }})
        scored = await save(db, parent.id, older, "older", "threats", [
            {"listing": stock["listing"], "score": 81, "coverage": "Complete"},
        ], "completed")
        latest = await storage.append(db, parent.id, "revision", "latest", {"manifest": {
            "market": "india", "as_of": CURRENT, "stocks": [stock],
        }})
        assessment = await save(db, parent.id, latest, "latest", "threats", [
            {"listing": stock["listing"], "score": None, "coverage": "Unassessed",
             "assessed": 1, "evidence": [evidence(5)]},
        ], "unassessed")
        preview = await latest_basket(db, parent.user_id, {"threats"})
        assert preview["threats"]["assessment_output_id"] == assessment.id
        assert preview["threats"]["assessment_freshness"] == "current"
        assert preview["threats"]["scoring_output_id"] == scored.id
        assert preview["threats"]["scoring_freshness"] == "carried"
        assert preview["rows"][0]["threats"]["severe"]
        monkeypatch.setenv("CREDX_THREATS_STRICT_CARRY_MARKETS", "india")
        monkeypatch.setenv("CREDX_THREATS_CARRY_HOURS", "12")
        strict = await latest_basket(db, parent.user_id, {"threats"})
        assert strict["threats"]["scoring_output_id"] is None
        assert strict["threats"]["scoring_excluded_reason"] == "no_eligible_scoring_rows"
        assert strict["rows"][0]["final"] is None and strict["rows"][0]["threats"]["severe"]


@pytest.mark.anyio
@pytest.mark.parametrize(("portfolio", "listing"), [("india", "NSE:A"), ("indmoney_us", "NASDAQ:A")])
async def test_technical_recovery_keeps_final_threats_assessment_pinned(audit_db, portfolio, listing):
    async with audit_db.sessions() as db:
        parent = await db.get(storage.Workflow, 7001)
        parent.portfolio = portfolio
        revision = await storage.append(db, parent.id, "revision", "mixed", {"digest": "mixed", "manifest": {
            "market": "india" if portfolio == "india" else "us", "as_of": CURRENT,
            "stocks": [{"listing": listing, "units": 0, "settled": 0}],
        }})
        threat_row = {"listing": listing, "score": None, "coverage": "Unassessed", "assessed": 1}
        threat = await save(db, parent.id, revision, "initial-threat", "threats",
                            [{**threat_row, "evidence": [evidence(5)]}], "unassessed")
        technical = await save(db, parent.id, revision, "initial-tech", "technical", [
            {"listing": listing, "score": 60, "coverage": "Complete"},
        ], "completed")
        owner = SimpleNamespace(id=parent.user_id)
        final = await router.finalize(portfolio, revision.id, router.Finalize(
            sequence=parent.sequence, attempts={"technical": technical.id},
            weights={"technical": 80, "threats": 20, "rebalance": 0, "pairwise": 0},
            redistribute_unavailable=True,
        ), db, owner)
        await save(db, parent.id, revision, "latest-threat", "threats", [threat_row], "unassessed")
        updated = await save(db, parent.id, revision, "recovered-tech", "technical", [
            {"listing": listing, "score": 70, "coverage": "Complete"},
        ], "completed")
        updated.row.summary_json = {**updated.data, "recovered_from": technical.id}
        await db.flush()
        pinned = await storage.lookup(db, owner.id, portfolio, "final", final["id"])
        preview = await recovered_basket_preview(db, pinned, owner.id, portfolio)
        assert preview["threats"]["assessment_output_id"] == threat.id
        assert preview["rows"][0]["threats"]["severe"]
        assert preview["rows"][0]["final"] == 70
        assert not preview["rows"][0]["trade_eligible"]


@pytest.mark.parametrize(("listing", "identity"), [
    ("NSE:A", {"isin": "INE000000001"}),
    ("NASDAQ:A", {"identity": 'us:["exam","XNAS","common"]'}),
])
def test_strict_carry_requires_compatible_method_in_each_market(listing, identity):
    stock = {"listing": listing, **identity}
    old = SimpleNamespace(id=1, manifest={"as_of": OLD, "stocks": [stock]})
    output = SimpleNamespace(result_json={"assessment_version": 3, "threat_protocol": 1,
                                          "rows": [{"listing": listing, "score": 75}]})
    latest = {listing: (stock, 2)}
    rollout = ThreatStage4Policy(enforce_carry=True, carry_hours=24)
    assert admitted_rows(output, old, latest, {2: CURRENT}, rollout=rollout)["rows"]
    assert not admitted_rows(output, old, latest, {2: CURRENT}, rollout=rollout,
                             current_result={"assessment_version": 3})["rows"]
    assert not admitted_rows(output, old, latest, {2: "2026-12-02T10:00:01Z"}, rollout=rollout)["rows"]


def test_rollout_controls_market_and_account_independently(monkeypatch):
    monkeypatch.setenv("CREDX_THREATS_STAGE4_MARKETS", "india")
    monkeypatch.setenv("CREDX_THREATS_STAGE4_ACCOUNTS", "7")
    monkeypatch.setenv("CREDX_THREATS_SHADOW_REVIEW_MARKETS", "indmoney_us")
    assert threat_stage4("india", 7).consume
    assert not threat_stage4("india", 8).consume
    assert not threat_stage4("indmoney_us", 7).consume
    assert threat_stage4("indmoney_us", 7).shadow_review
    assert not threat_stage4("india", 7).shadow_review


@pytest.mark.anyio
@pytest.mark.parametrize(("portfolio", "listing"), [("india", "NSE:A"), ("indmoney_us", "NASDAQ:A")])
async def test_stage4_shadow_and_consumption_rollback_preserve_old_final(audit_db, monkeypatch, portfolio, listing):
    from fastapi import HTTPException

    async with audit_db.sessions() as db:
        parent = await db.get(storage.Workflow, 7001)
        parent.portfolio = portfolio
        revision = await storage.append(db, parent.id, "revision", "rollout", {"digest": "rollout", "manifest": {
            "market": "india" if portfolio == "india" else "us", "as_of": CURRENT,
            "stocks": [{"listing": listing, "units": 0, "settled": 0}],
            "snapshot_id": 12, "snapshot_at": OLD,
        }})
        threat_row = {"listing": listing, "score": 20, "coverage": "Partial", "assessed": 3,
                      "evidence": [evidence(5)], "categories": dict(zip(CATEGORIES, [100, 20, 10]))}
        threat = await save(db, parent.id, revision, "risk", "threats", [threat_row], "partial",
                            revision_id=revision.id, as_of=CURRENT)
        technical = await save(db, parent.id, revision, "tech", "technical", [
            {"listing": listing, "score": 60, "coverage": "Complete"},
        ], "completed")
        owner = SimpleNamespace(id=parent.user_id)
        request = router.Finalize(
            sequence=parent.sequence, attempts={"technical": technical.id, "threats": threat.id},
            weights={"technical": 50, "threats": 50, "rebalance": 0, "pairwise": 0},
            redistribute_unavailable=True,
        )
        incumbent = await router.finalize(portfolio, revision.id, request, db, owner)
        monkeypatch.setenv("CREDX_THREATS_SHADOW_REVIEW_MARKETS", portfolio)
        shadow = await router.finalize(portfolio, revision.id, request, db, owner)
        assert incumbent["rows"][0]["final"] == shadow["rows"][0]["final"] == 40
        assert incumbent["rows"][0]["trade_eligible"] == shadow["rows"][0]["trade_eligible"]
        assert shadow["rows"][0]["threats"]["shadow_review"] == {
            "reason": "severe_verified_event", "known_risk_floor": 75, "known_risk_ceiling": 100,
        }
        monkeypatch.setenv("CREDX_THREATS_STAGE4_ACCOUNTS", str(owner.id + 1))
        rolled_back = await router.finalize(portfolio, revision.id, request, db, owner)
        assert rolled_back["rows"][0]["final"] == 60
        assert rolled_back["attempts"] == {"technical": technical.id}
        assert rolled_back["threats"]["scoring_excluded_reason"] == "stage4_consumption_disabled"
        basket = await (latest_basket(db, owner.id, {"threats"}) if portfolio == "india"
                        else us_basket_preview(db, owner.id, parent.sequence))
        assert basket["threats"]["assessment_output_id"] == threat.id
        assert basket["threats"]["scoring_output_id"] is None
        assert basket["rows"][0]["threats"]["severe"]
        assert (await router.saved_final(portfolio, incumbent["id"], db, owner))["rows"][0]["final"] == 40
        threat.row.summary_json = {**threat.data, "result": {**threat.result_json, "as_of": "2026-12-02T10:00:01Z"}}
        await db.flush()
        with pytest.raises(HTTPException, match="frozen cutoff"):
            await router.finalize(portfolio, revision.id, request, db, owner)


@pytest.mark.anyio
@pytest.mark.parametrize(("portfolio", "listing"), [("india", "NSE:A"), ("indmoney_us", "NASDAQ:A")])
async def test_manual_final_accepts_same_revision_threats_from_other_workflow(audit_db, portfolio, listing):
    from fastapi import HTTPException

    async with audit_db.sessions() as db:
        workflow = await db.get(storage.Workflow, 7001)
        workflow.portfolio = portfolio
        other = storage.Workflow(user_id=workflow.user_id, portfolio=portfolio, sequence=43, label="Later rerun")
        db.add(other)
        revision = await storage.append(db, workflow.id, "revision", "pinned", {"digest": "pinned", "manifest": {
            "market": "india" if portfolio == "india" else "us", "as_of": CURRENT,
            "stocks": [{"listing": listing, "units": 0, "settled": 0}],
        }})
        result = await save(db, other.id, revision, "other-threats", "threats", [
            {"listing": listing, "score": 68, "coverage": "Complete"},
        ], "completed", revision_id=revision.id, as_of=CURRENT)
        owner = SimpleNamespace(id=workflow.user_id)
        request = router.Finalize(
            sequence=workflow.sequence, attempts={"threats": result.id},
            weights={"technical": 0, "threats": 100, "rebalance": 0, "pairwise": 0},
        )
        manual = await router.finalize(portfolio, revision.id, request, db, owner)
        assert manual["attempts"] == {"threats": result.id}
        assert manual["rows"][0]["final"] == 68
        assert manual["threats"]["scoring_output_id"] == result.id
        with pytest.raises(HTTPException, match="same Stage 2 revision|use this Stage 2 revision"):
            await router.finalize(portfolio, revision.id, request.model_copy(update={"redistribute_unavailable": True}),
                                  db, owner)
        result.row.summary_json = {**result.data, "result": {**result.result_json, "as_of": "2026-12-02T10:00:01Z"}}
        await db.flush()
        with pytest.raises(HTTPException, match="frozen cutoff"):
            await router.finalize(portfolio, revision.id, request, db, owner)
