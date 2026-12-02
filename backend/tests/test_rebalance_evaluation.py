"""Saved-record parsing and synthetic promotion contract fixtures."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from app.domains.scorecards import rebalance_output
from app.domains.scorecards.rebalance_evaluation import GATES, METHOD, evaluate
from app.domains.scorecards.universe import digest
from scripts import collect_rebalance_observation as collector
from scripts.replay_rebalance import main


HOLDOUT = "2026-10-01T00:00:00Z"
POLICY = "2026-09-01T00:00:00Z"


def evaluation_inputs(runs, provenance="synthetic"):
    return {"schema": 1, "provenance": provenance, "holdout_start": HOLDOUT, "policy_declared_at": POLICY,
            "thresholds": {"baseline_top_overlap": .8, "reviewed_action_agreement": .95,
                           "max_reviewed_agreement_drop": .02, "max_reviewed_ndcg_drop": .02}, "runs": runs}


def archived_fixture(market):
    india = market == "india"
    count, covered = (74, 27) if india else (18, 18)
    prefix = "NSE" if india else "NASDAQ"
    cutoff = "2026-12-02T03:57:00Z"
    listings = [f"{prefix}:R{i:02d}" for i in range(count)]
    packets = {}
    for i, key in enumerate(listings):
        allowed = rebalance_output.FACTORS if not india and i < 14 else ("cruxx",) if i < covered else ()
        packets[key] = {"units": 1, "settled": 1, "price": 20,
                        "refs": {"source": {"url": "https://example.test/evidence", "as_of": cutoff}},
                        "allowed": {factor: ["source"] if factor in allowed else [] for factor in rebalance_output.FACTORS}}
    evidence = {"manifest": {"market": market, "as_of": cutoff, "stocks": [{"listing": key} for key in listings]},
                "scoreability": {key: None if i < covered else "source_unavailable" for i, key in enumerate(listings)},
                "research": {"packets": packets}}
    records = [{"listing": key, "action": "Hold",
                "factors": {factor: {"score": 0, "why": "Frozen synthetic observation", "ref": "source"}
                            for factor, refs in packets[key]["allowed"].items() if refs}}
               for key in listings[:covered]]
    pages = []
    for i in range(0, covered, 16):
        page = records[i:i + 16]
        pages.append({"listings": [row["listing"] for row in page],
                      "text": "\n".join(json.dumps(row) for row in page)})
    archived = {"source": "saved_pages", "evidence_digest": digest(evidence),
                "jobs": [{"model": "redacted", "pages": pages}]}
    return {"id": "india-287-shape" if india else "us-139-shape", "market": market,
            "strategy": "og", "evidence": evidence, "baseline": archived, "candidate": deepcopy(archived)}


def observed_shape(market, i):
    """Test-only schema examples. No live quality, billing or timing observation."""
    prefix = "NSE" if market == "india" else "NASDAQ"
    stamp = (datetime(2026, 10, 2, tzinfo=timezone.utc) + timedelta(days=i)).isoformat()
    symbols = [f"{prefix}:T{index:02d}" for index in range(74)]
    data = {"manifest": {"market": market, "as_of": stamp, "stocks": [{"listing": key} for key in symbols]},
            "scoreability": dict.fromkeys(symbols)}
    rows = [{"listing": key, "score": 100 - index, "coverage": "Complete", "action": "Hold"}
            for index, key in enumerate(symbols)]
    case_id = f"{market}-{i}"
    def variant(name, cost):
        artifact = case_id + "-" + name
        return {"source": "observed", "artifact": artifact, "evidence_digest": digest(data),
                "version": METHOD, "route": "lean-v1", "challenger": None,
                "rows": deepcopy(rows), "evidence_temperature": "warm",
                "billing": {"receipt": artifact + "-cost", "cost_usd": cost},
                "timing": {"receipt": artifact + "-timing", "first_table_seconds": 1, "terminal_seconds": 180}}
    review = {"blind": True, "receipt": f"synthetic-review-{case_id}", "rows": [
        {"listing": key, "action": "Hold", "relevance": max(3 - index, 0), "safe_trade": True, "entailed": True,
         "correct_instrument": True, "severe_flip": False} for index, key in enumerate(symbols[:10])
    ]}
    return {"id": case_id, "market": market, "strategy": "og" if i % 2 == 0 else "bfs", "evidence": data,
            "baseline": variant("old", 4), "candidate": variant("new", 1), "review": review}


@pytest.mark.asyncio
@pytest.mark.parametrize(("portfolio", "market", "listing"), [("india", "india", "NSE:TEST"),
                                                               ("indmoney_us", "us", "NASDAQ:TEST")])
async def test_observation_export_scopes_every_record_and_rejects_changed_packet(monkeypatch, portfolio, market, listing):
    stage = SimpleNamespace(workflow_id=4, status="completed")
    def observation(id_, **settings):
        return SimpleNamespace(id=id_, row=stage, data={"card": "rebalance", "revision_id": 81,
                                                        "settings": {"packet_id": 2, **settings}},
                               result_json={"rebalance_version": 2, "rows": [{"listing": listing}], "job_ids": [id_]})
    old = observation(100)
    candidate = observation(101, rebalance_policy={"mode": "candidate", "version": METHOD, "route": "lean-v1",
                                                   "strategy": "og", "market": market})
    revision = SimpleNamespace(row=stage, manifest={"market": market, "strategy": "og", "stocks": [{"listing": listing}]})
    evidence = SimpleNamespace(row=stage, data={"revision_id": 81, "research": {
        "packets": {listing: {"allowed": {"technicals": ["evidence"]}}}}})

    async def lookup(db, owner, scoped_portfolio, kind, id_, **kwargs):
        assert owner == 7 and scoped_portfolio == portfolio
        return {("attempt", 100): old, ("attempt", 101): candidate, ("packet", 2): evidence,
                ("revision", 81): revision}.get((kind, id_))

    async def usage(db, owner, job_ids, **kwargs):
        assert owner == 7 and job_ids in ({100}, {101})
        return None, [{"estimated_cost_usd": .01}]

    monkeypatch.setattr(collector.storage, "lookup", lookup)
    monkeypatch.setattr(collector, "usage_snapshot", usage)
    pair = await collector.export_pair(object(), 7, portfolio, 100, 101)
    assert pair["baseline"]["evidence_digest"] == pair["candidate"]["evidence_digest"] == digest(pair["evidence"])
    assert "billing" not in pair["candidate"] and pair["telemetry"]["candidate"] == [{"estimated_cost_usd": .01}]
    assert pair["candidate"]["challenger"] is None
    candidate.data["settings"]["packet_id"] = 3
    with pytest.raises(ValueError, match="frozen research packet"):
        await collector.export_pair(object(), 7, portfolio, 100, 101)


def test_regression_replays_show_all_rows_and_preserve_historical_saved_output_shape(tmp_path, capsys):
    dataset = evaluation_inputs([archived_fixture("india"), archived_fixture("us")])
    path = tmp_path / "archive.json"
    path.write_text(json.dumps(dataset))
    main([str(path)])
    report = json.loads(capsys.readouterr().out)
    india, us = report["runs"]
    assert india["candidate"]["returned_rows"] == 74
    assert india["candidate"]["coverage"] == {"Partial": 27, "Unassessed": 47}
    assert india["exclusions"] == {"source_unavailable": 47}
    assert us["candidate"]["coverage"] == {"Complete": 14, "Partial": 4}
    assert us["candidate"]["returned_rows"] == 18
    for case in (india, us):
        assert case["matched"] and not case["archived"]
        assert case["candidate_cost_usd"] is None
        assert case["paired_savings"] is None
    assert not any(row["passed"] for row in report["promotion"]["cohorts"].values())


def test_compact_saved_records_restore_exact_aliases_before_projecting_candidate():
    case = archived_fixture("india")
    for packet in case["evidence"]["research"]["packets"].values():
        packet["refs"]["source"]["kind"] = "exchange_notice"
    fingerprint = digest(case["evidence"])
    for name in ("baseline", "candidate"):
        case[name]["evidence_digest"] = fingerprint
    case["candidate"]["rubric_mode"] = "candidate"
    for page in case["candidate"]["jobs"][0]["pages"]:
        aliases = {key: f"L{i}" for i, key in enumerate(page["listings"], start=1)}
        rows = [json.loads(line) for line in page["text"].splitlines()]
        page["text"] = "\n".join(json.dumps({**row, "listing": aliases[row["listing"]]}) for row in rows)
        page["aliases"] = {alias: key for key, alias in aliases.items()}
    result = evaluate(evaluation_inputs([case]))["runs"][0]
    assert result["candidate"]["returned_rows"] == 74
    assert result["candidate"]["scored_eligible"] == 27
    first = case["candidate"]["jobs"][0]["pages"][0]["aliases"]
    first["L1"] = first["L2"]
    with pytest.raises(ValueError, match="Invalid compact page aliases"):
        evaluate(evaluation_inputs([case]))


def test_holdout_gate_requires_both_markets_and_independent_observed_artifacts():
    observed_examples = [observed_shape(m, i) for m in ("india", "us") for i in range(15)]
    before = evaluation_inputs(observed_examples)
    assert not any(v["passed"] for v in evaluate(before)["promotion"]["cohorts"].values())

    natively_observed = evaluation_inputs(observed_examples, "observed")
    cohorts = evaluate(natively_observed)["promotion"]["cohorts"]
    assert all(set(v["checks"]) == set(GATES) and v["passed"] for v in cohorts.values())

    india_only = evaluation_inputs(observed_examples[:15], "observed")
    assert not evaluate(india_only)["promotion"]["cohorts"]["india:og"]["checks"]["sample_size"]

    observed_examples[0]["candidate"].pop("billing")
    assert not evaluate(natively_observed)["promotion"]["cohorts"]["india:og"]["checks"]["cost"]
    observed_examples[0]["candidate"]["evidence_digest"] = "wrong-evidence"
    assert not evaluate(natively_observed)["promotion"]["cohorts"]["india:og"]["checks"]["observed_holdout"]


def test_holdout_gate_detects_missing_and_duplicate_rows_and_severe_reviewed_actions():
    case = observed_shape("india", 0)
    rows = case["candidate"]["rows"]
    rows[0]["action"] = "Sell All"
    case["review"]["rows"][0]["action"] = "Buy New"
    rows[1]["score"] = None
    rows[2] = deepcopy(rows[3])
    report = evaluate(evaluation_inputs([case], "observed"))
    result = report["runs"][0]
    assert result["candidate"]["missing"] == result["candidate"]["duplicates"] == 1
    assert result["review"]["severe"] == 1
    assert result["dropped_eligible"] == 2
    assert result["paired_savings"] is None
    assert not report["promotion"]["cohorts"]["india:og"]["checks"]["identity"]


def test_evidence_digest_and_holdout_payload_fail_closed():
    case = observed_shape("us", 0)
    dataset = evaluation_inputs([case, {**case, "id": "copied"}], "observed")
    with pytest.raises(ValueError, match="Duplicate case ID or frozen evidence"):
        evaluate(dataset)
    dataset["policy_declared_at"] = HOLDOUT
    with pytest.raises(ValueError, match="Quality policy must predate"):
        evaluate(dataset)


def test_future_outcomes_require_a_matched_verified_window_and_explicit_costs():
    case = observed_shape("us", 0)
    start = date(2026, 10, 2)
    days = [(start + timedelta(days=i)).isoformat() for i in range(14) if (start + timedelta(days=i)).weekday() < 5]
    prices = {row["listing"]: {day: {"open": 100, "close": 101} for day in days}
              for row in case["baseline"]["rows"][:10]}
    case["future_outcomes"] = {"sessions": days, "prices": prices, "one_way_cost_bps": 10}
    outcomes = evaluate(evaluation_inputs([case]))["runs"][0]["future_outcomes"]
    assert outcomes[0]["matured"]
    assert outcomes[0]["baseline_net_pct"] == outcomes[0]["candidate_net_pct"]
    assert outcomes[1]["candidate_net_pct"] is None
    prices[next(iter(prices))].pop(days[-1])
    assert not evaluate(evaluation_inputs([case]))["runs"][0]["future_outcomes"][0]["matured"]
