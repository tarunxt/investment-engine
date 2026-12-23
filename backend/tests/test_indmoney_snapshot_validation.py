import pytest
from types import SimpleNamespace

from app.domains.indmoney_us.service import IndMoneyUsPortfolioService
from app.domains.indmoney_us.snapshot_validation import validate_holdings_snapshot, valuation_only_partial, VALUATION_WARNINGS
from app.shared.exceptions import ValidationException
from test_indmoney_us_parser import RAW_SNAPSHOT


def test_explore_page_cannot_become_a_portfolio_snapshot():
    parsed = IndMoneyUsPortfolioService().parse_snapshot(
        "My US Stocks\nUS Stocks / Explore\nTop Gainers\nNvidia\nNVDA\n$233.95\n"
    )
    with pytest.raises(ValidationException, match="My US Stocks") as error:
        validate_holdings_snapshot(parsed)
    assert error.value.status_code == 422


def test_real_fractional_holdings_are_accepted_without_rewriting():
    parsed = IndMoneyUsPortfolioService().parse_snapshot(RAW_SNAPSHOT)
    validate_holdings_snapshot(parsed)
    assert parsed["holdings"][0]["quantity"] == 1.418367913


@pytest.mark.parametrize("holdings,reported", [
    ([], None),
    ([{"symbol": "ABC", "quantity": None}], 1),
    ([{"symbol": "ABC", "quantity": -1}], 1),
    ([{"symbol": "ABC", "quantity": True}], 1),
    ([{"symbol": "ABC", "quantity": float("nan")}], 1),
    ([{"symbol": "ABC", "quantity": 0.5}], 2),
    ([{"symbol": "ABC", "quantity": 0.5}, {"symbol": "abc", "quantity": 1}], 2),
])
def test_incomplete_holdings_fail_closed(holdings, reported):
    with pytest.raises(ValidationException):
        validate_holdings_snapshot({"holdings": holdings, "reported_holdings_count": reported})

def test_only_explicit_valuation_discrepancies_can_permit_research():
    actual = dict(parse_status="partial", holdings=[{"symbol":"ABC","quantity":0.5}],
                  holdings_count=1, reported_holdings_count=1,
                  parse_warnings=sorted(VALUATION_WARNINGS))
    assert valuation_only_partial(SimpleNamespace(**actual))
    for change in (
        {"reported_holdings_count": None}, {"reported_holdings_count": 2},
        {"holdings_count": 2}, {"parse_warnings": []},
        {"parse_warnings": ["Unknown discrepancy", *VALUATION_WARNINGS]},
        {"holdings": [{"symbol":"ABC","quantity":None}]},
        {"holdings": [{"symbol":"ABC","quantity":float("nan")}]},
        {"holdings": [{"symbol":"ABC","quantity":True}]},
        {"holdings": [{"symbol":"ABC","quantity":1},{"symbol":"abc","quantity":1}],
         "reported_holdings_count":2,"holdings_count":2},
    ):
        assert not valuation_only_partial(SimpleNamespace(**{**actual, **change}))
