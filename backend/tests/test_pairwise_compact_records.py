from collections import Counter
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.domains.scorecards import pair_evidence, pair_plan, pair_records, prompts, scoring


CUTOFF = "2026-11-27T18:01:00+00:00"
MARKETS = [("india", "NSE:A", "BSE:B", "NSE:NIFTYBEES"), ("us", "NASDAQ:A", "NYSE:B", "NYSEARCA:SPY")]


def stock_packet(key, trend):
    return {
        "features": {"return_5_pct": trend, "relative_20_pct": None},
        "sources": {
            "price": {"kind": "daily_bar", "url": f"https://example.test/{key}", "as_of": CUTOFF},
            "catalyst": {"kind": "filing_excerpt", "url": f"https://example.test/filing/{key}", "as_of": CUTOFF,
                         "text": "Results are reported. " * 200},
            "future": {"kind": "exchange_notice", "url": "https://example.test/future", "as_of": "2026-12-01T09:00:00Z",
                       "summary": "Should never be accepted."},
        },
    }


@pytest.mark.parametrize("market,first,second,benchmark", MARKETS)
def test_compact_prompt_and_records_agree_on_both_market_orientations(market, first, second, benchmark):
    keys = sorted((first, second))
    pairs = [tuple(keys)]
    packets = {first: stock_packet(first, 2), second: stock_packet(second, -2)}
    research = {"version": 2, "packets": packets, "strategy_horizon": "1 week–1 month"}
    manifest = {"market": market, "as_of": CUTOFF, "stocks": [{"listing": key} for key in keys]}
    rev = SimpleNamespace(id=7, manifest=manifest)
    for reverse in (False, True):
        prompt = prompts.build_prompt(rev, "pairwise", keys, pairs, research, reverse_order=reverse)
        data = json.loads(prompt.splitlines()[-1])
        assert pair_records.compact_version(prompt)
        assert data["horizon"] == "1 week–1 month" and data["benchmark"] == benchmark
        assert "example.test" not in prompt and "Should never be accepted" not in prompt
        assert len(data["listings"][0][2][1][3]) <= pair_records.MAX_CATALYST_CHARS
        sides = [keys[i-1] for i in data["pairs"][0]]
        winner = "A" if first == sides[0] else "B"
        content = json.dumps([1, winner, "M", 1, 1])
        job = SimpleNamespace(id=1, status="completed", response=content, prompt=prompt)
        result = scoring.project("pairwise", manifest, [(job, 0, keys, pairs, research)])
        decision = next(row for row in result["rows"] if row["listing"] == first)
        assert decision["score"] == 100
        vote = decision["comparisons"][0]["evidence"][0]
        assert vote["result"] == first and vote["reason_code"] == "M"
        assert {source["listing"]: source["url"] for source in vote["source_refs"]} == {
            key: f"https://example.test/{key}" for key in keys
        }


def test_compact_parser_preserves_valid_rows_and_exposes_conflicts_abstentions_and_missing():
    a, b, c, d = ("NSE:A", "NSE:B", "NSE:C", "NSE:D")
    pairs = [(a, b), (a, c), (a, d), (b, c)]
    packets = pair_records.validation_packets(
        {key: stock_packet(key, index) for index, key in enumerate((a, b, c, d))}, (a, b, c, d), CUTOFF)
    first = "B" if pair_records.displayed_sides(pairs[0], CUTOFF)[1] == b else "A"
    second = "B" if pair_records.displayed_sides(pairs[1], CUTOFF)[1] == c else "A"
    valid = [
        [1, first, "M", 1, 1], [1, first, "M", 1, 1], [1, first, "R", 1, 1],
        [2, second, "C", 2, 1], [2, "A" if second == "B" else "B", "C", 2, 1],
        [3, "U", "X", None, None], [9, "A", "M", 1, 1], [4, "A", "M", 1, 999],
    ]
    content = "```jsonl\n" + "\n".join(map(json.dumps, valid)) + "\n[unfinished"
    accepted, info = pair_records.compact_records(content, pairs, packets, CUTOFF)
    assert set(accepted) == {pairs[0], pairs[2]}
    assert accepted[pairs[0]]["result"] == b
    assert accepted[pairs[2]]["result"] == "UNKNOWN"
    assert info == {
        "pairs": [
            {"pair": [a, c], "reason": "conflicting_duplicate"},
            {"pair": [a, d], "reason": "explicit_abstention"},
            {"pair": [b, c], "reason": "invalid_citation"},
        ],
        "unknown_assignments": 1,
        "malformed_lines": 1,
    }
    result, _ = pair_records.compact_records("```json\n" + json.dumps([valid[0]], indent=2) + "\n```",
                                             pairs, packets, CUTOFF)
    assert result[pairs[0]] == accepted[pairs[0]]


def test_grouping_keeps_every_comparison_and_reduces_packet_repetition():
    for prefix in ("NSE", "NASDAQ"):
        keys = [f"{prefix}:FIX{i:02d}" for i in range(74)]
        pairs = pair_plan.pair_schedule(keys, "balanced")
        eligible = [pair for pair in pairs if keys[0] not in pair]
        old = list(pair_plan.assigned_batches(eligible))
        new = list(pair_plan.assigned_batches(eligible, keys=keys, mode="balanced"))
        assert Counter(pair for _, batch in new for pair in batch) == Counter(eligible)
        assert len(new) == len(old) == 12
        assert sum(len(keys) for keys, _ in new) < 0.6 * sum(len(keys) for keys, _ in old)
        data = {key: stock_packet(key, 1) for key in keys}
        bytes_read = {row[0]: len(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode())
                      for row in pair_records.prompt_rows(pair_records.validation_packets(data, keys, CUTOFF))}
        packed = list(pair_plan.assigned_batches(eligible, keys=keys, mode="balanced", packets=data, cutoff=CUTOFF))
        assert Counter(pair for _, batch in packed for pair in batch) == Counter(eligible)
        assert all(sum(bytes_read[key] for key in listings) <= pair_plan.PACKET_BUDGET_BYTES
                   for listings, _ in packed)


def test_fingerprint_ignores_unconsumed_provenance_but_not_changed_values():
    packet = stock_packet("NSE:A", 1)
    same = {**packet, "features": {**packet["features"], "unrelated_display_note": "updated"},
            "sources": dict(reversed(list(packet["sources"].items())))}
    assert pair_records.fingerprint(packet, CUTOFF) == pair_records.fingerprint(same, CUTOFF)
    same["features"]["return_5_pct"] = 3
    assert pair_records.fingerprint(packet, CUTOFF) != pair_records.fingerprint(same, CUTOFF)


@pytest.mark.asyncio
async def test_planning_budget_keeps_affordable_prefix(monkeypatch):
    monkeypatch.setattr(pair_evidence, "_cost_estimates", AsyncMock(return_value=[2, 3, 4]))
    assert await pair_evidence.fit_budget(["a", "b", "c"], None, 5) == (2, 5)
    assert await pair_evidence.fit_budget(["a", "b", "c"], None, 1) == (0, 0)


def test_legacy_prompt_can_be_restored_without_affecting_compact_reads(monkeypatch):
    keys = ["NSE:A", "NSE:B"]
    manifest = {"market": "india", "as_of": CUTOFF, "stocks": [{"listing": key} for key in keys]}
    revision = SimpleNamespace(id=7, manifest=manifest, digest="hash")
    research = {"version": 2, "packets": {key: stock_packet(key, 1) for key in keys}}
    monkeypatch.setenv("CREDX_PAIRWISE_COMPACT_RECORDS", "false")
    prompt = prompts.build_prompt(revision, "pairwise", keys, [tuple(keys)], research)
    assert "[PAIR_RECORDS_V2]" in prompt and not pair_records.compact_version(prompt)
    assert json.loads(prompt.splitlines()[-1])["assigned_pairs"][0]["pair_id"] == "NSE:A~NSE:B"


def test_one_stock_remains_visible_and_intake_keeps_unresolved_entries():
    listing = "NSE:A"
    unresolved = [{"symbol": "Ambiguous", "origin": "holding"}]
    manifest = {"stocks": [{"listing": listing}], "unresolved": unresolved, "listing_aliases": {"NSE:OLD": listing}}
    research = {"packets": {listing: stock_packet(listing, 1)}}
    result = pair_plan.project_plan(manifest, research, "balanced", {})
    assert result["comparison_status"] == "no_comparable_opponent"
    assert result["rows"][0]["score"] is None and result["rows"][0]["reason_code"] == "no_comparable_opponent"
    assert result["intake"] == {"canonical_listings": 1, "unresolved_count": 1, "unresolved": unresolved,
                                "listing_aliases": {"NSE:OLD": listing}}



def test_tie_requires_comparable_inputs_inside_numeric_bounds():
    pair = ("NASDAQ:A", "NYSE:B")
    raw = {pair[0]: stock_packet(pair[0], 2.0), pair[1]: stock_packet(pair[1], 2.5)}
    saved = pair_records.validation_packets(raw, pair, CUTOFF)
    assert not pair_records.compact_records('[1,"T","M",1,1]', [pair], saved, CUTOFF)[0]
    assert not pair_records.compact_records('[1,"T","C",2,2]', [pair], saved, CUTOFF)[0]
    raw[pair[1]]["features"]["return_5_pct"] = 2.25
    saved = pair_records.validation_packets(raw, pair, CUTOFF)
    assert pair_records.compact_records('[1,"T","M",1,1]', [pair], saved, CUTOFF)[0][pair]["result"] == "TIE"
