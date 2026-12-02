from datetime import date, timedelta

import pytest

from app.domains.runs.models import AutoRebalanceWorkflow
from app.domains.scorecards import storage
from app.domains.scorecards.evaluation import pairwise_forward_evidence
from app.domains.scorecards.final import calculate_final
from app.domains.scorecards.pair_plan import pair_schedule, project_rows
from app.domains.scorecards.pair_rank import fit_rankings
from app.domains.scorecards.pair_shadow import ranking_replay, saved_votes
from app.domains.scorecards.pair_trial import _forward_quality, ranking_case, ranking_validation
from test_auto_rebalance_audit_durability import anyio_backend, audit_db
from test_pairwise_market_replay import scenario


def test_bradley_terry_regularizes_separated_wins_and_distinguishes_ties_and_abstentions():
    keys = tuple("ABCDEFGH")
    votes = {edge: {1: {"result": edge[0]}} for edge in pair_schedule(keys)}
    votes["A", "B"] = {1: {"result": "TIE"}}
    votes["A", "H"] = {}
    fit = fit_rankings(keys, votes, {})
    assert fit["components"] == 1 and fit["unranked"] == 0
    assert fit["judged_pairs"] == 27 and fit["ties"] == 1
    assert fit["rows"]["A"]["score"] > fit["rows"]["H"]["score"] > 0
    assert fit["rows"]["A"]["evidence_fraction"] == pytest.approx(6 / 7)
    assert fit == fit_rankings(keys[::-1], dict(reversed(tuple(votes.items()))), {})

    without_h = {edge: records if "H" not in edge else {} for edge, records in votes.items()}
    graph = fit_rankings(keys, without_h, {"H": 100})
    assert graph["rows"]["H"]["support"] == "isolated"
    assert graph["rows"]["A"]["support"] == "disconnected"
    assert all(row["score"] is None for row in graph["rows"].values())


@pytest.mark.parametrize("venue,market", [("NSE", "india"), ("NASDAQ", "us")])
def test_candidates_shadow_same_saved_stage4_and_preserve_all_listings(venue, market):
    keys, packets, manifest, outputs, policy = scenario(venue, market)
    baseline = calculate_final(manifest, outputs, policy)
    adjusted = [{**row, "action": "Archived action"} for row in baseline]
    variants = ranking_replay(manifest, outputs, policy, packets=packets, saved_rows=adjusted, include_rows=True)
    for item in variants["variants"]:
        assert set(item["action_changes"]) == set(keys)
        assert item["listing_rows_matched"] == item["listing_count"] == len(keys)
    strength, rules, selective, no_pairwise = variants["variants"]
    assert strength["method"] == "bradley_terry" and strength["pairwise_scored"] == len(keys)
    assert strength["reference_scored_lost"] == 0
    assert rules["simulated_paid_pairs"] == no_pairwise["simulated_paid_pairs"] == 0
    assert 0 < selective["simulated_paid_pairs"] < strength["simulated_paid_pairs"]
    assert no_pairwise["pairwise_scored"] == 0
    assert calculate_final(manifest, outputs, policy) == baseline
    assert {v["method"] for v in ranking_replay(manifest, outputs, policy, packets={keys[0]: None})["variants"]} == {
        "bradley_terry", "without_pairwise",
    }


def test_archive_rejects_asymmetry_but_keeps_unknown_in_the_schedule():
    keys = tuple("ABCD")
    votes = {edge: {} for edge in pair_schedule(keys)}
    votes["A", "B"] = {1: {"result": "A", "slot": 1}}
    rows = project_rows(votes, keys)
    assert saved_votes(rows, keys, "full") == votes
    for item in rows[0]["comparisons"]:
        if item["opponent"] == "B":
            item["verdict"] = "B"
    assert saved_votes(rows, keys, "full") is None


def test_forward_evidence_compares_paired_archived_cohorts_and_deduplicates_same_session():
    start = date(2026, 6, 1)
    days = [(start + timedelta(days=i)).isoformat() for i in range(105)
            if (start + timedelta(days=i)).weekday() < 5]
    prefix = ["NSE:A", "NSE:B", "NSE:C", "NSE:D"]
    bench = "NSE:NIFTYBEES"
    incumbent, alternative = "NSE:OLD", "NSE:NEW"
    prices = {key: {day: {"open": 100, "close": 110 if key == alternative else 100} for day in days}
              for key in [*prefix, incumbent, alternative, bench]}
    trial = {"decision_session": days[0], "baseline_top_listings": [*prefix, incumbent], "variants": [
        {"method": "selective", "top_listings": [*prefix, alternative], "pairwise_scored": 5},
        {"method": "bradley_terry", "top_listings": [*prefix, alternative], "pairwise_scored": 0},
    ]}
    forward = pairwise_forward_evidence([trial, trial, {**trial, "decision_session": days[1]}], prices, bench, days,
                                        cost_bps=10, methods=("selective", "bradley_terry", "without_pairwise"))
    primary = forward["selective"][1]
    assert primary["weeks"] == 4 and primary["matured_sessions"] == 2 and primary["paired_workflows"] == 3
    assert primary["mean_net_difference_pct"] == pytest.approx(2 * .999 / 1.001, abs=1e-6)
    assert primary["mean_changed_names_pct"] == 20
    assert all(not row["matured_sessions"] for row in forward["bradley_terry"])
    assert all(row["mean_net_difference_pct"] is None for row in forward["without_pairwise"])
    del prices[bench][days[3]]
    assert pairwise_forward_evidence([trial], prices, bench, days, cost_bps=10)["selective"][0]["matured_sessions"] == 0


def test_forward_gate_requires_maturity_and_both_quality_thresholds():
    primary = {"weeks": 4, "matured_sessions": 20, "net_difference_ci95_pct": [-.23, .2],
               "worst_drawdown_difference_pct": -.8}
    assert _forward_quality([primary])["status"] == "passed"
    assert _forward_quality([{**primary, "matured_sessions": 19}])["status"] == "insufficient_evidence"
    assert _forward_quality([{**primary, "net_difference_ci95_pct": [-.27, .2]}])["status"] == "failed"
    assert _forward_quality([{**primary, "worst_drawdown_difference_pct": -1.01}])["status"] == "failed"


@pytest.mark.anyio
async def test_saved_ranking_requires_exact_market_owner_final_and_attempt_lineage(audit_db):
    async with audit_db.sessions() as db:
        workflow = AutoRebalanceWorkflow(id=801, user_id=7, portfolio="indmoney_us", sequence=4, label="US Run #4")
        db.add(workflow)
        await db.flush()
        _, packets, manifest, outputs, policy = scenario("NASDAQ", "us")
        revision = await storage.append(db, workflow.id, "revision", "ranking-revision", {"manifest": manifest})
        packet = await storage.append(db, workflow.id, "packet", "ranking-packet", {"research": {
            "version": 2, "benchmark_listing": "NYSEARCA:SPY", "packets": packets,
        }}, revision_id=revision.id)
        refs = {}
        for card, output in outputs.items():
            attempt = await storage.append(db, workflow.id, "attempt", card, {
                "card": card, "result": output, "settings": {"packet_id": packet.id},
            }, revision_id=revision.id)
            refs[card] = attempt.id
        rows = calculate_final(manifest, outputs, policy)
        saved = {"revision_id": revision.id, "policy": policy, "attempts": refs, "rows": rows}
        final = await storage.append(db, workflow.id, "final", "saved", {"result": saved}, revision_id=revision.id)
        invalid = {**saved, "attempts": {**refs, "pairwise": refs["technical"]}}
        broken = await storage.append(db, workflow.id, "final", "broken", {"result": invalid}, revision_id=revision.id)
        await db.commit()

        assert await ranking_case(db, 7, "indmoney_us", broken.id) is None
        assert await ranking_case(db, 8, "indmoney_us", final.id) is None
        assert await ranking_case(db, 7, "india", final.id) is None
        preview = await ranking_case(db, 7, "indmoney_us", final.id, include_rows=True)
        assert preview["saved_rows"] == rows
        assert preview["pairwise_output"] == refs["pairwise"]
        report = await ranking_validation(db, 7, "indmoney_us")
        assert report["reviewed_workflows"] == 1 and "saved_rows" not in report["trials"][0]
        assert report["evidence"]["benchmark"] == "NYSEARCA:SPY"
        assert not report["evidence"]["qualified_for_live"]
        assert all(row["forward_quality"]["status"] == "insufficient_evidence" for row in report["methods"])
        india = await ranking_validation(db, 7, "india")
        assert india["reviewed_workflows"] == 0 and india["evidence"]["benchmark"] == "NSE:NIFTYBEES"
