"""Value saved INDmoney quantities using collected or supplied market prices."""

import logging
from datetime import UTC, datetime
from typing import Literal, NamedTuple

from redis.exceptions import RedisError

from app.domains.scorecards.us_market_sessions import session_schedule
from app.domains.zerodha.upstox_quote_guard import redis_client
from app.shared.exceptions import ValidationException

from .distribution_cache import read_us_prices, save_us_prices
from .distributions import finite, holdings
from .market_sessions import NEW_YORK, session_open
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
    source: Literal["yahoo_finance", "imported"]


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
    source = "imported" if mark.get("source") == "imported" else "yahoo_finance"
    return HoldingPrice(stamp, price, previous if previous and previous > 0 else None, source)


def value_positions(positions, prices, snapshot_id, captured_at, day, now):
    schedule = session_schedule(day, 14)
    if not positions or len(schedule) < 2 or schedule[-1][0] != day:
        return None
    previous_session = schedule[-2][0]
    opening = session_open("us", day, schedule[-1][1])
    cutoff = min(now, schedule[-1][1])
    value = previous_value = 0.0
    missing_previous = False
    stamps = []
    sources = set()
    for listing, quantity in positions.items():
        mark = holding_price(listing, prices.get(listing), day, previous_session, opening, cutoff)
        if mark is None:
            continue
        stamps.append(mark.at)
        sources.add(mark.source)
        value += quantity * mark.price
        if mark.previous_close is None:
            missing_previous = True
        else:
            previous_value += quantity * mark.previous_close

    complete = len(stamps) == len(positions)
    estimate = DashboardUsPortfolioEstimate(
        snapshot_id=snapshot_id,
        quantities_captured_at=captured_at if captured_at.tzinfo else captured_at.replace(tzinfo=UTC),
        holdings_count=len(positions),
        priced_count=len(stamps),
        market_value=finite(value) if complete else None,
        first_price_at=min(stamps, default=None),
        last_price_at=max(stamps, default=None),
        price_sources=sorted(sources),
    )
    if estimate.market_value is None or missing_previous or finite(previous_value) is None or previous_value <= 0:
        return MarkedPortfolio(estimate)
    day_pnl = value - previous_value
    percent = finite(day_pnl / previous_value * 100)
    return MarkedPortfolio(estimate, day_pnl, percent) if percent is not None else MarkedPortfolio(estimate)


def us_positions(owner, snapshot):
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
    return (positions, rows) if rows else None


async def estimate_us_portfolio(owner, snapshot, day, now):
    existing = us_positions(owner, snapshot)
    if existing is None:
        return None
    positions, rows = existing
    try:
        async with redis_client() as cache:
            prices = await read_us_prices(cache, owner, rows, day.isoformat())
    except (RedisError, OSError, RuntimeError):
        log.info("Saved US portfolio prices are unavailable")
        prices = {}
    return value_positions(positions, prices, snapshot.id, snapshot.captured_at, day, now)


async def import_us_prices(owner, snapshot, prices, now):
    existing = us_positions(owner, snapshot)
    if existing is None:
        raise ValidationException("The saved INDmoney snapshot has incomplete holdings or quantities.")
    _, rows = existing
    listings = {row["symbol"]: row["listing"] for row in rows}
    symbols = {price.symbol for price in prices}
    if len(listings) != len(rows) or len(symbols) != len(prices) or not symbols <= listings.keys():
        raise ValidationException("Supply one price per symbol from the selected INDmoney holdings.")

    started = [(day, close) for day, close in session_schedule(now.astimezone(NEW_YORK).date(), 14)
               if session_open("us", day, close) <= now]
    if len(started) < 2:
        raise ValidationException("The latest US trading session is unavailable.")
    day, close = started[-1]
    opening = session_open("us", day, close)
    cutoff = min(now, close)
    marks = {}
    for price in prices:
        if not opening <= price.traded_at <= cutoff:
            raise ValidationException("Use last-trade timestamps from the latest regular US session.")
        listing = listings[price.symbol]
        marks[listing] = {
            "listing": listing,
            "source": "imported",
            "traded_at": price.traded_at.astimezone(UTC).isoformat(),
            "session": day.isoformat(),
            "last_price": price.last_price,
            "previous_session": started[-2][0].isoformat(),
            "previous_close": price.previous_close,
        }

    async with redis_client() as cache:
        await save_us_prices(cache, owner, rows, marks)
    return len(marks)
