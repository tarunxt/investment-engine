import json
from types import SimpleNamespace
from unittest.mock import Mock

from app.domains.ai_providers.base import AIProviderResponse
from app.domains.runs.final_score_math import ACTION_HEADER
from app.domains.scorecards import rebalance_output as out, rebalance_recovery
from app.domains.scorecards.rebalance_worker import execute


INDIA = "NSE:ONE"
US = "NASDAQ:TWO"
AS_OF = "2026-11-30T22:00:00+00:00"


def _packet(market="india", *, units=0, price=100):
    return {
        "market": market, "units": units, "settled": units, "price": price,
        "allowed": {factor: [factor] for factor in out.FACTORS},
        "refs": {
            factor: {"kind": "history", "url": "https://example.test/bar", "as_of": AS_OF}
            for factor in out.FACTORS
        },
    }


def _record(key, action="Hold", **plan):
    return {
        "listing": key, "action": action,
        "factors": {factor: {"score": 0, "why": "Verified neutral", "ref": factor} for factor in out.FACTORS},
        **plan,
    }


def _project(packets, *slots):
    jobs = [
        (SimpleNamespace(id=i, model="model", status="partial", runtime_metadata_json={"rebalance_records": saved}),
         i, list(packets), [], {"packets": packets})
        for i, saved in enumerate(slots)
    ]
    return out.project({"stocks": [{"listing": key} for key in packets]}, jobs)


def test_duplicate_members_and_nonfinite_or_oversized_numbers_are_isolated():
    packets = {INDIA: _packet(), US: _packet("us")}
    us = json.dumps(_record(US, "Buy New", delta=0.125, entry=123, stop=100, target=130))
    us = us.replace('"entry": 123', '"entry": ' + ('9' * 315)).replace('"stop": 100', '"stop": NaN')
    duplicated = '{"listing": "NSE:ONE", "action": "Hold", "action": "Buy New"}'
    rows, parsed, validation = out.parse_page('{"records": [' + duplicated + ',' + us + ']}', packets)
    assert parsed == [US]
    assert validation["records"] == {INDIA: "duplicate_member"}
    assert validation["fields"][US]["entry"] == validation["fields"][US]["stop"] == "invalid_field"
    assert rows[US]["delta"] == 0.125 and rows[US]["technical-short"]["score"] == 0
    assert rows[INDIA]["action"] is None
    assert not out.read_records(us + "\n" + us, packets)


def test_unassessed_placeholder_is_not_a_contributing_model():
    packets = {INDIA: _packet()}
    rows, parsed, validation = out.parse_page("", packets)
    result = _project(packets, {"rows": rows, "calls": [{
        "listings": [INDIA], "parsed_listings": parsed, "validation": validation,
    }]})
    assert result["rows"][0]["model_count"] == 0
    assert result["rows"][0]["coverage"] == "Unassessed"
    assert result["unassessed_trace"][INDIA] == ["Job #0: Missing assigned listing in response"]


def test_us_fractional_plan_and_its_recovery_share_market_quantity_rules():
    sale = _record(US, "Trim", delta=-0.125)
    us_packet = _packet("us", units=0.375, price=None)
    india_packet = _packet(units=3, price=None)
    us_rows = out.validated(json.dumps(sale), {US: us_packet})
    assert out.validated(json.dumps(sale), {US: india_packet})[US]["delta"] is None
    result = _project({US: us_packet}, {"rows": us_rows})
    view = result["rows"][0]["sizing_rows"][0]
    assert view["Final Units"] == 0.25 and view["Total Buy Amount"] == 0
    assert out.display_row(US, {"action": "Sell All"}, us_packet)["Units Change"] == -0.375
    parent = {"id": 91, "rows": [{**result["rows"][0], "sizing_rows": [], "trade_gaps": {"1": ["delta"]}}]}
    assert rebalance_recovery.combine(parent, result, {US: ["delta"]}, market="us")["rows"][0]["sizing_rows"] == [view]
    assert rebalance_recovery.combine(parent, result, {US: ["delta"]})["rows"][0]["sizing_rows"] == []


def test_repair_preserves_the_original_plan_when_interacting_fields_fail():
    packet = _packet()
    selected = {INDIA: packet}
    original = out.validated(json.dumps(_record(INDIA, "Buy New", delta=2, entry=100, stop=90, target=110)), selected)
    bad_patch = out.validated(json.dumps(_record(INDIA, "Buy New", stop=95, target=98)), selected)
    out.merge(original, bad_patch, {INDIA: ["stop", "target"]}, selected)
    assert original[INDIA]["stop"] == 90 and original[INDIA]["target"] == 110
    fixed = out.validated(json.dumps(_record(INDIA, "Buy New", stop=95, target=112)), selected)
    out.merge(original, fixed, {INDIA: ["stop", "target"]}, selected)
    assert original[INDIA]["stop"] == 95 and original[INDIA]["target"] == 112
    single_view = out.display_row(INDIA, original[INDIA], packet)
    assert single_view[ACTION_HEADER] == "Buy New" and single_view["Units Change"] == 2
    assert out.repairable(original, {INDIA: {**packet, "price": None}}) == {}


def test_worker_compacts_paid_prompt_and_repair_keeps_the_locked_plan():
    packet = _packet()
    invalid = _record(INDIA, "Buy New", delta=1, entry=100, stop=101, target=110)
    repaired = {"listing": INDIA, "stop": 95}
    provider = Mock()
    provider.generate.side_effect = [
        AIProviderResponse(json.dumps(row), 1, 1, 0.01, "example", "example")
        for row in (invalid, repaired)
    ]
    prompt = out.instructions(11, {"as_of": AS_OF, "context": {"currency": "INR"}, "listings": {INDIA: packet}})
    result, saved = execute(provider, "example", prompt, {"rebalance_v2": 11, "listings": [INDIA]}, lambda _: None)
    first, repair = [call.kwargs["prompt"] for call in provider.generate.call_args_list]
    assert "https://example.test/bar" in result.content and "https://example.test/bar" not in first
    assert json.loads(first.splitlines()[-1])["portfolio"]["currency"] == "INR"
    repair_row = json.loads(repair.splitlines()[-1])["listings"][INDIA]
    assert repair_row["locked_plan"] == {"action": "Buy New", "delta": 1, "entry": 100, "target": 110}
    assert saved["missing"] == {} and saved["rows"][INDIA]["stop"] == 95
