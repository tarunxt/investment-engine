"""Daily closing-price history for the public, exchange-qualified listing."""
from datetime import datetime, time, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

VENUES = {
    "NSE": {"NSI"}, "BSE": {"BSE"},
    "NASDAQ": {"NMS", "NGM", "NCM"}, "NYSE": {"NYQ"},
    "AMEX": {"ASE"}, "NYSEAMERICAN": {"ASE"}, "NYSEARCA": {"PCX"}, "ARCA": {"PCX"},
}


def chart_prices(result, ticker, venue, now):
    meta = result["meta"]
    india = venue in {"NSE", "BSE"}
    zone = ZoneInfo("Asia/Kolkata" if india else "America/New_York")
    current = now.astimezone(zone)
    end = current.date()
    if current.time() < (time(15, 30) if india else time(16)):
        end -= timedelta(days=1)
    if (meta.get("symbol", "").upper() != ticker or meta.get("currency") != ("INR" if india else "USD")
            or meta.get("exchangeName") not in VENUES.get(venue, set())
            or meta.get("instrumentType") not in {"EQUITY", "ETF"}):
        return {}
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


async def public_prices(client, listing, now):
    venue, _, symbol = listing.partition(":")
    if venue not in VENUES or not symbol:
        return {}
    ticker = symbol.replace(".", "-") + {"NSE": ".NS", "BSE": ".BO"}.get(venue, "")
    for host in ("query1", "query2"):
        try:
            reply = await client.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{quote(ticker, safe='')}",
                                     params={"range": "2y", "interval": "1d"}, timeout=5)
            reply.raise_for_status()
            return chart_prices(reply.json()["chart"]["result"][0], ticker, venue, now)
        except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError, OSError, OverflowError):
            continue
    return {}
