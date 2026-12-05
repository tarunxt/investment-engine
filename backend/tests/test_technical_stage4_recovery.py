from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.domains.scorecards import coverage, router, storage, technical_queue, technical_recovery
from app.domains.scorecards.final import annotate_technical_result, available_card_weights, calculate_final, policy
from app.domains.scorecards.final_recovery import recovered_outputs
from test_auto_rebalance_audit_durability import anyio_backend, audit_db
from test_auto_rebalance_audit_postgres import postgres_db


def tech_row(key, score, legacy, evidence_hash, *, notes=(), pct=100):
    evidence = {
        "input_hash": evidence_hash, "score": score, "coverage_pct": pct,
        "factors": {"Trend": {"value": score}},
    }
    return {
        "listing": key, "score": score, "legacy_score": legacy,
        "technical_v3": evidence, "coverage": "Complete" if score is not None else "Insufficient data",
        "raw_rows": list(notes), "commentary_job": 12 if notes else None,
    }


def tech_output(rows, method="legacy", **fields):
    scored = sum(row["score"] is not None for row in rows)
    return {
        "rows": rows, "scoring_version": 3, "stage4_method": method, "status": "partial",
        "scored": scored, "technical_counts": {
            "complete": scored, "provisional": 0, "insufficient": len(rows) - scored, "expected": len(rows),
        }, **fields,
    }


@pytest.mark.parametrize("market, key", [("india", "NSE:A"), ("us", "NASDAQ:A")])
def test_stage4_uses_only_the_pinned_technical_value(market, key):
    manifest = {"market": market, "stocks": [{"listing": key, "units": 0, "settled": 0}]}
    cfg = {**policy({"technical": 50, "pairwise": 50, "rebalance": 0, "threats": 0}, {}),
           "redistribute_unavailable": True}
    pair = {"rows": [{"listing": key, "score": 80, "coverage": "Complete"}]}
    frozen = tech_output([tech_row(key, 60, None, "original")])
    attempts = {"technical": frozen, "pairwise": pair}
    assert annotate_technical_result(frozen)["technical_counts"]["stage4_scored"] == 0
    assert available_card_weights(cfg, attempts)["technical"] == 0
    assert calculate_final(manifest, attempts, cfg)[0]["final"] == 80

    candidate = {**frozen, "stage4_method": "v3"}
    attempts["technical"] = candidate
    assert annotate_technical_result(candidate)["technical_counts"]["stage4_scored"] == 1
    assert calculate_final(manifest, attempts, cfg)[0]["final"] == 70

    legacy_zero = tech_output([tech_row(key, 60, 0, "original")])
    attempts["technical"] = legacy_zero
    assert annotate_technical_result(legacy_zero)["technical_counts"]["stage4_scored"] == 1
    assert calculate_final(manifest, attempts, cfg)[0]["final"] == 40


def test_evidence_recovery_retains_untouched_rows_and_new_zero_grade():
    a, b = "NYSE:A", "NASDAQ:B"
    note = {"Strongest driver": "Point-in-time factors"}
    old_a = tech_row(a, 65, 40, "stable", notes=[note])
    old_b = tech_row(b, None, None, "missing", pct=0)
    original = tech_output([old_a, old_b])
    recovered_b = tech_row(b, 38, 0, "verified")
    previous = {"technical": {a: old_a["technical_v3"], b: old_b["technical_v3"]},
                "listings": {a: ["prior-a"], b: []}}
    update = {"technical": {b: recovered_b["technical_v3"]}, "listings": {b: ["verified-b"]},
              "legacy_baselines": {b: 0}}
    merged = technical_recovery.merge_evidence(original, previous, update, {b})
    assert merged["technical"][a] == old_a["technical_v3"]
    assert merged["technical"][b] == recovered_b["technical_v3"]
    assert merged["listings"] == {a: ["prior-a"], b: ["verified-b"]}
    assert merged["legacy_baselines"] == {a: 40, b: 0}
    assert merged["carried_comments"] == {a: (note, 12)}
    assert original["rows"][1]["legacy_score"] is None


@pytest.mark.anyio
async def test_refresh_technical_final_reuses_published_scores_and_preserves_the_prior_final(audit_db, monkeypatch):
    owner = SimpleNamespace(id=7)
    a, b, c = "NSE:FIXTUREA", "NSE:FIXTUREB", "NSE:FIXTUREC"
    weights = {"technical": 40, "rebalance": 60, "threats": 0, "pairwise": 0}
    async with audit_db.sessions() as db:
        workflow = await db.get(storage.Workflow, 7001)
        workflow.status = "partial"
        revision = await storage.append(db, workflow.id, "revision", "stage-2", {
            "manifest": {"market": "india", "stocks": [
                {"listing": key, "settled": 0, "units": 0} for key in (a, b, c)
            ]}, "digest": "frozen-stage-2",
        })

        async def save_output(card, name, result):
            attempt = await storage.append(db, workflow.id, "attempt", name, {
                "card": card, "result": result,
            }, revision_id=revision.id)
            attempt.row.status = "partial"
            return attempt

        incumbent = await save_output("technical", "five-candle", tech_output([
            tech_row(a, 78.5, 100 * 4 / 6, "entry"),
            tech_row(b, None, None, "pending", pct=0),
            tech_row(c, None, None, "missing", pct=0),
        ]))
        published = await save_output("technical", "better-market-evidence", tech_output([
            tech_row(a, 78.5, None, "entry"), tech_row(b, 54.2, None, "recovered"),
            tech_row(c, None, None, "missing", pct=0),
        ]))
        rebalance = await save_output("rebalance", "rebalance", {"rows": [
            {"listing": key, "score": 60, "coverage": "Complete"} for key in (a, b, c)
        ]})
        monkeypatch.setenv("CREDX_INDIA_TECHNICAL_STAGE4", "false")
        original = await router.finalize("india", revision.id, router.Finalize(
            sequence=42, attempts={"technical": incumbent.id, "rebalance": rebalance.id},
            weights=weights, formula_version="coverage-adjusted-v1", redistribute_unavailable=True,
        ), db, owner)
        receipt = storage.Stage(workflow_id=workflow.id, stage="actionables", status="partial", summary_json={
            "frozen_final": {"schema": original["schema"], "final_id": original["id"], "workflow_sequence": 42},
        })
        db.add(receipt)
        await db.commit()

        monkeypatch.delenv("CREDX_INDIA_TECHNICAL_STAGE4")
        final = await router.refresh_technical_final(original["id"], db, owner)
        assert final["id"] != original["id"]
        assert final["revision_id"] == revision.id
        assert final["policy"]["weights"] == weights
        assert final["attempts"]["rebalance"] == rebalance.id
        technical = await storage.lookup(db, owner.id, "india", "attempt", final["attempts"]["technical"])
        assert technical.data["technical_score_source_id"] == published.id
        assert technical.result_json["technical_counts"]["stage4_scored"] == 2
        original_rows = {row["listing"]: row for row in original["rows"]}
        assert original_rows[a]["scores"]["technical"] == pytest.approx(66.66667)
        assert original_rows[b]["scores"]["technical"] is None
        rows = {row["listing"]: row for row in final["rows"]}
        assert rows[a]["scores"]["technical"] == rows[a]["score_details"]["technical"]["used"] == 78.5
        assert rows[a]["final"] == pytest.approx(67.4)
        assert rows[b]["scores"]["technical"] == 54.2
        assert rows[c]["scores"]["technical"] is None
        assert receipt.summary_json["frozen_final"]["final_id"] == final["id"]
        assert (await router.saved_final("india", original["id"], db, owner))["rows"] == original["rows"]
        assert published.result_json["stage4_method"] == "legacy"
        assert await router.refresh_technical_final(final["id"], db, owner) == final
        with pytest.raises(HTTPException, match="A newer final"):
            await router.refresh_technical_final(original["id"], db, owner)


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio, key", [("india", "NSE:A"), ("indmoney_us", "NASDAQ:A")])
async def test_board_exposes_effective_coverage_and_compatible_descendants(audit_db, portfolio, key):
    async with audit_db.sessions() as db:
        workflow = await db.get(storage.Workflow, 7001)
        workflow.portfolio = portfolio
        revision = await storage.append(db, workflow.id, "revision", "tech-method", {"manifest": {"stocks": [{}]}})

        async def publish(name, score, legacy=None, method="legacy", **lineage):
            result = tech_output([tech_row(key, score, legacy, name)], method)
            item = await storage.append(db, workflow.id, "attempt", name, {
                "card": "technical", "result": result, **lineage,
            }, revision_id=revision.id)
            item.row.status = "completed"
            await db.commit()
            return item

        base = await publish("base", 60)
        board = (await coverage.available(db, 7, portfolio, 42))["cards"]["technical"]
        assert board["covered"] == 1 and board["technical_counts"]["stage4_scored"] == 0
        assert board["technical_counts"]["stage4_method"] == "legacy"
        assert (await coverage.available(db, 7, portfolio, 42, technical_only=True))["cards"] == {"technical": board}
        commentary = await publish("commentary", 60, 0, technical_evidence_id=base.id)
        await publish("regressive", 60, technical_evidence_id=base.id)
        selected = await recovered_outputs(db, workflow.id, revision.id, {"technical": base})
        assert selected["technical"].id == commentary.id
        board = (await coverage.available(db, 7, portfolio, 42))["cards"]["technical"]
        assert board["output_id"] == commentary.id and board["technical_counts"]["stage4_scored"] == 1
        assert (await coverage.technical_catalogue(db, 7, portfolio, [42]))[42]["output_id"] == commentary.id
        assert base.result_json["rows"][0]["legacy_score"] is None


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio, venue", [("india", "NSE"), ("indmoney_us", "NASDAQ")])
async def test_postgres_technical_projection_survives_historical_shapes(postgres_db, portfolio, venue):
    from types import SimpleNamespace
    from app.domains.scorecards.router import workflow_technical_coverage

    expected = 74 if portfolio == "india" else 18
    method = "legacy" if portfolio == "india" else "v3"
    listings = [f"{venue}:EQUITY{index}" for index in range(expected)]
    async with postgres_db.sessions() as db:
        workflow = await db.get(storage.Workflow, 7001)
        workflow.portfolio = portfolio
        revision = await storage.append(db, workflow.id, "revision", "stage2", {
            "manifest": {"stocks": [{"listing": key} for key in listings]},
        })
        base = await storage.append(db, workflow.id, "attempt", "old-tech", {
            "card": "technical", "result": tech_output([tech_row(listings[0], None, None, "old", pct=0)]),
        }, revision_id=revision.id)
        complete = await storage.append(db, workflow.id, "attempt", "recovered-tech", {
            "card": "technical", "result": annotate_technical_result(tech_output([
                tech_row(key, 60 if index else 0, None, f"recovered-{index}")
                for index, key in enumerate(listings)
            ], method, jobs=0)),
        }, revision_id=revision.id)
        await storage.append(db, workflow.id, "attempt", "old-threats", {
            "card": "threats", "result": {"rows": None},
        }, revision_id=revision.id)
        await storage.append(db, workflow.id, "attempt", "other-threats", {
            "card": "threats", "result": {"rows": [{"score": 20, "raw_rows": None}], "threat_diagnostics": {"usable": 1}},
        }, revision_id=revision.id)
        await storage.append(db, workflow.id, "attempt", "old-pairs", {
            "card": "pairwise", "settings": {}, "result": {"rows": [{"valid": "unknown"}, {"valid": 0}]},
        }, revision_id=revision.id)
        final = await storage.append(db, workflow.id, "final", "original", {
            "result": {"attempts": {"technical": base.id}, "rows": None},
        }, revision_id=revision.id)
        await db.commit()

        saved = await workflow_technical_coverage(portfolio, 42, db, SimpleNamespace(id=7))
        assert saved["revision_id"] == revision.id
        assert saved["listing_count"] == expected
        assert set(saved["cards"]) == {"technical"}
        technical = saved["cards"]["technical"]
        assert technical["output_id"] == complete.id
        assert technical["used_output_id"] == base.id
        assert technical["final_id"] == final.id
        assert technical["run_id"] is None
        assert technical["covered"] == technical["expected"] == expected
        assert technical["technical_counts"]["stage4_scored"] == (0 if method == "legacy" else expected)
        assert technical["technical_counts"]["jobs_dispatched"] == 0
        assert (await coverage.available(db, 7, portfolio, 42))["cards"]["technical"] == technical
        assert (await coverage.technical_catalogue(db, 7, portfolio, [42]))[42]["output_id"] == complete.id
        assert await workflow_technical_coverage(portfolio, 42, db, SimpleNamespace(id=8)) == {"revision_id": None, "cards": {}}
        other = "indmoney_us" if portfolio == "india" else "india"
        assert await workflow_technical_coverage(other, 42, db, SimpleNamespace(id=7)) == {"revision_id": None, "cards": {}}


@pytest.mark.anyio
async def test_due_work_is_selected_within_each_market(audit_db, monkeypatch):
    async with audit_db.sessions() as db:
        db.add(storage.Workflow(id=7002, user_id=7, portfolio="indmoney_us", sequence=42, label="US Run #42"))
        await db.commit()
        ids = {}
        for name, workflow_id, key in [("india", 7001, "NSE:A"), ("indmoney_us", 7002, "NASDAQ:A")]:
            revision = await storage.append(db, workflow_id, "revision", "placed", {"manifest": {}})
            result = tech_output([tech_row(key, None, None, "pending", pct=0)])
            attempt = await storage.append(db, workflow_id, "attempt", "tech", {
                "card": "technical", "result": result,
            }, revision_id=revision.id)
            work = await technical_queue.enqueue(db, attempt, result, immediate=True, portfolio=name)
            ids[name] = work.id
        await db.commit()

    process = AsyncMock()
    monkeypatch.setattr(technical_queue, "process", process)
    assert await technical_queue.run_due(audit_db.sessions, "indmoney_us")
    assert process.await_args.args[1] == ids["indmoney_us"]
    assert await technical_queue.run_due(audit_db.sessions, "india")
    assert process.await_args.args[1] == ids["india"]


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio, market, venue", [
    ("india", "india", "NSE"), ("indmoney_us", "us", "NASDAQ"),
])
async def test_recovered_basket_preview_does_not_publish_a_final(audit_db, portfolio, market, venue):
    from types import SimpleNamespace

    from app.domains.scorecards import router

    account = SimpleNamespace(id=7)
    a, b = f"{venue}:A", f"{venue}:B"
    config = policy({"technical": 100, "pairwise": 0, "rebalance": 0, "threats": 0}, {})
    manifest = {
        "market": market, "stocks": [{"listing": key, "settled": 0, "units": 0} for key in (a, b)],
        "snapshot_id": 15, "snapshot_at": "2026-12-01T20:30:00Z",
    }
    base_result = tech_output([tech_row(a, 72, 50, "fixed"), tech_row(b, None, None, "pending", pct=0)], "v3")
    updated_result = tech_output([tech_row(a, 72, 50, "fixed"), tech_row(b, 83, 40, "recovered")], "v3")
    async with audit_db.sessions() as db:
        workflow = await db.get(storage.Workflow, 7001)
        workflow.portfolio = portfolio
        revision = await storage.append(db, workflow.id, "revision", "stage-2", {"manifest": manifest})
        base = await storage.append(db, workflow.id, "attempt", "original", {
            "card": "technical", "result": base_result,
        }, revision_id=revision.id)
        base.row.status = "partial"
        original = await storage.append(db, workflow.id, "final", "pinned", {"result": {
            "schema": "independent-scorecards-v1", "sequence": 42, "revision_id": revision.id,
            "attempts": {"technical": base.id}, "policy": config,
            "rows": calculate_final(manifest, {"technical": base_result}, config),
        }}, revision_id=revision.id)
        recovered = await storage.append(db, workflow.id, "attempt", "recovered", {
            "card": "technical", "result": updated_result, "recovered_from": base.id,
        }, revision_id=revision.id)
        recovered.row.status = "completed"
        await db.commit()

        if portfolio == "india":
            preview = await router.latest_basket(["technical"], db, account, include_recoveries=True, sequence=42)
        else:
            assert (await router.us_basket(42, db, account))["id"] == original.id
            preview = await router.us_basket(42, db, account, include_recoveries=True)
        assert preview["preview"] and preview["id"] is None
        assert (preview["preview_from_final_id"], preview["recovered_technical_output_id"]) == (original.id, recovered.id)
        assert {row["listing"]: row["final"] for row in preview["rows"]} == {a: 72, b: 83}
        assert all(not row["trade_eligible"] for row in preview["rows"])
        pinned = await storage.latest_final(db, account.id, portfolio, 42)
        assert pinned.id == original.id
        assert {row["listing"]: row["final"] for row in pinned.result_json["rows"]} == {a: 72, b: None}
