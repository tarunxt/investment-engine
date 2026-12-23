from decimal import Decimal

import pytest

from app.domains.scorecards.final import (
    calculate_final,
    compare_rebalance_sizing,
    pin_rebalance_policy,
    policy,
)
from app.domains.scorecards.investor_profiles import VERSION as PROFILE_VERSION
from app.domains.scorecards.prompts import CARDS
from app.domains.scorecards.rebalance_rules import RULES_VERSION


CUTOFF = "2026-07-02T23:00:00+00:00"
CLOSE = "2026-07-02T19:00:00+00:00"
SEEN = "2026-07-02T21:00:00+00:00"


def scenario(market="india", *, total=100_000, settled=0, units=0, with_funds=True):
    india = market == "india"
    currency = "INR" if india else "USD"
    source = "zerodha_equity_delivery_cash" if india else "indmoney_us_cash_available_to_trade"
    stocks, cards = [], []
    for i in range(13):
        exchange = "NSE" if india else "NASDAQ"
        listing = f"{exchange}:STOCK{i:02}"
        identity = listing if india else f'us:["stock{i:02}","XNAS","common"]'
        instrument = f"IN00000000{i:02}" if india else identity
        held = {"units": units, "settled": settled, "value": units * 101} if i == 12 else {
            "units": 0, "settled": 0, "value": 0,
        }
        stocks.append({"listing": listing, "identity": identity, "exchange": exchange, "currency": currency,
                       **({"isin": instrument} if india else {}), **held})
        cards.append({"listing": listing, "rubric_version": RULES_VERSION, "action": "Buy New",
                      "coverage": "Complete", "score": 99 - i,
                      "raw_rows": [{"Units Change": 999_999}],
                      "price_evidence": {"kind": "verified-close", "listing": listing, "market": market,
                                         "currency": currency, "instrument_id": instrument,
                                         "price": 101, "as_of": CLOSE, "observed_at": SEEN,
                                         "session": "2026-07-02", "source_url": "https://example.org/price",
                                         "vintage": "point_in_time",
                                         "adjustment_basis": "venue-raw" if india else "provider-split-adjusted"}})
    manifest = {"market": market, "as_of": CUTOFF, "snapshot_at": SEEN, "stocks": stocks,
                "funds": {"type": "available_margin" if india else "wallet_balance", "value": total}}
    if with_funds:
        manifest["spendable_cash"] = {"amount": total, "currency": currency, "as_of": SEEN, "source": source}
    outputs = {"rebalance": {"rows": cards, "rebalance_version": 2, "rubric_version": RULES_VERSION,
                             "rebalance_policy": {"mode": "candidate"}}}
    config = policy({**dict.fromkeys(CARDS, 0), "rebalance": 100}, {})
    return manifest, outputs, config


def final(manifest, outputs, config):
    return calculate_final(manifest, outputs, pin_rebalance_policy(config, outputs))


@pytest.mark.parametrize("market,whole", [("india", True), ("us", False)])
def test_joint_native_cash_reserve_caps_and_precision(market, whole):
    manifest, outputs, config = scenario(market)
    rows = final(manifest, outputs, config)
    assert rows == final({**manifest, "stocks": list(reversed(manifest["stocks"]))}, outputs, config)
    planned = [row for row in rows if row["trade_eligible"]]
    assert 0 < len(planned) == len(manifest["stocks"])
    assert all((isinstance(row["suggested_units"], int) if whole else row["suggested_units"] > 0) for row in planned)
    if not whole:
        assert any(not isinstance(row["suggested_units"], int) for row in planned)
    receipts = [row["sizing_plan"] for row in planned]
    spend = sum(Decimal(str(row[name])) for row in receipts for name in ("gross_amount", "fee_buffer"))
    assert spend <= 95_000
    assert receipts[-1]["budget_remaining"] == float(95_000 - spend)
    assert all(row["reserve"] == 5_000 and row["gross_amount"] <= 9_500 for row in receipts)
    assert all(row["price_listing"] == actual["listing"] for row, actual in zip(receipts, planned))


@pytest.mark.parametrize("market", ["india", "us"])
def test_generic_broker_funds_and_sale_proceeds_do_not_fund_buys(market):
    manifest, outputs, config = scenario(market, units=10, settled=10, with_funds=False)
    outputs["rebalance"]["rows"][-1]["score"] = 10
    *buys, sale = final(manifest, outputs, config)
    assert all(row["action"] == "Buy New" and row["suggested_units"] is None and not row["trade_eligible"]
               and row["sizing_reason"] == "Verified spendable cash unavailable" for row in buys)
    assert sale["action"] == "Sell All" and sale["suggested_units"] == 10 and sale["trade_eligible"]


@pytest.mark.parametrize("funds", [{"currency": "USD"}, {"amount": True}, {"amount": float("inf")},
                                   {"as_of": "2026-07-01T15:00:00+00:00"}, {"as_of": "2026-07-03T01:00:00+00:00"}])
def test_wrong_currency_invalid_or_stale_cash_blocks_a_trade(funds):
    manifest, outputs, config = scenario()
    manifest["spendable_cash"].update(funds)
    assert {row["sizing_reason"] for row in final(manifest, outputs, config)} == {"Verified spendable cash unavailable"}


@pytest.mark.parametrize("gap", [
    {"source_url": "https://["}, {"listing": "BSE:STOCK00"}, {"currency": "USD"},
    {"instrument_id": "IN1000000000"}, {"adjustment_basis": "unverified-provider"}, {"observed_at": None},
    {"vintage": "later_recovery"}, {"observed_at": "2026-07-03T00:00:00+00:00"}, {"price": float("nan")},
])
def test_invalid_price_does_not_fail_other_listings(gap):
    manifest, outputs, config = scenario()
    outputs["rebalance"]["rows"][0]["price_evidence"].update(gap)
    row, *others = final(manifest, outputs, config)
    assert row["suggested_units"] is None and row["sizing_reason"] == "Verified decision-session price unavailable"
    assert all(row["trade_eligible"] for row in others)


def test_india_contender_cannot_use_isin_without_same_listing_corroboration():
    manifest, outputs, config = scenario()
    stock = manifest["stocks"][0]
    instrument = stock.pop("isin")
    outputs["technical"] = {"rows": [{"listing": stock["listing"], "technical_v3": {
        "version": 3, "listing": stock["listing"], "session": "2026-07-02", "as_of": CUTOFF,
        "sources": {"stock": {"instrument": instrument, "action_url": "https://example.org/actions"}},
    }}]}
    assert final(manifest, outputs, config)[0]["trade_eligible"]
    outputs["technical"]["rows"][0]["technical_v3"]["canonical_listing"] = "BSE:STOCK00"
    assert not final(manifest, outputs, config)[0]["trade_eligible"]


@pytest.mark.parametrize("market,settled,expected", [("india", 3, 1), ("us", 3.123456, 1.561728)])
def test_trim_does_not_sell_unsettled_units(market, settled, expected):
    manifest, outputs, config = scenario(market, settled=settled, units=settled + 1)
    outputs["rebalance"]["rows"][-1]["score"] = 25
    assert final(manifest, outputs, config)[-1]["suggested_units"] == expected
    outputs["rebalance"]["rows"][-1]["score"] = 14
    row = final(manifest, outputs, config)[-1]
    assert row["action"] == "Sell All" and row["suggested_units"] is None and not row["trade_eligible"]


def test_held_issuer_exposure_and_duplicate_candidate_venue_are_capped_jointly():
    manifest, outputs, config = scenario(units=40, settled=40)
    rebal = outputs["rebalance"]["rows"]
    stocks = manifest["stocks"]
    rebal[0]["price_evidence"]["instrument_id"] = stocks[0]["isin"] = stocks[-1]["isin"]
    rows = final(manifest, outputs, config)
    assert rows[0]["sizing_plan"]["gross_amount"] + stocks[-1]["value"] <= rows[0]["sizing_plan"]["issuer_cap"]
    assert rows[-1]["sizing_reason"] == "Issuer already assigned to a higher-ranked listing"
    stocks[-1]["venue_listings"] = ["NSE:DUAL", "BSE:DUAL"]
    rebal[-1]["score"] = 14
    assert final(manifest, outputs, config)[-1]["sizing_reason"] == "Review settled holdings by broker venue before selling"


def test_cash_freed_by_small_issuer_headroom_is_redistributed():
    manifest, outputs, config = scenario("us", units=90, settled=90)
    rows = final(manifest, outputs, config)
    capped = rows[-1]["sizing_plan"]
    assert capped["gross_amount"] + manifest["stocks"][-1]["value"] <= capped["issuer_cap"]
    assert capped["budget_remaining"] < 1


def test_shadow_and_historical_outputs_leave_current_sizing_untouched():
    manifest, outputs, config = scenario()
    candidate = outputs["rebalance"]
    candidate["rebalance_policy"]["mode"] = "shadow"
    candidate["rubric_shadow_version"] = candidate.pop("rubric_version")
    for row in candidate["rows"]:
        row["rubric_shadow"] = dict(row)
        row["action"] = None
    published = final(manifest, outputs, config)
    shadow = compare_rebalance_sizing(manifest, outputs, config)
    assert shadow["review_only"] and shadow["rows"][0]["suggested_units"] < 100
    assert published == final(manifest, outputs, config)
    assert published[0]["suggested_units"] == 999_999 and "sizing_plan" not in published[0]


def test_coverage_adjusted_stage_four_does_not_shrink_rubric_twice():
    manifest, outputs, config = scenario()
    outputs["rebalance"]["rows"][0].update(score=60, coverage="Partial", available_weight=3, expected_weight=13)
    row = next(r for r in final(manifest, outputs, {**config, "formula_version": PROFILE_VERSION})
               if r["listing"] == manifest["stocks"][0]["listing"])
    assert row["scores"]["rebalance"] == row["final"] == 60
    assert row["score_details"]["rebalance"]["evidence"] == 3 / 13
    assert row["status"] == "Provisional" and not row["trade_eligible"]


@pytest.mark.parametrize("deterministic", [False, True])
def test_valuation_only_partial_blocks_both_buy_and_sell_sizing(deterministic):
    manifest, outputs, config = scenario("us", units=10, settled=10)
    outputs["rebalance"]["rows"][-1]["score"] = 10
    manifest["holdings_reconciliation"] = "valuation_only_partial"
    if deterministic:
        config = pin_rebalance_policy(config, outputs)
    rows = calculate_final(manifest, outputs, config)
    assert any(row["final"] is not None for row in rows)
    assert all(row["action"] is None and row["suggested_units"] is None and not row["trade_eligible"]
               and "Portfolio totals do not reconcile" in row["sizing_reason"] for row in rows)
