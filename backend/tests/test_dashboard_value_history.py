from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from app.domains.dashboard.pnl_history import broker_market_values, pnl_days
from app.domains.dashboard.pnl_replay import price_portfolio


def test_value_history_uses_held_quantity_and_provenance():
    prior, day = date(2026, 12, 10), date(2026, 12, 11)
    closes = {"NYSE:TEST": ({prior.isoformat(): 100, day.isoformat(): 110}, None)}
    reconstructed = price_portfolio({"NYSE:TEST": 5}, closes, prior, day, include_value=True)
    assert reconstructed == {"pnl": 50.0, "return_pct": 10.0, "market_value": 550.0}
    days, total, percent, count = pnl_days(
        [prior, day], {}, {}, {day: (50, 10)}, {day: (550, "reconstructed")},
    )
    assert days[0].market_value is None
    assert days[1].market_value == 550
    assert days[1].value_source == "reconstructed"
    assert total == 50 and percent == pytest.approx(10) and count == 1


def test_actual_closing_value_without_daily_pnl_is_retained():
    day = date(2026, 12, 11)
    close = datetime(2026, 12, 11, 21, tzinfo=UTC)
    snapshot = SimpleNamespace(
        captured_at=datetime(2026, 12, 11, 22, tzinfo=UTC),
        market_session_date=day, parse_status="parsed",
        reported_holdings_count=2, holdings_count=2, current_value=250.0,
    )
    assert broker_market_values("us", [snapshot], {day: close}) == {day: 250.0}
    points, *_ = pnl_days([day], {}, {}, {}, {day: (250.0, "broker")})
    assert points[0].market_value == 250
    assert points[0].pnl is None
    snapshot.captured_at = datetime(2026, 12, 11, 20, tzinfo=UTC)
    assert broker_market_values("us", [snapshot], {day: close}) == {}
