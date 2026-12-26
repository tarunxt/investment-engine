"""Freeze exact-listing decision-session prices for OG sizing, archive only.

No provider fetch, no cross-venue alias, no CSV/model price, no late vintage.
This is a close-price receipt, not a relaxation of the 60/127-session chart gates.
"""
import asyncio
import logging

from sqlalchemy.exc import SQLAlchemyError

from . import market_archive, rebalance_sizing
from .og_advice_sources import manifest_identity

log = logging.getLogger(__name__)


def receipt(stock, market, session, bar, cutoff):
    currency = rebalance_sizing.MARKETS[market][0]
    identity = manifest_identity(stock, market)
    if (not isinstance(bar, dict) or bar.get("kind") != "daily_bar"
            or not rebalance_sizing.decimal(bar.get("volume"))):
        return None
    if not market_archive.identity_matches(market, stock["listing"], identity):
        return None
    if market == "india" and bar.get("isin") != identity:
        return None
    if market == "us" and (bar.get("listing") != stock["listing"] or bar.get("security_identity") != identity):
        return None
    # The actual stored receipt time, NOT the original exchange publication
    # timestamp, protects against corrections first received after the cutoff.
    candidate = {
        "kind": "verified-close", "market": market, "listing": stock["listing"],
        "currency": currency, "instrument_id": identity, "session": session,
        "source_url": bar.get("url"), "adjustment_basis": bar.get("basis"),
        "price": bar.get("close"), "as_of": bar.get("as_of"),
        "observed_at": bar.get("received_at"), "vintage": "point_in_time",
    }
    price, _ = rebalance_sizing.verified_price(
        stock, {"price_evidence": candidate}, {}, market, currency, cutoff,
    )
    return candidate if price else None


async def freeze_prices(db, manifest):
    """Read at most one completed session per venue within a bounded DB window."""
    market = manifest["market"]
    stocks = [{key: value for key, value in stock.items() if key != "og_sizing_price"}
              for stock in manifest["stocks"]]
    cutoff = market_archive.timestamp(manifest.get("as_of"))
    if market not in rebalance_sizing.MARKETS or not cutoff:
        return stocks
    if market == "us" and manifest.get("holdings_reconciliation") == "valuation_only_partial":
        return stocks
    try:
        async with db.begin_nested():
            async with asyncio.timeout(5):
                if market == "india":
                    from .technical_sources import read_verified_calendar_events, session_calendar

                    events = await read_verified_calendar_events(
                        cutoff, db=db, known_at=cutoff, sessions=1, future_days=0, use_cache=False,
                    )
                    schedules = {venue: session_calendar(cutoff, venue, events, sessions=1)
                                 for venue in ("NSE", "BSE")}
                else:
                    from .us_market import sessions

                    schedule = sessions(cutoff, 1)
                    # A run with a pinned Stage 2 session may not borrow a newer close.
                    pinned = market_archive.timestamp(manifest.get("us_rule_market_as_of"))
                    if pinned and schedule and market_archive.timestamp(next(iter(schedule.values()))) != pinned:
                        return stocks
                    schedules = {venue: schedule for venue in
                                 {stock["listing"].partition(":")[0] for stock in stocks}}
                for venue, schedule in schedules.items():
                    if not schedule:
                        continue
                    session = next(reversed(schedule))
                    exact = {stock["listing"]: manifest_identity(stock, market) for stock in stocks
                             if stock["listing"].startswith(venue + ":")
                             and market_archive.identity_matches(market, stock["listing"], manifest_identity(stock, market))}
                    if not exact:
                        continue
                    archive = await market_archive.read_bars(db, market, exact, schedule, cutoff)
                    for stock in stocks:
                        if stock["listing"] not in exact:
                            continue
                        bar = archive.get(stock["listing"], {}).get(session)
                        price = receipt(stock, market, session, bar, cutoff)
                        if price:
                            stock["og_sizing_price"] = price
    except (SQLAlchemyError, TimeoutError, OSError, ValueError, TypeError, KeyError):
        log.warning("OG sizing price archive unavailable for workflow %s", manifest.get("sequence"), exc_info=True)
        # Do not retain a partially read batch after a failed transaction.
        return [{key: value for key, value in stock.items() if key != "og_sizing_price"} for stock in stocks]
    return stocks
