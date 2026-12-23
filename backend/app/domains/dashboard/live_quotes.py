"""Source-timestamped regular-session observations for the dashboard."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
import logging
from typing import Literal
from urllib.parse import quote

import httpx
from pydantic import AwareDatetime, BaseModel, Field, FiniteFloat, ValidationError

from app.domains.zerodha.upstox_quote_guard import retry_after_seconds

from .benchmarks import INDEX_ERRORS, Index, observations
from .distribution_prices import VENUES, chart_prices
from .distributions import finite
from .schemas import DashboardLiveIndex, DashboardLiveSource

log = logging.getLogger(__name__)
KITE_INDICES = {"nifty": "NSE:NIFTY 50", "sensex": "BSE:SENSEX"}
PUBLIC_COOLDOWN = "dashboard:public-live:v1:cooldown"
US_LISTING_BY_YAHOO_EXCHANGE = {
    code: venue for venue in ("NASDAQ", "NYSE", "NYSEARCA", "NYSEAMERICAN") for code in VENUES[venue]
}


@dataclass(frozen=True)
class SessionWindow:
    day: date
    previous: date
    opening: datetime
    close: datetime

    def includes(self, stamp: datetime, now: datetime) -> bool:
        return self.opening <= stamp <= min(now, self.close)


class SessionQuote(BaseModel):
    price: FiniteFloat = Field(gt=0)
    previous_close: FiniteFloat | None = Field(default=None, gt=0)
    as_of: AwareDatetime
    source: DashboardLiveSource
    listing_exchange: Literal["NASDAQ", "NYSE", "NYSEARCA", "NYSEAMERICAN"] | None = None

    def benchmark(self):
        change = finite(100 * (self.price / self.previous_close - 1)) if self.previous_close else None
        return DashboardLiveIndex(level=self.price, change_pct=change, as_of=self.as_of, source=self.source)


def positive(value):
    value = finite(value)
    return value if value is not None and value > 0 else None


def source_mark(price, close, stamp, source, window, now):
    price = positive(price)
    if price is None or stamp is None or stamp.tzinfo is None or not window.includes(stamp, now):
        return None
    return SessionQuote(price=price, previous_close=positive(close), as_of=stamp, source=source)


def iso_stamp(raw, zone=None):
    try:
        stamp = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=zone)


def broker_indices(raw, window, now):
    if not isinstance(raw, dict):
        return {}
    result = {}
    for key, instrument in KITE_INDICES.items():
        row = raw.get(instrument)
        if not isinstance(row, dict) or not isinstance(row.get("ohlc"), dict):
            continue
        stamp = iso_stamp(row.get("timestamp"), window.opening.tzinfo)
        mark = source_mark(row.get("last_price"), row["ohlc"].get("close"), stamp, "kite", window, now)
        if mark and mark.previous_close:
            result[key] = mark
    return result


def upstox_indices(rows, window, now):
    result = {}
    for row in rows:
        mark = source_mark(row["price"], None, iso_stamp(row["as_of"]), "upstox", window, now)
        if mark and row["instrument"] in KITE_INDICES:
            result[row["instrument"]] = mark
    return result


def yahoo_listing_symbol(listing: str):
    venue, _, symbol = listing.partition(":")
    suffix = {"NSE": ".NS", "BSE": ".BO"}.get(venue)
    return symbol + suffix if suffix else symbol.replace(".", "-")


FINAL_CLOSE_DELAY = timedelta(minutes=15)


def yahoo_mark(payload, spec: Index | str, window: SessionWindow, now, *, final_close=False):
    meta = payload["meta"]
    listing_exchange = None
    if isinstance(spec, Index):
        prices = {stamp.date().isoformat(): value for stamp, value in observations(payload, spec)}
    else:
        venue = spec.partition(":")[0]
        prices = chart_prices(payload, yahoo_listing_symbol(spec), venue, now, window.day if final_close else window.previous)
        if prices and venue == "US":
            listing_exchange = US_LISTING_BY_YAHOO_EXCHANGE.get(meta.get("exchangeName"))
    if not prices:
        return None
    if final_close:
        if now < window.close + FINAL_CLOSE_DELAY:
            return None
        closing = positive(prices.get(window.day.isoformat()))
        previous = positive(prices.get(window.previous.isoformat()))
        if closing is None or (isinstance(spec, Index) and previous is None):
            return None
        mark = source_mark(closing, previous, window.close, "yahoo_finance", window, now)
    else:
        epoch = meta.get("regularMarketTime")
        stamp = datetime.fromtimestamp(epoch, UTC) if type(epoch) is int else None
        mark = source_mark(meta.get("regularMarketPrice"), prices.get(window.previous.isoformat()),
                           stamp, "yahoo_finance", window, now)
    if mark and listing_exchange:
        mark.listing_exchange = listing_exchange
    return mark


def public_quote_key(identity, day, final_close):
    return f"dashboard:public-live:v2:{identity}:{day}:{'close' if final_close else 'live'}"


async def add_cached_equity_closes(cache, marks, previous_day):
    # A cached final bar is tied to the exact exchange, ticker and session.
    keys = [key for key, mark in marks.items() if mark.previous_close is None]
    if not keys:
        return
    cached = await cache.mget(*(public_quote_key(key, previous_day, True) for key in keys))
    for key, raw in zip(keys, cached, strict=True):
        if raw:
            try:
                marks[key].previous_close = SessionQuote.model_validate_json(raw).price
            except ValidationError:
                log.warning("Invalid cached dashboard equity close for %s", key)


async def public_quote(cache, client, spec: Index | str, window: SessionWindow, *, close_only=False, final_close=False):
    is_index = isinstance(spec, Index)
    symbol = spec.symbol if is_index else yahoo_listing_symbol(spec)
    identity = symbol if is_index else spec
    key = public_quote_key(identity, window.day, final_close)
    # Refresh bare US quotes once under the listing-aware lease, retaining the previous price as a fallback.
    checked_key = key + (":listing-checked" if identity.startswith("US:") else ":checked")
    raw, cooldown = await cache.mget(key, PUBLIC_COOLDOWN)
    try:
        previous = SessionQuote.model_validate_json(raw) if raw else None
    except ValidationError:
        previous = None
    if close_only and previous and previous.previous_close is not None:
        return previous
    if cooldown or not await cache.set(checked_key, "1", nx=True, ex=900 if final_close else 30 if is_index else 60):
        return previous
    for host in ("query1", "query2"):
        url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{quote(symbol, safe='')}"
        try:
            response = await client.get(url, params={"range": "5d", "interval": "1d", "includePrePost": "false"})
            if response.status_code == 429:
                delay = retry_after_seconds(response.headers.get("Retry-After"))
                await cache.set(PUBLIC_COOLDOWN, "1", ex=delay)
                log.warning("Dashboard Yahoo Finance rate limited; honoring %ss shared cooldown", delay)
                break
            response.raise_for_status()
            payload = response.json()["chart"]["result"][0]
            mark = yahoo_mark(payload, spec, window, datetime.now(UTC), final_close=final_close)
            if mark and (previous is None or mark.as_of >= previous.as_of):
                if mark.previous_close is None and previous:
                    mark.previous_close = previous.previous_close
                await cache.set(key, mark.model_dump_json(), ex=7 * 86400)
                return mark
        except INDEX_ERRORS + (AttributeError,):
            continue
    log.debug("Dashboard public live quote unavailable")
    return previous
