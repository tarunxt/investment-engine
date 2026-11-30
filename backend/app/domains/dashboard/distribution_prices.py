"""Daily closing-price history for the public, exchange-qualified listing."""
from datetime import datetime, time, timedelta
from statistics import mean
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

from .distribution_reference import number

VENUES = {
    "NSE": {"NSI"}, "BSE": {"BSE"},
    "NASDAQ": {"NMS", "NGM", "NCM"}, "NYSE": {"NYQ"},
    "AMEX": {"ASE"}, "NYSEAMERICAN": {"ASE"}, "NYSEARCA": {"PCX"}, "ARCA": {"PCX"},
}


def setup(prices, source):
    dates = sorted(prices)[-200:]
    if len(dates) < 200 or any(number(prices[d]) is None for d in dates):
        return {}
    closes = [number(prices[d]) for d in dates]
    close, fast, slow = closes[-1], mean(closes[-50:]), mean(closes)
    if close >= fast:
        category = "Above both" if close >= slow else "Recovery"
    else:
        category = "Pullback" if close >= slow else "Below both"
    return dict(
        technical=category,
        close=close,
        sma50=fast,
        sma200=slow,
        technical_asof=dates[-1],
        technical_source=source,
    )


def chart_timezone(result, ticker, venue):
    meta = result["meta"]
    india = venue in {"NSE", "BSE"}
    if (meta.get("symbol", "").upper() == ticker and meta.get("currency") == ("INR" if india else "USD")
            and meta.get("exchangeName") in VENUES.get(venue, set())
            and meta.get("instrumentType") in {"EQUITY", "ETF"}):
        return ZoneInfo("Asia/Kolkata" if india else "America/New_York")
    return None


def chart_prices(result, ticker, venue, now, completed_day=None):
    zone = chart_timezone(result, ticker, venue)
    if zone is None:
        return {}
    india = venue in {"NSE", "BSE"}
    current = now.astimezone(zone)
    end = completed_day or current.date()
    if completed_day is None and current.time() < (time(15, 30) if india else time(16)):
        end -= timedelta(days=1)
    times = result["timestamp"]
    values = result["indicators"]["quote"][0]["close"]
    if len(times) != len(values):
        return {}
    dates = {datetime.fromtimestamp(t, zone).date(): v for t, v in zip(times, values)
             if datetime.fromtimestamp(t, zone).date() <= end}
    # Reject stale series. Preserve missing observations so a null close among
    # the final 200 sessions cannot silently become a longer lookback.
    if not dates or (end - max(dates)).days > 7:
        return {}
    return {day.isoformat(): v for day, v in dates.items()}


async def public_prices(client, listing, now, completed_day=None):
    venue, _, symbol = listing.partition(":")
    if venue not in VENUES or not symbol:
        return {}
    suffix = {"NSE": ".NS", "BSE": ".BO"}.get(venue)
    ticker = symbol + suffix if suffix else symbol.replace(".", "-")
    best = {}
    for host in ("query1", "query2"):
        try:
            reply = await client.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{quote(ticker, safe='')}",
                                     params={"range": "2y", "interval": "1d"}, timeout=5)
            reply.raise_for_status()
            prices = chart_prices(reply.json()["chart"]["result"][0], ticker, venue, now, completed_day)
            recent = sorted(prices)[-200:]
            if len(recent) == 200 and all(number(prices[d]) is not None for d in recent):
                return prices
            if len(prices) > len(best):
                best = prices
        except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError, OSError, OverflowError):
            continue
    return best
