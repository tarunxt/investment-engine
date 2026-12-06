from copy import deepcopy
from datetime import datetime, timedelta
from math import sin

import pytest

from app.domains.swing_playbooks.engine import evaluate_playbooks


SESSION = "2026-12-04"
LAST_CLOSE = f"{SESSION}T15:30:00+05:30"
LAST_CLOSE_AT = datetime.fromisoformat(LAST_CLOSE)
TIMESTAMPS = [
    (LAST_CLOSE_AT - timedelta(days=day)).isoformat()
    for day in range(120, -1, -1)
    if (LAST_CLOSE_AT - timedelta(days=day)).weekday() < 5
][-76:]
SCORING_FACTORS = (
    "trend_strength", "relative_strength", "pullback_quality", "volume_support",
    "compression", "base_structure", "volume_dryup", "participation",
    "reversal_structure", "easing_downside", "relative_improvement", "reclaim_demand",
    "upside_vs_risk", "stop_quality", "profitability", "leverage", "earnings", "cash_flow",
    "growth", "valuation",
)
DIAGNOSTIC_FIELDS = (
    "turnover", "market_cap", "return_on_equity", "return_on_capital",
    "debt_to_equity", "interest_coverage", "revenue_growth", "earnings_growth", "price_to_earnings",
    "price_to_book", "operating_margin", "free_cash_flow", "promoter_pledge",
)


def sourced(as_of=LAST_CLOSE, source="Test fixture"):
    return {"source": source, "asOf": as_of, "verified": True}


def bars_for(pattern, close):
    bars = []
    for i, timestamp in enumerate(TIMESTAMPS):
        before_base = i <= 47
        position = i / 47 if before_base else (i - 47) / 28
        match pattern:
            case "Momentum":
                relative = .60 + .235 * position if before_base else .835 + .165 * position
            case "Reversal":
                relative = 1.39 - .438 * position if before_base else .952 + .048 * position
            case "Benchmark":
                relative = .97 + .03 * i / 75
            case _:
                relative = .985 + .015 * i / 75 + sin(i / 2) * .006
        last = close if i == 75 else close * relative
        spread = (.009 if i > 65 else .018) * close
        bars.append({
            "asOf": timestamp, "completed": True,
            "open": round(last - spread * .20, 2), "close": round(last, 2),
            "high": round(last + spread * .52, 2), "low": round(last - spread * .48, 2),
            "volume": 150_000 if pattern == "Base Breakout" and i == 75 else 100_000 + i * 85,
        })
    return bars


def entry_factors(bars, trigger, price, expected_entry):
    true_ranges = [
        max(bar["high"] - bar["low"], abs(bar["high"] - prev["close"]), abs(bar["low"] - prev["close"]))
        for prev, bar in zip(bars[-15:-1], bars[-14:])
    ]
    distance = (price - trigger) / (sum(true_ranges) / 14)
    price_points = min(100, max(0, (2 - distance) * 100)) if distance >= 0 else 0
    # Match the approved example Entry Quality scores with valid weighted inputs.
    return (expected_entry - .4 * price_points) / .6


@pytest.fixture
def payload():
    seeds = (
        (1, "Momentum", 514, 84, 76, 72, 510, 515, 528, 498, "Industrials"),
        (2, "Base Breakout", 242, 79, 66, 73, 240, 243, 248, 235, "Technology"),
        (3, "Reversal", 100.8, 84, 78, 66, 100, 101, 105, 97.5, "Healthcare"),
        (4, "Reversal", 100.7, 84, 78, 66, 100, 101, 105, 97.5, "Industrials"),
        (5, "Momentum", 514, 84, 76, 72, 510, 515, 528, 498, "Services"),
        (6, "Reversal", 100.9, 84, 42, 66, 100, 109, 105, 97.5, "Healthcare"),
        (7, "Base Breakout", 313.2, 74, 65, 70, 315, 309.4, None, None, "Technology"),
        (8, "Base Breakout", 318, 79, 64, 69, 315, 318, 325, 309, "Technology"),
        (9, "Holding review", 365, 0, 0, 0, None, None, None, None, "Utilities"),
    )
    data = {name: [] for name in ("universe", "prices", "signals", "csvRecords", "quotes", "evidence")}
    data.update({
        "marketScope": "zerodha-india", "cutoff": f"{SESSION}T15:40:00+05:30",
        "executionAsOf": f"{SESSION}T15:43:00+05:30",
        "benchmark": {**sourced(), "bars": bars_for("Benchmark", 24000)},
        "settings": {"riskBudget": {
            "cashFloor": 1800, "maxIssuerValue": 2000, "maxSectorValue": 3500,
            "maxTotalRisk": 180, "maxTradeRisk": 60,
            "shares": {"Momentum": 40, "Base Breakout": 30, "Reversal": 30},
        }},
    })
    for i, playbook, close, setup, entry, quality, trigger, price, ceiling, stop, sector in seeds:
        key = {"market": "NSE", "instrument": f"DEMO{i:02d}"}
        meta = {
            **key, "symbol": f"EXAMPLE{i:02d}", "name": f"Example {i:02d}",
            "issuer": f"Issuer {i}", "sector": sector, "lotSize": 1,
        }
        data["universe"].append(meta)
        bars = bars_for(playbook, close)
        data["prices"].append({**key, **sourced(), "bars": bars})
        pattern = {"Momentum": "Higher low", "Reversal": "Failed breakdown"}.get(playbook, "Range contraction")
        has_base = playbook == "Base Breakout" or i == 3
        data["signals"].append({
            **key, **sourced(), "trigger": trigger, "plannedPrice": price, "entryCeiling": ceiling, "stop": stop,
            "pattern": pattern, "supportHolds": playbook == "Reversal", "downsideEases": playbook == "Reversal",
            "baseSessions": 21 if has_base else 0, "ceilingTouches": 3 if has_base else 0,
            "volumeConfirmation": playbook == "Base Breakout",
        })
        other_entry = 0 if i == 9 else 70 if i == 7 else entry_factors(bars, trigger, price, entry)
        values = dict(zip(SCORING_FACTORS, [setup] * 12 + [other_entry] * 2 + [quality] * 6))
        if i == 8:
            del values["growth"]
        data["csvRecords"].append({**key, **sourced(), "values": values})
        if price is not None:
            data["quotes"].append({
                **key, **sourced(f"{SESSION}T15:41:00+05:30"), "price": price,
                "marketOpen": True, "availableQuantity": 100,
            })
        if i <= 5:
            status = {4: "Verified material event", 5: "Needs review"}.get(i, "Reviewed · no blocker")
            data["evidence"].append({
                **key, **sourced(f"{SESSION}T15:42:00+05:30"), "issuerMatch": True,
                "document": f"Test filing {i}", "excerpt": "Test excerpt from issuer disclosure",
                "publishedAt": f"{SESSION}T13:30:00+05:30", "status": status,
            })
    data["portfolio"] = {
        **sourced(f"{SESSION}T15:36:00+05:30"), "availableCash": 10000,
        "holdings": [{**data["universe"][-1], "quantity": 2, "marketValue": 730, "openRisk": 10}],
    }
    return data


def decision(result, number):
    return next(row for row in result["actionables"] if row["listing"] == f"NSE:DEMO{number:02d}")


def record(payload, source, number=1):
    return next(row for row in payload[source] if row["instrument"] == f"DEMO{number:02d}")


def ranked(result, number):
    return next(row for row in result["ranked"] if row["listing"] == f"NSE:DEMO{number:02d}")


def test_replays_approved_rank_units_and_stage_lineage_without_mutating_input(payload):
    snapshot = deepcopy(payload)
    result = evaluate_playbooks(payload)
    assert payload == snapshot
    assert result == evaluate_playbooks(snapshot)
    assert tuple(result["summary"][key] for key in ("uniqueListings", "scored", "shortlist", "reviewed")) == (9, 6, 5, 4)
    assert tuple(result["summary"][key] for key in ("buyNew", "wait", "review")) == (3, 5, 1)
    assert [decision(result, i)["score"] for i in (1, 2, 3, 6)] == [79.33, 73.28, 78, 66]
    assert [(row["symbol"], row["quantity"]) for row in result["basket"]["rows"]] == [
        ("EXAMPLE01", 3), ("EXAMPLE03", 15), ("EXAMPLE02", 6),
    ]
    assert all(row["transactionType"] == "BUY" and not row["selected"] for row in result["basket"]["rows"])
    assert len(result["basket"]["previewRows"]) == 9
    assert result["basket"]["selectedCount"] == 0
    assert result["basket"]["placeOrderEnabled"] is False
    assert len({item["stage"] for item in result["audit"] if item["listing"] == "NSE:DEMO03"}) >= 4


def test_overlap_has_one_primary_playbook_with_all_source_tags(payload):
    candidate = evaluate_playbooks(payload)
    row = decision(candidate, 3)
    assert sum(item["listing"] == row["listing"] for item in candidate["actionables"]) == 1
    assert row["sourceTags"] == ["Tight Base Scan", "Base & Reclaim Scan"]
    assert row["strategy"] == "Reversal"


def test_watch_and_existing_holdings_cannot_become_new_drafts(payload):
    initial = evaluate_playbooks(payload)
    assert decision(initial, 7)["setupStatus"] == "Watch"
    assert decision(initial, 7)["score"] is None
    assert decision(initial, 9)["action"] == "Review"
    payload["portfolio"]["holdings"].append({
        **payload["universe"][0], "quantity": 1, "marketValue": 515, "openRisk": 17, "strategy": "Momentum",
    })
    held = decision(evaluate_playbooks(payload), 1)
    assert held["action"] == "Review"
    assert held["evidenceOutcome"] == "Outside review shortlist"
    assert "Broker holdings" in held["sourceTags"]


def test_required_factors_remain_missing_until_verified_input_arrives(payload):
    missing = decision(evaluate_playbooks(payload), 8)
    assert missing["setupStatus"] == "Needs data" and missing["score"] is None
    assert "growth" in missing["reason"]
    record(payload, "csvRecords", 8)["values"]["growth"] = 69
    refreshed = decision(evaluate_playbooks(payload), 8)
    assert refreshed["setupStatus"] == "Ready"
    assert refreshed["action"] == "Wait"
    assert refreshed["evidenceOutcome"] == "Needs review"


def test_missing_raw_metrics_are_visible_and_do_not_change_rank(payload):
    initial = evaluate_playbooks(payload)
    assert ranked(initial, 1)["importChecks"]["csvFields"] == len(SCORING_FACTORS)
    record(payload, "csvRecords")["values"].update(dict.fromkeys(DIAGNOSTIC_FIELDS, 1))
    enriched = evaluate_playbooks(payload)
    assert ranked(enriched, 1)["importChecks"]["csvFields"] == len(SCORING_FACTORS) + len(DIAGNOSTIC_FIELDS)
    assert decision(enriched, 1) == decision(initial, 1)


def test_reports_archive_lineage_and_raw_input_coverage(payload):
    record(payload, "csvRecords").update(
        uploadId=18, line=2, contentSha256="abc", rawInputs={
            "market capitalization": {"value": 100, "unit": "Cr"},
            "return on capital employed": {"value": None, "unit": None},
        },
    )
    row = ranked(evaluate_playbooks(payload), 1)
    assert row["importChecks"]["rankFields"] == len(SCORING_FACTORS)
    assert row["importChecks"]["rawCsvFields"] == 1
    assert row["importChecks"]["expectedRawCsvFields"] == 2
    assert row["provenance"]["factors"]["uploadId"] == 18
    assert row["provenance"]["factors"]["line"] == 2
    assert row["provenance"]["factors"]["contentSha256"] == "abc"


@pytest.mark.parametrize("value", [True, "72", float("nan"), 101])
def test_normalized_components_refuse_coerced_nonfinite_or_out_of_range_values(payload, value):
    record(payload, "csvRecords")["values"]["growth"] = value
    row = decision(evaluate_playbooks(payload), 1)
    assert row["setupStatus"] == "Needs data" and row["score"] is None
    assert "growth" in row["reason"]


def test_identical_inputs_dedupe_and_same_cutoff_conflicts_fail_only_affected_listing(payload):
    base = evaluate_playbooks(payload)
    payload["csvRecords"].append(deepcopy(record(payload, "csvRecords")))
    assert evaluate_playbooks(payload)["summary"] == base["summary"]
    payload["csvRecords"][-1]["values"]["growth"] = 12
    result = evaluate_playbooks(payload)
    assert decision(result, 1)["setupStatus"] == "Needs data"
    assert "conflict" in decision(result, 1)["reason"].lower()
    assert decision(result, 2)["action"] == "Buy New"


def test_cross_exchange_listings_share_one_issuer_exposure_cap(payload):
    for name in ("universe", "prices", "signals", "csvRecords", "quotes", "evidence"):
        payload[name].append({**deepcopy(record(payload, name)), "market": "BSE"})
    result = evaluate_playbooks(payload)
    issuer_rows = [row for row in result["actionables"] if row["symbol"] == "EXAMPLE01"]
    assert {row["listing"] for row in issuer_rows} == {"NSE:DEMO01", "BSE:DEMO01"}
    assert sum(row["action"] == "Buy New" for row in issuer_rows) == 1
    assert next(row for row in issuer_rows if row["action"] == "Wait")["quantity"] == 0


def test_rejects_future_intraday_bars_and_future_csv_versions(payload):
    bars = record(payload, "prices")["bars"]
    bars.extend([
        {**bars[-1], "asOf": "2026-12-07T15:30:00+05:30", "close": 2000},
        {**bars[-1], "asOf": f"{SESSION}T15:35:00+05:30", "completed": False},
    ])
    future = deepcopy(record(payload, "csvRecords"))
    future["asOf"] = "2026-12-07T15:30:00+05:30"
    future["values"]["trend_strength"] = 0
    payload["csvRecords"].append(future)
    result = evaluate_playbooks(payload)
    assert decision(result, 1)["score"] == 79.33
    assert ranked(result, 1)["importChecks"]["discardedBars"] == 2
    record(payload, "prices")["bars"].pop(40)
    assert decision(evaluate_playbooks(payload), 1)["setupStatus"] == "Needs data"


def test_open_market_can_rank_from_the_last_verified_session_across_weekend(payload):
    payload.update({
        "dailySession": SESSION, "cutoff": "2026-12-07T09:25:00+05:30",
        "executionAsOf": "2026-12-07T09:26:00+05:30",
    })
    payload["portfolio"]["asOf"] = payload["cutoff"]
    for source in ("quotes", "evidence"):
        for row in payload[source]:
            row["asOf"] = payload["executionAsOf"]
    assert decision(evaluate_playbooks(payload), 1)["action"] == "Buy New"
    payload["dailySession"] = "2026-12-07"
    blocked = decision(evaluate_playbooks(payload), 1)
    assert blocked["setupStatus"] == "Needs data"
    assert "exchange session" in blocked["reason"].lower()


@pytest.mark.parametrize("change, status", [
    ({"status": "Needs review"}, "Needs review"),
    ({"status": "Verified material event"}, "Verified material event"),
    ({"publishedAt": "2026-12-07T15:30:00+05:30"}, "Needs review"),
    ({"issuerMatch": "true"}, "Needs review"),
    ({"excerpt": ""}, "Needs review"),
])
def test_evidence_gates_without_rank_weight(payload, change, status):
    record(payload, "evidence").update(change)
    result = evaluate_playbooks(payload)
    row = decision(result, 1)
    assert row["score"] == 79.33
    assert row["action"] == "Wait" and row["quantity"] == 0
    assert row["evidenceOutcome"] == status
    assert all(evidence["rankWeight"] == 0 for evidence in result["evidence"].values())


@pytest.mark.parametrize("change", [
    {"price": 533}, {"asOf": f"{SESSION}T15:20:00+05:30"},
    {"asOf": f"{SESSION}T15:44:00+05:30"}, {"verified": False}, {"price": float("inf")},
])
def test_refuses_out_of_band_stale_or_unverified_quote(payload, change):
    record(payload, "quotes").update(change)
    row = decision(evaluate_playbooks(payload), 1)
    assert row["score"] == 79.33
    assert row["evidenceOutcome"] == "Reviewed · no blocker"
    assert row["action"] == "Wait" and row["quantity"] == 0


@pytest.mark.parametrize("market_open", [False, "true"])
def test_refuses_closed_or_unverified_market_without_changing_rank(payload, market_open):
    record(payload, "quotes")["marketOpen"] = market_open
    row = decision(evaluate_playbooks(payload), 1)
    assert row["score"] == 79.33
    assert row["action"] == "Wait" and row["quantity"] == 0
    assert row["reason"] == "Cash-equity market is closed or unverified"


@pytest.mark.parametrize("available,action,quantity", [(1, "Wait", 0), (3, "Buy New", 2)])
def test_verified_ask_depth_caps_drafts_in_trade_lots(payload, available, action, quantity):
    record(payload, "universe")["lotSize"] = 2
    record(payload, "quotes")["availableQuantity"] = available
    row = decision(evaluate_playbooks(payload), 1)
    assert (row["action"], row["quantity"]) == (action, quantity)
    assert row["sizingLimits"]["Executable quote liquidity"] == quantity


@pytest.mark.parametrize("metadata,expected", [
    ({"marketClosesAt": f"{SESSION}T15:43:00+05:30"}, "Cash-equity market is closed or unverified"),
    ({"lastTradeAt": f"{SESSION}T15:32:00+05:30"}, "Last exchange trade unavailable, stale or unverified"),
    ({"lastTradeAt": f"{SESSION}T15:42:00+05:30"}, "Last exchange trade unavailable, stale or unverified"),
    ({"lotSize": True}, "Quote lot or tick does not match the verified instrument"),
])
def test_rechecks_quote_evidence_at_basket_sizing_cutoff(payload, metadata, expected):
    record(payload, "quotes").update(metadata)
    row = decision(evaluate_playbooks(payload), 1)
    assert row["action"] == "Wait" and row["reason"] == expected
    assert row["nextPrice"] is None
    assert row["observedPrice"] == 515


@pytest.mark.parametrize("available", [0, -1, True, "4", 4.5])
def test_refuses_empty_or_malformed_quote_depth(payload, available):
    record(payload, "quotes")["availableQuantity"] = available
    row = decision(evaluate_playbooks(payload), 1)
    assert row["action"] == "Wait" and row["quantity"] == 0


def test_missing_broker_provenance_blocks_drafts_without_hiding_diagnostics(payload):
    payload["portfolio"]["verified"] = False
    result = evaluate_playbooks(payload)
    assert result["summary"]["scored"] == 6
    assert result["basket"]["rows"] == []
    assert result["basket"]["status"] == "Needs refresh"
    assert decision(result, 9)["action"] == "Review"


@pytest.mark.parametrize("field,value", [
    ("cashFloor", 10000), ("maxIssuerValue", 100), ("maxSectorValue", 100),
    ("maxTradeRisk", 1), ("maxTotalRisk", 20),
])
def test_each_risk_ceiling_can_independently_stop_sizing(payload, field, value):
    payload["settings"]["riskBudget"][field] = value
    row = decision(evaluate_playbooks(payload), 1)
    assert row["score"] == 79.33
    assert row["action"] == "Wait" and row["quantity"] == 0


def test_total_risk_reserves_existing_exposure(payload):
    payload["portfolio"]["holdings"][0]["openRisk"] = 175
    row = decision(evaluate_playbooks(payload), 1)
    assert row["action"] == "Wait" and "total" in row["reason"].lower()


@pytest.mark.parametrize("lots,action,quantity", [(None, "Wait", 0), (4, "Wait", 0), (2, "Buy New", 2)])
def test_broker_lot_constraints_control_drafts(payload, lots, action, quantity):
    record(payload, "universe")["lotSize"] = lots
    row = decision(evaluate_playbooks(payload), 1)
    assert (row["action"], row["quantity"]) == (action, quantity)
