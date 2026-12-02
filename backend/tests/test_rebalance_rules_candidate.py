import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.domains.runs.final_score_math import ACTION_HEADER
from app.domains.scorecards import rebalance_output, rebalance_recovery, rebalance_rules


AS_OF = "2026-12-02T22:00:00+00:00"
FILING_AS_OF = "2026-11-15T08:30:00+00:00"
THESIS = {"score": 2, "why": "Disclosure documents a customer renewal.", "ref": "r1"}


def packet(listing, currency, *, units=0):
    close = ("2026-12-02T15:30:00+05:30" if currency == "INR" else "2026-12-02T16:00:00-05:00")
    market, basis = ("india", "venue-raw") if currency == "INR" else ("us", "provider-split-adjusted")
    instrument = "INDEMO123456" if market == "india" else "FIGI:DEMO"
    refs = {}
    allowed = {}
    for key, sessions in (("technical-short", 20), ("technical-medium", 60), ("technical-long", 200)):
        refs[key] = {"kind": "history", "url": f"https://exchange.example/{sessions}", "as_of": close,
                     "sessions": sessions, "start": 100, "close": 120, "low_close": 90, "high_close": 122,
                     "mean_close": 108}
        allowed[key] = [key]
    refs["r1"] = {
        "kind": "results", "url": "https://exchange.example/results", "as_of": FILING_AS_OF, "facts": [
            {"period": ["2026-07-01", "2026-09-30"], "values": {"Revenue": [150, currency], "ProfitLoss": [28, currency]}},
            {"period": ["2025-07-01", "2025-09-30"], "values": {"Revenue": [100, currency], "ProfitLoss": [20, currency]}},
            {"period": ["2025-04-01", "2026-03-31"], "values": {"Revenue": [400, currency], "ProfitLoss": [80, currency]}},
            {"period": ["2024-04-01", "2025-03-31"], "values": {"Revenue": [300, currency], "ProfitLoss": [60, currency]}},
        ],
    }
    allowed.update({"fundamentals-short": ["r1"], "fundamentals-medium-long": ["r1"], "cruxx": ["r1"]})
    return {"price": 120, "last_session": "2026-12-02", "verified_listing": listing, "refs": refs, "allowed": allowed,
            "units": units, "settled": units, "currency": currency, "instrument_id": instrument,
            "price_evidence": {"kind": "verified-close", "listing": listing, "currency": currency,
                               "as_of": close, "session": "2026-12-02", "source_url": refs["technical-short"]["url"],
                               "price": 120, "vintage": "point_in_time", "adjustment_basis": basis,
                               "market": market, "instrument_id": instrument, "observed_at": AS_OF}}


@pytest.mark.parametrize("market,listing,currency", [("india", "NSE:DEMO", "INR"), ("us", "NASDAQ:DEMO", "USD")])
def test_candidate_projection_scores_frozen_facts_and_keeps_all_29_columns(market, listing, currency):
    source = packet(listing, currency)
    research = {"packets": {listing: source}, "version": 4}
    manifest = {"market": market, "currency": currency, "as_of": AS_OF, "research_horizon_weeks": [2, 12],
                "stocks": [{"listing": listing, "units": 0, "settled": 0}]}
    replies = json.dumps({"listing": listing, "action": "Buy New", "delta": 9999, "confidence": 100,
                          "factors": {"cruxx": THESIS, "technical-short": THESIS}})
    parsed, _, _ = rebalance_output.parse_page(replies, research["packets"], thesis_only=True)
    job = SimpleNamespace(id=7, status="completed", model="fixture", runtime_metadata_json={
        "rebalance_records": {"rows": parsed, "routing": {"mode": "lean-v1", "paid_requests": 1}}})
    jobs = [(job, 0, [listing], None, research)]
    [row] = (result := rebalance_output.project(manifest, jobs, rubric_mode="candidate", research=research))["rows"]

    assert row["price_evidence"]["listing"] == listing
    assert row["price_evidence"]["currency"] == currency
    assert row["coverage"] == "Complete" and row["score"] > 80
    assert row["action"] == "Buy New"
    assert result["model_routing"]["paid_requests"] == 1
    assert row["rule_plan"]["stop"] < row["rule_plan"]["entry_low"] < row["rule_plan"]["entry_high"] < row["rule_plan"]["target"]
    assert row["rule_plan"]["price_source"] == row["price_evidence"]["url"]
    assert row["factor_sources"]["fundamentals-short"]["url"] == research["packets"][listing]["refs"]["r1"]["url"]
    assert row["factor_sources"]["technical-short"]["method"] == "dated adjusted closes"
    assert row["factor_sources"]["cruxx"]["why"] == THESIS["why"]
    assert row["rule_display"]["Technical Setup"] != "-"
    assert row["rule_display"][ACTION_HEADER] == "Buy New"
    assert "–" in row["rule_display"]["Entry Range"]
    assert row["rule_display"]["Weeks"] == "2–12"
    assert row["rule_display"]["Confidence Score (0-100)"] == "-"
    assert row["rule_display"]["Units to Buy"] == "-"
    assert row["sizing_rows"] == []
    assert tuple(row["rule_display"]) == rebalance_output.HEADERS["rebalance"]
    assert len(row["rule_display"]) == 29

    [old] = rebalance_output.project(manifest, jobs)["rows"]
    [shadow] = rebalance_output.project(manifest, jobs, rubric_mode="shadow")["rows"]
    assert shadow["rubric_shadow"] == {key: value for key, value in row.items() if key not in ("listing", "raw_rows")}
    assert {key: value for key, value in shadow.items() if key != "rubric_shadow"} == old


def test_candidate_keeps_no_job_frozen_universe_and_rejects_bad_facts():
    listing, currency = "NSE:DEMO", "INR"
    frozen = packet(listing, currency, units=0)
    frozen["refs"]["r1"]["facts"][1]["values"] = {"Revenue": [100, "USD"], "ProfitLoss": [20, "USD"]}
    future = deepcopy(frozen)
    future["refs"]["r1"]["as_of"] = "2026-12-03T21:00:00+00:00"
    frozen["allowed"]["cruxx"].append("technical-short")
    book = {"as_of": AS_OF, "market": "india",
            "stocks": [{"listing": listing, "units": 0, "settled": 0}, {"listing": "NSE:GAP", "units": None}]}
    [rated, waiting] = rebalance_output.project(book, [], rubric_mode="candidate", research={"packets": {listing: frozen}})["rows"]
    assert rated["signed_terms"]["fundamentals-short"] is None
    assert rated["signed_terms"]["fundamentals-medium-long"] is not None
    assert rated["score"] > 50 and rated["coverage"] == "Partial"
    assert waiting["coverage"] == "Unassessed" and waiting["score"] is None
    assert waiting["rule_display"]["Current Units"] == "-"

    rejected = rebalance_rules.assess(future, AS_OF, THESIS, listing=listing, currency=currency)
    assert set(rejected["factor_sources"]) == {"technical-short", "technical-medium", "technical-long"}
    future["verified_listing"] = "NSE:WRONG"
    wrong = rebalance_rules.assess(future, AS_OF, THESIS, listing=listing, currency=currency)
    assert wrong["rule_plan"] is None and wrong["price_evidence"] is None
    assert wrong["factor_sources"] == {}
    rows, _, diagnostics = rebalance_output.parse_page(
        json.dumps({"listing": listing, "factors": {"cruxx": {**THESIS, "ref": "technical-short"}}}),
        {listing: frozen}, thesis_only=True,
    )
    assert rows[listing]["cruxx"] is None
    assert diagnostics["fields"][listing]["cruxx"] == "invalid_field"
    assert rebalance_output.repairable(rows, {listing: frozen}, thesis_only=True) == {listing: ["cruxx"]}


def test_recent_verified_close_without_long_window_and_later_recovery_do_not_masquerade_as_complete():
    listing, currency = "NASDAQ:DEMO", "USD"
    source = packet(listing, currency)
    source["price_evidence"].update(vintage="later_recovery", observed_at="2026-12-02T22:05:00+00:00")
    recovered = rebalance_rules.assess(source, AS_OF, THESIS, listing=listing, currency=currency)
    assert recovered["price_evidence"]["vintage"] == "later_recovery"
    assert recovered["coverage"] == "Partial"
    del source["refs"]["technical-short"]
    thin = rebalance_rules.assess(source, AS_OF, THESIS, listing=listing, currency=currency)
    assert thin["price_evidence"]["price"] == 120
    assert thin["rule_plan"] is None
    source["price_evidence"] = None
    assert rebalance_rules.assess(source, AS_OF, THESIS, listing=listing, currency=currency)["price_evidence"] is None
    source.pop("price_evidence")
    assert rebalance_rules.assess(source, AS_OF, THESIS, listing=listing, currency=currency)["price_evidence"]["vintage"] == "historical_replay"


@pytest.mark.parametrize("field,value", [("instrument_id", "wrong"), ("observed_at", None),
                                         ("adjustment_basis", "venue-raw"), ("market", "india")])
def test_candidate_rejects_incomplete_or_mismatched_typed_close(field, value):
    listing, currency = "NASDAQ:DEMO", "USD"
    source = packet(listing, currency)
    source["price_evidence"][field] = value
    result = rebalance_rules.assess(source, AS_OF, THESIS, listing=listing, currency=currency)
    assert result["price_evidence"] is None and result["rule_plan"] is None


def test_candidate_retry_keeps_accepted_components_and_prevents_reweighting_with_legacy_policy():
    legacy_row = {"listing": "NSE:DEMO", "rubric_version": rebalance_rules.RULES_VERSION,
                  "signed_terms": {"technical-short": 3, "cruxx": None}, "score": 61.5385,
                  "factor_sources": {"technical-short": {"score": 3}}}
    parent = {"id": 9, "rubric_version": rebalance_rules.RULES_VERSION, "rows": [legacy_row]}
    missing = rebalance_recovery.gaps(parent)
    assert missing == {"NSE:DEMO": ["cruxx"]}
    changed = {"id": 10, "rows": [{**legacy_row, "score": 62,
                                 "factor_sources": {"technical-short": {"score": 2}, "cruxx": {"score": 1}}}]}
    assert rebalance_recovery.combine(parent, changed, missing)["rows"] == [legacy_row]
    changed["rows"][0]["factor_sources"]["technical-short"]["score"] = 3
    assert rebalance_recovery.combine(parent, changed, missing)["rows"][0]["score"] == 62
