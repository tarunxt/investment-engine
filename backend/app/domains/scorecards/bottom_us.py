"""US listing reversals based on completed daily market data."""
import asyncio
from datetime import datetime, time, timedelta
import json
import logging
from math import isfinite
import re
from urllib.parse import quote

import httpx

from app.domains.bottom_fishing.discovery import DEFAULTS, Discovery, at_close, daily_pattern
from app.domains.bottom_fishing.strategy import WEIGHTS as SHARED_WEIGHTS, clamp, evaluate as score_setup
from app.domains.dashboard.distribution_prices import chart_timezone
from . import bottom_metrics
from .research import NEW_YORK, bar

BENCHMARK = "NYSEARCA:SPY"
SOURCE = "Yahoo Finance daily OHLCV"
LOOKBACK = 20
RULES = Discovery(lookback=LOOKBACK, formulas={**DEFAULTS, "liquidity": "Median turnover >= 1000000"})
WEIGHTS = {"Support bounce": 20, "Floor proximity": 15, "Relative strength": 15, "Recovery": 10}
COLUMNS = ["Listing", "Score /100", "Coverage", "Reason", *WEIGHTS, "Session", "Source"]
log = logging.getLogger(__name__)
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


def row(listing, state, reason, score=None, points=None, evidence=None, *, reason_code=None, shared=False):
    coverage = "Unassessed" if state == "missing" else "Complete"
    factors = {key: (points or {}).get(key) for key in (SHARED_WEIGHTS if shared else WEIGHTS)}
    output = {"Listing": listing, "Score /100": score, "Coverage": coverage, "Reason": reason, **factors,
              "Session": (evidence or {}).get("session"),
              "Source": (evidence or {}).get("listing_source") or (SOURCE if evidence and not shared else None)}
    return {"listing": listing, "score": score, "coverage": coverage, "setup_state": state,
            "reason_code": reason_code or state, "output": output, "points": points or {},
            **({"evidence": evidence} if evidence else {})}


def score_listing(listing, sessions, candles, benchmark):
    if not all(candles.get(day) for day in sessions):
        return row(listing, "missing", "Missing verified US daily candles in the SPY-aligned window")
    prior, latest = sessions[-2:]
    lookback = [candles[day] for day in sessions[:-1]]
    previous, close = candles[prior]["close"], candles[latest]["close"]
    evidence = {
        "session": latest.isoformat(), "lookback_start": sessions[0].isoformat(),
        "as_of": candles[latest]["as_of"],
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
                    bounce=pattern["bounce"], bounce_trace=pattern.get("bounce_trace"),
                    relative_return=relative, breakout=pattern["breakout"])
    return row(listing, "scored", reason, score, points, evidence)


async def evaluate(stocks, cutoff):
    from .us_market import sessions as session_window

    listings = [stock["listing"] for stock in stocks]
    if not listings:
        return [], None
    schedule = session_window(cutoff, LOOKBACK + 1)
    closes = {datetime.fromisoformat(at).date(): datetime.fromisoformat(at) for at in schedule.values()}
    sessions = list(closes)
    async with httpx.AsyncClient(timeout=5, follow_redirects=False, headers={"User-Agent": "Mozilla/5.0"},
                                 event_hooks=bottom_metrics.http_hooks()) as client:
        benchmark = await history(client, BENCHMARK, cutoff, sessions, closes=closes)
        if len(sessions) != LOOKBACK + 1 or not all(benchmark.get(day) for day in sessions):
            return [row(key, "missing", "Missing recent verified SPY daily candles",
                        reason_code="benchmark_unavailable") for key in listings], None

        gate = asyncio.Semaphore(6)

        async def score(key):
            try:
                async with gate:
                    candles = benchmark if key == BENCHMARK else await history(client, key, cutoff, sessions, closes=closes)
                    return score_listing(key, sessions, candles, benchmark)
            except Exception:
                log.exception("US legacy Bottom Fishing evidence failed for listing %s", key)
                return row(key, "missing", "US daily evidence could not be evaluated", reason_code="market_evidence_error")

        jobs = {key: asyncio.create_task(score(key)) for key in listings}
        try:
            await asyncio.wait(jobs.values(), timeout=140)
            rows = [jobs[key].result() if jobs[key].done() and not jobs[key].cancelled()
                    else row(key, "missing", "US daily candle fetch timed out", reason_code="market_evidence_timeout")
                    for key in listings]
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
    weights = SHARED_WEIGHTS if weights is None else weights
    if len(days) != LOOKBACK + 1 or not all(candles.get(day) for day in days):
        return row(listing, "missing", "Missing verified US daily candles in the SPY-aligned window",
                   evidence={"session": days[-1] if days else None,
                             "missing_sessions": [day for day in days if not candles.get(day)]},
                   reason_code="market_history_unavailable", shared=True)
    prior, latest = days[-2:]
    lookback = [candles[day] for day in days[:-1]]
    previous, close = candles[prior]["close"], candles[latest]["close"]
    evidence = {"session": latest, "listing_source": candles[latest]["url"], "score_close": close,
                "as_of": candles[latest].get("as_of") or latest,
                "listing_feed": candles[latest].get("feed"), "listing_basis": candles[latest].get("basis"),
                "previous_close": previous, "financials": facts or {}}
    tick = .0001 if previous < 1 else .01
    _, pattern = daily_pattern(lookback, tick, None, True, RULES)
    if not pattern or not at_close(pattern, previous):
        return row(listing, "no_setup", "No qualifying US support setup", evidence=evidence,
                   reason_code="no_qualifying_setup", shared=True)
    if close < pattern["low"]:
        return row(listing, "no_setup", "Closed below support", evidence=evidence,
                   reason_code="support_broken", shared=True)
    width = pattern["width"]
    setup = {**pattern, "tick": tick, "discovery": previous, "previous": previous,
             "stop": pattern["low"]-.1*width, "target": pattern["high"]-.1*width}
    missing_benchmark, relative = [], None
    if weights["strength"]:
        closes = {day: (benchmark.get(day) or {}).get("close") for day in (prior, latest)}
        missing_benchmark = [day for day, value in closes.items()
                             if type(value) not in (int, float) or not isfinite(value) or value <= 0]
        if not missing_benchmark:
            relative = closes[latest] / closes[prior] - 1
    scored = score_setup(setup, close, previous, relative, facts, weights, benchmark_name="SPY")
    evidence.update({key: scored[key] for key in ("risk", "rr", "max_buy", "stop", "target") if key in scored})
    return row(listing, "scored" if "score" in scored else "missing", scored["reason"],
               scored.get("score"), scored.get("points"), {**evidence, "support": pattern["low"],
               "range_high": pattern["high"], "touches": pattern["touches"],
               "bounce_trace": pattern.get("bounce_trace"),
               "breakout": pattern["breakout"], "benchmark_source": (benchmark.get(latest) or {}).get("url"),
               "benchmark_missing_sessions": missing_benchmark},
               reason_code="benchmark_unavailable" if missing_benchmark else scored.get("reason_code"), shared=True)


def expected_issuer_ids(stocks):
    result = {}
    for stock in stocks:
        identity = stock.get("identity")
        if not isinstance(identity, str) or not identity.startswith("us:"):
            continue
        try:
            security_id, _, _ = json.loads(identity[3:])
        except (ValueError, TypeError):
            continue
        match = re.fullmatch(r"SEC:(\d{1,10}):.+", security_id) if isinstance(security_id, str) else None
        if match:
            result[stock["listing"]] = int(match[1])
    return result


async def evaluate_shared(stocks, cutoff, *, owner=None, weights=None, financial_evidence_version=1,
                          financial_shadow=False, previous=None, csv_refs=None):
    from . import market_archive, us_market
    from .bottom_work import publish_progress
    from .financials_us import BOTTOM_FINANCIAL_EVIDENCE_VERSION, bottom_facts
    from .csv_evidence import bottom_facts as imported_bottom, merge_bottom_facts
    from app.domains.bottom_fishing.strategy import FINANCIAL_FACTORS

    keys = [stock["listing"] for stock in stocks]
    if not keys:
        return [], None
    weights = SHARED_WEIGHTS if weights is None else weights
    history_options = {"previous": previous} if previous is not None else {}
    identities = {stock["listing"]: stock["identity"] for stock in stocks if stock.get("identity")}
    if identities:
        history_options["bottom_identities"] = identities
        if any(market_archive.identity_matches("us", listing, identity) for listing, identity in identities.items()):
            history_options["archive_stats"] = {}
    history_keys = [*keys, BENCHMARK] if weights["strength"] and BENCHMARK not in keys else keys
    schedule, history = await us_market.histories(history_keys, cutoff, LOOKBACK + 1, owner=owner, **history_options)
    benchmark = history.get(BENCHMARK, {})
    imported = {stock["listing"]: values for stock in stocks if csv_refs and stock.get("csv_inputs")
                and (values := imported_bottom(stock, csv_refs, cutoff, "us", weights))}

    def score(key, issuer=None, *, evidence_version=financial_evidence_version, comparability_trial=False):
        facts = None
        if issuer is not None:
            facts = bottom_facts(issuer, cutoff, evidence_version=evidence_version,
                                 **({"comparability_trial": True} if comparability_trial else {}))
            if issuer.get("issue"):
                facts["error"] = issuer["issue"]
        if key in imported:
            facts = merge_bottom_facts(imported[key], facts or {}, weights)
        return shared_score(key, schedule, history.get(key, {}), benchmark, facts, weights=weights)

    initial = []
    for key in keys:
        try:
            initial.append(score(key))
        except Exception:
            log.exception("US Bottom Fishing market evidence failed for listing %s", key)
            initial.append(row(key, "missing", "US daily evidence could not be evaluated",
                               reason_code="market_evidence_error", shared=True))

    await publish_progress([item for item in initial if item["setup_state"] in ("no_setup", "scored")])

    needs_financials = any(weights[key] > 0 for key in FINANCIAL_FACTORS)
    eligible = [r["listing"] for r in initial if needs_financials and r["setup_state"] == "missing" and r.get("points")]
    issuer_ids = expected_issuer_ids(stocks)
    issuer_options = {"expected_ciks": {key: issuer_ids[key] for key in eligible if key in issuer_ids}} if issuer_ids else {}
    sources = {}
    if eligible:
        try:
            sources = await us_market.issuer_packets(eligible, cutoff, facts=True, **issuer_options)
        except Exception:
            log.exception("US Bottom Fishing issuer source unavailable")
    rows = []
    eligible = set(eligible)
    for before in initial:
        key = before["listing"]
        if key in eligible:
            issuer = sources.get(key) or {"issue": "SEC company facts unavailable"}
            try:
                observed = score(key, issuer)
            except Exception:
                log.exception("US Bottom Fishing financial evidence failed for listing %s", key)
                before["evidence"]["financials"] = {"error": "SEC company facts could not be evaluated"}
            else:
                if financial_shadow and financial_evidence_version != BOTTOM_FINANCIAL_EVIDENCE_VERSION:
                    try:
                        trial = score(key, issuer, evidence_version=BOTTOM_FINANCIAL_EVIDENCE_VERSION,
                                      comparability_trial=True)
                        financials = trial["evidence"]["financials"]
                        observed["evidence"]["financial_shadow"] = {
                            "version": BOTTOM_FINANCIAL_EVIDENCE_VERSION, "score": trial["score"],
                            "reason_code": trial["reason_code"], "reason": trial["output"]["Reason"],
                            "accessions": financials.get("accessions", {}), "stale_factors": financials.get("stale_factors", []),
                            "reporting_basis": financials.get("reporting_basis", {}),
                            "derived_quarters": financials.get("derived_quarters", {}),
                            **({"basis_issue": financials["basis_issue"]} if "basis_issue" in financials else {}),
                        }
                    except Exception:
                        log.exception("US Bottom Fishing financial shadow failed for listing %s", key)
                        observed["evidence"]["financial_shadow"] = {
                            "version": BOTTOM_FINANCIAL_EVIDENCE_VERSION, "reason_code": "shadow_evidence_error",
                        }
                rows.append(observed)
                continue
        rows.append(before)
    await publish_progress(rows)
    return rows, next(reversed(schedule.values()), None)
