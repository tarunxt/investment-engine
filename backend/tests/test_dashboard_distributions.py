from datetime import date, timedelta
from types import SimpleNamespace
from app.domains.dashboard.distribution_reference import relative, us_classification
from app.domains.dashboard.distribution_sources import setup
from app.domains.dashboard.distributions import holdings


def test_uses_all_settled_rows_and_preserves_unknown_cost():
    rows = [
        {
            "tradingsymbol": f"S{i}",
            "exchange": "NSE",
            "quantity": 2,
            "t1_quantity": 3,
            "average_price": 10,
            "market_value": 25,
        }
        for i in range(8)
    ]
    rows[0]["average_price"] = None
    rows[1]["invested_value"] = 0
    result = holdings(SimpleNamespace(holdings=rows), "india", 1)
    assert len(result) == 8
    assert [r["cost"] for r in result][:3] == [None, 0, 20]


def test_peer_bands_are_inclusive_and_require_five_positive_peers():
    assert relative(8, [10] * 5, "P/E")["valuation"] == "In line"
    assert relative(12, [10] * 5, "P/E")["valuation"] == "In line"
    assert relative(12.01, [10] * 5, "P/E")["valuation"] == "Premium"
    assert not relative(8, [10] * 4 + [None, -2], "P/E")
    assert not relative(-2, [10] * 5, "P/E")
    assert us_classification({"cap": 2e9}, date.today())["cap"] == "Mid cap"


def test_200_distinct_sessions_and_dma_equality():
    days = {(date(2025, 1, 1) + timedelta(days=i)).isoformat(): 20 for i in range(199)}
    assert setup(days, "test") == {}
    days["2026-01-01"] = 20
    result = setup(days, "test")
    assert (
        result["technical"] == "Above both" and result["technical_asof"] == "2026-01-01"
    )
