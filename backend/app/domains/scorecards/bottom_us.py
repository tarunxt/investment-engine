"""US listing reversals based on completed daily market data."""
import asyncio
from datetime import datetime, time, timedelta
from urllib.parse import quote

import httpx

from app.domains.bottom_fishing.discovery import DEFAULTS, Discovery, at_close, daily_pattern
from app.domains.bottom_fishing.strategy import WEIGHTS as SHARED_WEIGHTS, clamp, evaluate as score_setup
from app.domains.dashboard.distribution_prices import chart_timezone
from .research import NEW_YORK, bar

BENCHMARK = "NYSEARCA:SPY"
SOURCE = "Yahoo Finance daily OHLCV"
LOOKBACK = 20
RULES = Discovery(lookback=LOOKBACK, formulas={**DEFAULTS, "liquidity": "Median turnover >= 1000000"})
WEIGHTS = {"Support bounce": 20, "Floor proximity": 15, "Relative strength": 15, "Recovery": 10}
COLUMNS = ["Listing", "Score /100", "Coverage", "Reason", *WEIGHTS, "Session", "Source"]
METHODOLOGY = (
    "Use the 20 completed sessions before the scoring session. Median daily dollar turnover must reach $1 million. "
    "Require two touches within 10% of the range floor at least five sessions apart, a rebound spanning at least "
    "40% of the range between touches, and a discovery close within 15% of the floor. "
    "The scoring session must close at or above support. Scale the capped support bounce (20), floor proximity (15), "
    "SPY-relative one-session return (15), and recovery from the discovery close (10) to 100. "
    "Incomplete or stale evidence is unassessed."
)


def chart_bars(result, ticker, venue, cutoff, url, *, closes=None):
    if chart_timezone(result, ticker, venue) != NEW_YORK:
        return {}
    times = result["timestamp"]
    columns = result["indicators"]["quote"][0]
    values = [columns[key] for key in ("open", "high", "low", "close", "volume")]
    if any(len(items) != len(times) for items in values):
        return {}
    bars, seen = {}, set()
    for timestamp, *fields in zip(times, *values):
        session = datetime.fromtimestamp(timestamp, NEW_YORK).date()
        close = closes.get(session) if closes is not None else datetime.combine(session, time(16), NEW_YORK)
        if session.weekday() >= 5 or close is None or close > cutoff:
            continue
        if session in seen:
            return {}
        seen.add(session)
        bars[session] = bar(session, NEW_YORK, fields, url, cutoff, close_at=close.isoformat())
    return bars


async def history(client, listing, cutoff, sessions=None, *, window_size=LOOKBACK + 1, closes=None):
    venue, _, symbol = listing.partition(":")
    ticker = symbol.replace(".", "-")
    best = {}
    for host in ("query2", "query1"):
        url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{quote(ticker, safe='')}"
        try:
            end = cutoff.astimezone(NEW_YORK)
            start = datetime.combine(min(closes), time(), NEW_YORK) if closes else end - timedelta(days=60)
            response = await client.get(url, params={
                "period1": int(start.timestamp()),
                "period2": int(end.timestamp()), "interval": "1d",
            })
            response.raise_for_status()
            rows = chart_bars(response.json()["chart"]["result"][0], ticker, venue, cutoff, str(response.request.url), closes=closes)
        except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError, OSError, OverflowError):
            continue
        window = sessions if sessions is not None else sorted(rows)[-window_size:]
        if len(window) == window_size and all(rows.get(day) for day in window) and (closes is not None or recent(window[-1], cutoff)):
            return rows
        if sum(bool(bar) for bar in rows.values()) > sum(bool(bar) for bar in best.values()):
            best = rows
    return best


def recent(session, cutoff):
    # Allow the latest weekday to have been a market holiday. SPY supplies the
    # actual session dates and each stock must match its full lookback.
    local = cutoff.astimezone(NEW_YORK)
    end = local.date() if local.time() >= time(16) else local.date() - timedelta(days=1)
    weekdays = 0
    for days_ago in range(5):
        day = end - timedelta(days=days_ago)
        if day == session:
            return True
        if day.weekday() < 5:
            weekdays += 1
            if weekdays > 1:
                return False
    return False


def row(listing, state, reason, score=None, points=None, evidence=None):
    coverage = "Unassessed" if state == "missing" else "Complete"
    output = {"Listing": listing, "Score /100": score, "Coverage": coverage, "Reason": reason, **(points or {})}
    if evidence:
        output.update(Session=evidence["session"], Source=SOURCE)
    return {"listing": listing, "score": score, "coverage": coverage, "setup_state": state,
            "output": output, "points": points or {}, **({"evidence": evidence} if evidence else {})}


def score_listing(listing, sessions, candles, benchmark):
    if not all(candles.get(day) for day in sessions):
        return row(listing, "missing", "Missing verified US daily candles in the SPY-aligned window")
    prior, latest = sessions[-2:]
    lookback = [candles[day] for day in sessions[:-1]]
    previous, close = candles[prior]["close"], candles[latest]["close"]
    evidence = {
        "session": latest.isoformat(), "lookback_start": sessions[0].isoformat(),
        "listing_source": candles[latest]["url"], "benchmark_source": benchmark[latest]["url"],
        "previous_close": previous, "score_close": close,
    }
    _, pattern = daily_pattern(lookback, .01, None, True, RULES)
    if not pattern or not at_close(pattern, previous):
        return row(listing, "no_setup", "No qualifying US support setup", evidence=evidence)
    if close < pattern["low"]:
        return row(listing, "no_setup", "Closed below support", evidence=evidence)
    width, low = pattern["width"], pattern["low"]
    relative = close / previous - benchmark[latest]["close"] / benchmark[prior]["close"]
    factors = {
        "Support bounce": pattern["bounce"], "Floor proximity": 1 - (previous - low) / (.15 * width),
        "Relative strength": .5 + relative / .04, "Recovery": (close - previous) / (.25 * width),
    }
    points = {name: round(100 * weight * clamp(factors[name]) / sum(WEIGHTS.values()), 4)
              for name, weight in WEIGHTS.items()}
    score = round(sum(points.values()), 2)
    fresh_breakout = previous < pattern["breakout"] <= close
    reason = ("Score below 70" if score < 70 else "Waiting for fresh breakout" if not fresh_breakout
              else "Confirmed breakout")
    evidence.update(support=low, range_high=pattern["high"], touches=pattern["touches"],
                    bounce=pattern["bounce"], relative_return=relative, breakout=pattern["breakout"])
    return row(listing, "scored", reason, score, points, evidence)


async def evaluate(stocks, cutoff):
    listings = [stock["listing"] for stock in stocks]
    if not listings:
        return [], None
    async with httpx.AsyncClient(timeout=5, follow_redirects=False, headers={"User-Agent": "Mozilla/5.0"}) as client:
        benchmark = await history(client, BENCHMARK, cutoff)
        sessions = sorted(benchmark)[-(LOOKBACK + 1):]
        if len(sessions) != LOOKBACK + 1 or not all(benchmark[day] for day in sessions) or not recent(sessions[-1], cutoff):
            return [row(key, "missing", "Missing recent verified SPY daily candles") for key in listings], None

        gate = asyncio.Semaphore(6)

        async def score(key):
            async with gate:
                candles = benchmark if key == BENCHMARK else await history(client, key, cutoff, sessions)
                return score_listing(key, sessions, candles, benchmark)

        jobs = {key: asyncio.create_task(score(key)) for key in listings}
        try:
            await asyncio.wait(jobs.values(), timeout=140)
            rows = [job.result() if job.done() else row(key, "missing", "US daily candle fetch timed out")
                    for key, job in jobs.items()]
        finally:
            for job in jobs.values():
                if not job.done():
                    job.cancel()
            await asyncio.gather(*jobs.values(), return_exceptions=True)
    return rows, benchmark[sessions[-1]]["as_of"]


SHARED_METHODOLOGY = (
    "Scores two support touches, proximity, SPY relative strength and recovery, plus ROCE, quarterly "
    "sales and profit growth, and debt/equity. Uses published SEC financials and completed US "
    "sessions. A stock without comparable required inputs remains unassessed."
)


def shared_score(listing, schedule, candles, benchmark, facts=None, *, weights=None):
    days = list(schedule)
    if len(days) != LOOKBACK + 1 or not all(candles.get(day) for day in days):
        return row(listing, "missing", "Missing verified US daily candles in the SPY-aligned window")
    prior, latest = days[-2:]
    lookback = [candles[day] for day in days[:-1]]
    previous, close = candles[prior]["close"], candles[latest]["close"]
    evidence = {"session": latest, "listing_source": candles[latest]["url"], "score_close": close,
                "previous_close": previous, "financials": facts or {}}
    tick = .0001 if previous < 1 else .01
    _, pattern = daily_pattern(lookback, tick, None, True, RULES)
    if not pattern or not at_close(pattern, previous):
        return row(listing, "no_setup", "No qualifying US support setup", evidence=evidence)
    if close < pattern["low"]:
        return row(listing, "no_setup", "Closed below support", evidence=evidence)
    width = pattern["width"]
    setup = {**pattern, "tick": tick, "discovery": previous, "previous": previous,
             "stop": pattern["low"]-.1*width, "target": pattern["high"]-.1*width}
    relative = benchmark[latest]["close"] / benchmark[prior]["close"] - 1 if all(d in benchmark for d in days[-2:]) else None
    scored = score_setup(setup, close, previous, relative, facts, weights or SHARED_WEIGHTS, benchmark_name="SPY")
    return row(listing, "scored" if "score" in scored else "missing", scored["reason"],
               scored.get("score"), scored.get("points"), {**evidence, "support": pattern["low"],
               "breakout": pattern["breakout"], "benchmark_source": (benchmark.get(latest) or {}).get("url")})


async def evaluate_shared(stocks, cutoff, *, owner=None):
    from . import us_market
    from .financials_us import bottom_facts

    keys = [stock["listing"] for stock in stocks]
    schedule, history = await us_market.histories([*keys, BENCHMARK], cutoff, LOOKBACK + 1, owner=owner)
    benchmark = history[BENCHMARK]
    initial = [shared_score(key, schedule, history[key], benchmark) for key in keys]
    eligible = [r["listing"] for r in initial if r["setup_state"] == "missing" and r.get("points")]
    sources = await us_market.issuer_packets(eligible, cutoff, facts=True) if eligible else {}
    rows = [shared_score(key, schedule, history[key], benchmark, bottom_facts(sources.get(key, {}), cutoff))
            if key in sources else before for key, before in zip(keys, initial)]
    return rows, next(reversed(schedule.values()), None)
