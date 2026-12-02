import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.domains.scorecards import pair_design, pair_evidence, pair_plan, pair_policy, pair_records, prompts

CUTOFF = "2026-11-27T18:01:00+00:00"


def market_inputs(market, prefix, count=12):
    keys = [f"{prefix}:FIX{index:02d}" for index in range(count)]
    manifest = {"market": market, "as_of": CUTOFF, "stocks": [{"listing": key} for key in keys]}
    packets = {key: {"features": {"return_5_pct": index}, "sources": {
        "price": {"kind": "daily_bar", "url": "https://example.test/price", "as_of": CUTOFF},
        "filing": {"kind": "filing_excerpt", "url": "https://example.test/filing", "as_of": CUTOFF,
                   "text": "₹ Quarterly earnings and guidance. " * 12},
    }} for index, key in enumerate(keys)}
    return keys, manifest, {"version": 2, "as_of": CUTOFF, "packets": packets}


@pytest.mark.parametrize("market,prefix,benchmark", [("india", "NSE", "NSE:NIFTYBEES"), ("us", "NYSE", "NYSEARCA:SPY")])
def test_policy_freezes_actual_prompt_contract(market, prefix, benchmark, monkeypatch):
    keys, manifest, research = market_inputs(market, prefix, 2)
    research["strategy_horizon"] = "1 week–1 month"
    revision = SimpleNamespace(id=11, manifest=manifest, digest="sample")
    monkeypatch.setenv("CREDX_PAIRWISE_COMPACT_RECORDS", "true")
    policy = pair_policy.freeze_policy(manifest, research, "balanced")
    assert policy["protocol"] == "records-v3" and policy["benchmark"] == benchmark
    assert policy["horizon_basis"] == "strategy" and policy["horizon"] == "1 week–1 month"

    monkeypatch.setenv("CREDX_PAIRWISE_COMPACT_RECORDS", "false")
    assert pair_policy.freeze_policy(manifest, research, "balanced", inherited=policy, historic_parent=True) == policy
    prompt = prompts.build_prompt(revision, "pairwise", keys, [tuple(keys)], {**research, "pair_policy": policy})
    assert pair_records.compact_version(prompt)
    assert json.loads(prompt.splitlines()[-1])["benchmark"] == benchmark
    assert json.loads(prompt.splitlines()[-1])["horizon"] == "1 week–1 month"

    retry = pair_policy.freeze_policy(manifest, research, "balanced", historic_parent=True)
    assert retry["protocol"] == "records-v2" and retry["horizon"] == [2, 12]
    assert retry["lineage"] == "unknown_archive"
    legacy = prompts.build_prompt(revision, "pairwise", keys, [tuple(keys)], {**research, "pair_policy": retry})
    assert "[PAIR_RECORDS_V2]" in legacy and benchmark in legacy


def test_missing_or_nonfinite_inputs_do_not_produce_unfounded_assessments():
    keys, manifest, _ = market_inputs("us", "NYSE", 1)
    result = pair_evidence.reconcile(manifest, {}, {})
    assert result["benchmark_listing"] == "NYSEARCA:SPY"
    assert not pair_plan.ready(result["packets"][keys[0]])
    for invalid in (True, "0", float("nan"), float("inf")):
        assert not pair_plan.ready({"features": {"return_5_pct": invalid}, "sources": {"price": {}}})
    fallback = pair_policy.freeze_policy(manifest, {"strategy_horizon": "\\" * 81, "benchmark_listing": "bad"}, "balanced")
    assert fallback["horizon"] == [2, 12] and fallback["benchmark"] == "NYSEARCA:SPY"


def test_adaptive_batch_sizes_report_identical_scope_and_use_actual_prompt_sizes():
    keys, manifest, research = market_inputs("us", "NASDAQ", 36)
    available = set(keys[1:])
    revision = SimpleNamespace(id=11, manifest=manifest)
    report = pair_design.batch_diagnostics(revision, research, keys, "balanced", available)
    expected = sum(set(pair) <= available for pair in pair_plan.pair_schedule(keys, "balanced"))
    assert report["status"] == "simulated" and report["eligible_pairs"] == expected
    assert {(item["max_pairs"], item["grouping"]) for item in report["variants"]} == {
        (8, "ring_locality"), (16, "ring_locality"), (24, "ring_locality"), (24, "lexical"), (24, "listing_reuse"),
    }
    assert all(item["pairs"] == expected and item["max_prompt_bytes"] < item["total_prompt_bytes"]
               for item in report["variants"])
    assert report["variants"][2]["total_prompt_bytes"] < report["variants"][3]["total_prompt_bytes"]
    assert report["balanced_orientation_candidate"]["max_position_count_gap"] <= 1
    assert report["balanced_orientation_candidate"]["listings_in_only_one_position"] == 0
    assert report == pair_design.batch_diagnostics(revision, research, keys, "balanced", available)


def test_graph_bridge_uses_only_bilateral_judgments_from_same_full_archive():
    keys, _, _ = market_inputs("india", "BSE")
    balanced = set(pair_plan.pair_schedule(keys, "balanced"))
    archive = {pair: {} for pair in pair_plan.pair_schedule(keys, "full")}
    extra = next(pair for pair in sorted(archive) if pair not in balanced)
    archive[extra] = {0: {"result": extra[0]}}
    rows = pair_plan.project_rows(archive, keys)
    report = pair_design.graph_diagnostics(rows, keys, "full", set(keys))
    assert report["balanced_replay"]["isolated_listings"] == len(keys)
    assert report["bridge_replay"]["added_pairs"] == [extra]
    assert report["bridge_replay"]["after"]["components"] == len(keys) - 1
    row = next(row for row in rows if row["listing"] == extra[0])
    row["comparisons"].append(next(item for item in row["comparisons"] if item["opponent"] == extra[1]))
    assert pair_design.graph_diagnostics(rows, keys, "full", set(keys)) == {"status": "unaligned_archive"}


def test_order_check_needs_two_measured_valid_verdicts_and_quarantines_conflicts():
    keys, _, _ = market_inputs("india", "NSE", 3)
    a, b, c = keys
    assert pair_design.order_diagnostics({}, keys, "full")["agreement_pct"] is None
    report = pair_design.order_diagnostics({"order_checks": [
        {"pair": [a, b], "original": a, "reversed": b},
        {"pair": [a, c], "original": "UNKNOWN", "reversed": a},
        {"pair": [b, c], "original": b, "reversed": "TIE"},
        {"pair": [c, b], "original": "TIE", "reversed": "TIE"},
    ]}, keys, "full")
    assert report == {"status": "measured", "pairs": 3, "comparable": 1, "agreed": 0, "changed": 1,
                      "ambiguous": 1, "agreement_pct": 0}


@pytest.mark.asyncio
async def test_archive_uses_owned_packet_and_never_certifies_unknown_retry_lineage(monkeypatch):
    keys, manifest, research = market_inputs("us", "NYSE", 2)
    policy = pair_policy.freeze_policy(manifest, research, "balanced", historic_parent=True)
    rows = pair_plan.project_rows({tuple(keys): {}}, keys)
    saved = SimpleNamespace(id=91, summary_json={"revision_id": 11, "settings": {
        "pair_mode": "balanced", "packet_id": 71, "pair_policy": policy,
    }, "result": {"rows": rows, "pair_protocol": 3, "pair_counts": {"mode": "balanced"}, "pair_policy": policy}})
    db = SimpleNamespace(scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: [saved])))
    revision = SimpleNamespace(id=11, manifest=manifest)
    packet = SimpleNamespace(data={"revision_id": 11, "research": research})
    lookup = AsyncMock(side_effect=[revision, packet, revision, SimpleNamespace(data={"revision_id": 10, "research": research})])
    monkeypatch.setattr(pair_design.storage, "lookup", lookup)
    report = await pair_design.saved_design(db, 123, "indmoney_us")
    assert report["paid_jobs"] == 0 and report["mode"] == "archive_only"
    sample = report["samples"][0]
    assert sample["packet_immutable"] and sample["policy_status"] == "unknown_historical"
    assert sample["batching"]["benchmark"] == "NYSEARCA:SPY"
    lookup.assert_any_await(db, 123, "indmoney_us", "revision", 11, card="pairwise")
    lookup.assert_any_await(db, 123, "indmoney_us", "packet", 71)
    report = await pair_design.saved_design(db, 123, "indmoney_us")
    assert not report["samples"][0]["packet_immutable"]
    assert report["samples"][0]["batching"] == {"status": "frozen_packet_required"}
