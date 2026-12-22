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


def test_us_after_hours_broker_snapshot_is_not_a_verified_regular_closing_value():
    day = date(2026, 12, 11)
    close = datetime(2026, 12, 11, 21, tzinfo=UTC)
    snapshot = SimpleNamespace(
        captured_at=datetime(2026, 12, 11, 22, tzinfo=UTC),
        market_session_date=day, parse_status="parsed",
        reported_holdings_count=2, holdings_count=2, current_value=250.0,
    )
    # An after-hours INDmoney snapshot does not establish the regular close.
    assert broker_market_values("us", [snapshot], {day: close}) == {}
    points, *_ = pnl_days([day], {}, {}, {}, {day: (250.0, "reconstructed")})
    assert points[0].market_value == 250
    assert points[0].pnl is None
    snapshot.captured_at = datetime(2026, 12, 11, 20, tzinfo=UTC)
    assert broker_market_values("us", [snapshot], {day: close}) == {}



@pytest.mark.asyncio
async def test_annual_price_replay_makes_bounded_progress_over_symbol_limit(monkeypatch):
    from app.domains.dashboard import pnl_backfill_prices as prices
    from app.domains.dashboard.pnl_replay import Equity

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

    async def saved(*args):
        return {}

    requested = []
    day = date(2026, 5, 1)

    async def chart(client, listing, now, completed_day, *, closing_history):
        requested.append(listing)
        closing_history.append(({day.isoformat(): 100.0}, None))

    monkeypatch.setattr(prices, "AsyncSessionLocal", Session)
    monkeypatch.setattr(prices.httpx, "AsyncClient", lambda **kwargs: Session())
    monkeypatch.setattr(prices, "saved_closes", saved)
    monkeypatch.setattr(prices, "public_chart", chart)
    monkeypatch.setattr(prices, "MAX_LOOKUPS", 2)
    equities = {str(i): Equity(str(i), "US", None) for i in range(3)}
    required = {key: {day} for key in equities}
    result = await prices.closing_histories("us", equities, required, datetime.now(UTC))
    assert len(requested) == 2
    assert len(result) == 2
    remaining = {key: dates for key, dates in required.items() if key not in result}
    second = await prices.closing_histories("us", equities, remaining, datetime.now(UTC))
    assert set(result) | set(second) == set(equities)
