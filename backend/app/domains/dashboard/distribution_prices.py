"""Saved closes and regular-session trade prices for exchange-qualified listings."""
from datetime import UTC, datetime, time, timedelta
from statistics import mean
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

from app.domains.scorecards.us_market_sessions import session_schedule

from .distribution_reference import number
from .market_sessions import NEW_YORK, session_open

VENUES = {
    "NSE": {"NSI"}, "BSE": {"BSE"},
    "NASDAQ": {"NMS", "NGM", "NCM"}, "NYSE": {"NYQ"},
    "AMEX": {"ASE"}, "NYSEAMERICAN": {"ASE"}, "NYSEARCA": {"PCX"}, "ARCA": {"PCX"},
}
US_QUOTE_VENUES = set().union(*(codes for venue, codes in VENUES.items() if venue not in {"NSE", "BSE"}))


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
    venue_codes = US_QUOTE_VENUES if venue == "US" else VENUES.get(venue, set())
    if (meta.get("symbol", "").upper() == ticker and meta.get("currency") == ("INR" if india else "USD")
            and meta.get("exchangeName") in venue_codes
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


def us_price_observation(result, listing, ticker, venue, prices, now):
    if venue in {"NSE", "BSE"} or chart_timezone(result, ticker, venue) is None:
        return None
    meta = result["meta"]
    last_price = number(meta.get("regularMarketPrice"))
    stamp = meta.get("regularMarketTime")
    if last_price is None or type(stamp) is not int:
        return None
    try:
        traded_at = datetime.fromtimestamp(stamp, UTC)
    except (ValueError, OSError, OverflowError):
        return None
    day = traded_at.astimezone(NEW_YORK).date()
    sessions = session_schedule(day, 14)
    if len(sessions) < 2 or sessions[-1][0] != day:
        return None
    close = sessions[-1][1]
    if not session_open("us", day, close) <= traded_at <= min(now, close):
        return None
    previous = sessions[-2][0].isoformat()
    return {
        "listing": listing,
        "traded_at": traded_at.isoformat(),
        "session": day.isoformat(),
        "last_price": last_price,
        "previous_session": previous,
        "previous_close": number(prices.get(previous)),
    }


async def public_chart(client, listing, now, completed_day=None, *, include_us_price=False, closing_history=None):
    venue, _, symbol = listing.partition(":")
    if (venue not in VENUES and venue != "US") or not symbol:
        return {}, None
    suffix = {"NSE": ".NS", "BSE": ".BO"}.get(venue)
    ticker = symbol + suffix if suffix else symbol.replace(".", "-")
    best = {}
    best_split = None
    latest = None
    for host in ("query1", "query2"):
        try:
            params = {"range": "2y", "interval": "1d"}
            if closing_history is not None:
                params["events"] = "splits"
            reply = await client.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{quote(ticker, safe='')}",
                                     params=params, timeout=5)
            reply.raise_for_status()
            result = reply.json()["chart"]["result"][0]
            prices = chart_prices(result, ticker, venue, now, completed_day)
            if include_us_price:
                mark = us_price_observation(result, listing, ticker, venue, prices, datetime.now(UTC))
                if mark and (latest is None or mark["traded_at"] >= latest["traded_at"]):
                    latest = mark
            split = None
            if closing_history is not None and prices:
                zone = chart_timezone(result, ticker, venue)
                split = max((datetime.fromtimestamp(entry["date"], zone).date()
                             for entry in result.get("events", {}).get("splits", {}).values()), default=None)
            recent = sorted(prices)[-200:]
            if len(recent) == 200 and all(number(prices[d]) is not None for d in recent):
                if closing_history is not None:
                    closing_history.append((prices, split))
                return prices, latest
            if len(prices) > len(best):
                best, best_split = prices, split
        except (httpx.HTTPError, AttributeError, KeyError, TypeError, ValueError, IndexError, OSError, OverflowError):
            continue
    if closing_history is not None and best:
        closing_history.append((best, best_split))
    return best, latest


async def public_prices(client, listing, now, completed_day=None):
    prices, _ = await public_chart(client, listing, now, completed_day)
    return prices
