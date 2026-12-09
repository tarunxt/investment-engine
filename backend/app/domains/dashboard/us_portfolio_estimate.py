"""Value saved INDmoney quantities using quotes already collected by the dashboard."""

import logging
from datetime import UTC, datetime
from typing import NamedTuple

from redis.exceptions import RedisError

from app.domains.scorecards.us_market_sessions import session_schedule
from app.domains.zerodha.upstox_quote_guard import redis_client

from .distribution_cache import read_us_prices
from .distributions import finite, holdings
from .market_sessions import session_open
from .schemas import DashboardUsPortfolioEstimate

log = logging.getLogger(__name__)


class MarkedPortfolio(NamedTuple):
    estimate: DashboardUsPortfolioEstimate
    day_pnl: float | None = None
    day_percent: float | None = None


class HoldingPrice(NamedTuple):
    at: datetime
    price: float
    previous_close: float | None


def holding_price(listing, mark, day, previous_session, opening, cutoff):
    if not isinstance(mark, dict) or mark.get("session") != day.isoformat():
        return None
    observed_listing = mark.get("listing")
    if observed_listing != listing:
        # Bare INDmoney tickers were resolved to one exchange when the chart was collected.
        if (not listing.startswith("US:") or not isinstance(observed_listing, str)
                or observed_listing.partition(":")[2] != listing.partition(":")[2]):
            return None
    price = finite(mark.get("last_price"))
    if price is None or price <= 0 or not isinstance(mark.get("traded_at"), str):
        return None
    try:
        stamp = datetime.fromisoformat(mark["traded_at"])
    except ValueError:
        return None
    if stamp.tzinfo is None or not opening <= stamp <= cutoff:
        return None
    previous = finite(mark.get("previous_close")) if mark.get("previous_session") == previous_session.isoformat() else None
    return HoldingPrice(stamp, price, previous if previous and previous > 0 else None)


def value_positions(positions, prices, captured_at, day, now):
    schedule = session_schedule(day, 14)
    if not positions or len(schedule) < 2 or schedule[-1][0] != day:
        return None
    previous_session = schedule[-2][0]
    opening = session_open("us", day, schedule[-1][1])
    cutoff = min(now, schedule[-1][1])
    value = previous_value = 0.0
    missing_previous = False
    stamps = []
    for listing, quantity in positions.items():
        mark = holding_price(listing, prices.get(listing), day, previous_session, opening, cutoff)
        if mark is None:
            continue
        stamps.append(mark.at)
        value += quantity * mark.price
        if mark.previous_close is None:
            missing_previous = True
        else:
            previous_value += quantity * mark.previous_close

    complete = len(stamps) == len(positions)
    estimate = DashboardUsPortfolioEstimate(
        quantities_captured_at=captured_at if captured_at.tzinfo else captured_at.replace(tzinfo=UTC),
        holdings_count=len(positions),
        priced_count=len(stamps),
        market_value=finite(value) if complete else None,
        first_price_at=min(stamps, default=None),
        last_price_at=max(stamps, default=None),
    )
    if estimate.market_value is None or missing_previous or finite(previous_value) is None or previous_value <= 0:
        return MarkedPortfolio(estimate)
    day_pnl = value - previous_value
    percent = finite(day_pnl / previous_value * 100)
    return MarkedPortfolio(estimate, day_pnl, percent) if percent is not None else MarkedPortfolio(estimate)


async def estimate_us_portfolio(owner, snapshot, day, now):
    raw = snapshot.holdings or []
    if (not raw or snapshot.parse_status == "unparsed" or len(raw) != snapshot.holdings_count
            or snapshot.reported_holdings_count not in (None, len(raw))):
        return None
    positions = {}
    rows = []
    for raw_holding, row in zip(raw, holdings(snapshot, "us", owner), strict=True):
        quantity = finite(raw_holding.get("quantity")) if isinstance(raw_holding, dict) else None
        if quantity is None or quantity < 0 or not row["symbol"] or row["listing"] in positions:
            return None
        if quantity > 0:
            positions[row["listing"]] = quantity
            rows.append(row)
    if not rows:
        return None
    try:
        async with redis_client() as cache:
            prices = await read_us_prices(cache, owner, rows, day.isoformat())
    except (RedisError, OSError, RuntimeError):
        log.info("Saved US portfolio prices are unavailable")
        prices = {}
    return value_positions(positions, prices, snapshot.captured_at, day, now)
