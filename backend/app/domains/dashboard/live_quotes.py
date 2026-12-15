"""Source-timestamped regular-session observations for the dashboard."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
import logging
from urllib.parse import quote

import httpx
from pydantic import AwareDatetime, BaseModel, Field, FiniteFloat, ValidationError

from app.domains.zerodha.upstox_quote_guard import retry_after_seconds

from .benchmarks import INDEX_ERRORS, Index, observations
from .distribution_prices import chart_prices
from .distributions import finite
from .schemas import DashboardLiveIndex, DashboardLiveSource

log = logging.getLogger(__name__)
KITE_INDICES = {"nifty": "NSE:NIFTY 50", "sensex": "BSE:SENSEX"}
PUBLIC_COOLDOWN = "dashboard:public-live:v1:cooldown"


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


def yahoo_mark(payload, spec: Index | str, window: SessionWindow, now):
    meta = payload["meta"]
    if isinstance(spec, Index):
        prices = {stamp.date().isoformat(): value for stamp, value in observations(payload, spec)}
    else:
        venue, _, symbol = spec.partition(":")
        prices = chart_prices(payload, yahoo_listing_symbol(spec), venue, now, window.previous)
    if not prices:
        return None
    epoch = meta.get("regularMarketTime")
    stamp = datetime.fromtimestamp(epoch, UTC) if type(epoch) is int else None
    return source_mark(
        meta.get("regularMarketPrice"), prices.get(window.previous.isoformat()),
        stamp, "yahoo_finance", window, now,
    )


async def public_quote(cache, client, spec: Index | str, window: SessionWindow, *, close_only=False):
    is_index = isinstance(spec, Index)
    symbol = spec.symbol if is_index else yahoo_listing_symbol(spec)
    identity = symbol if is_index else spec
    key = f"dashboard:public-live:v1:{identity}:{window.day}"
    raw, cooldown = await cache.mget(key, PUBLIC_COOLDOWN)
    try:
        previous = SessionQuote.model_validate_json(raw) if raw else None
    except ValidationError:
        previous = None
    if close_only and previous and previous.previous_close is not None:
        return previous
    if cooldown or not await cache.set(key + ":checked", "1", nx=True, ex=30 if is_index else 60):
        return previous
    for host in ("query1", "query2"):
        url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{quote(symbol, safe='')}"
        try:
            response = await client.get(url, params={"range": "5d", "interval": "1d", "includePrePost": "false"})
            if response.status_code == 429:
                await cache.set(PUBLIC_COOLDOWN, "1", ex=retry_after_seconds(response.headers.get("Retry-After")))
                break
            response.raise_for_status()
            payload = response.json()["chart"]["result"][0]
            mark = yahoo_mark(payload, spec, window, datetime.now(UTC))
            if mark and (previous is None or mark.as_of >= previous.as_of):
                if mark.previous_close is None and previous:
                    mark.previous_close = previous.previous_close
                await cache.set(key, mark.model_dump_json(), ex=7 * 86400)
                return mark
        except INDEX_ERRORS + (AttributeError,):
            continue
    log.debug("Dashboard public live quote unavailable")
    return previous
