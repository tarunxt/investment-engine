"""Read verified retrospective outcome windows for a frozen strategy cohort.

No provider requests, no scoring reruns, and no mixing price bases or listing
identities. The legacy research-packet reader stays independent.
"""
from bisect import bisect_right
from collections import defaultdict
from datetime import date
from math import isfinite

from sqlalchemy import select

from . import market_archive as archive, technical_v3
from .market_archive_models import MarketActionWindow, MarketDailyBar
from .og_advice_sources import manifest_identity
from .strategy_performance_metrics import _outcome_for_sessions
from .technical_sources import session_calendar
from .us_market import sessions as us_sessions

MAX_IDENTITIES = 1200
MAX_SIGNALS = 20000
MAX_ACTION_RECEIPTS = 60000


def frozen_requests(cohorts, market):
    identities, requests = defaultdict(set), set()
    for cohort in cohorts:
        frozen = {}
        for stock in (cohort.get("manifest") or {}).get("stocks", ()):
            if not isinstance(stock, dict):
                continue
            key = stock.get("listing")
            identity = manifest_identity(stock, market)
            if archive.identity_matches(market, key, identity):
                identities[key].add(identity)
                frozen.setdefault(key, set()).add(identity)
        for key, values in frozen.items():
            if len(values) == 1:
                identity = next(iter(values))
                requests.add((key, cohort["screen_day"], identity))
                if cohort.get("final_day"):
                    requests.add((key, cohort["final_day"], identity))
    # A listing with differing frozen identities cannot borrow a newer security's history.
    exact = {key: next(iter(values)) for key, values in identities.items() if len(values) == 1}
    return exact, {item for item in requests if exact.get(item[0]) == item[2]}


async def action_receipts(db, identities, start, end, known):
    values = sorted(set(identities.values()))
    result = defaultdict(list)
    count = 0
    col = MarketActionWindow.__table__.c
    for offset in range(0, len(values), 200):
        query = select(MarketActionWindow.__table__).where(
            col.security_identity.in_(values[offset:offset + 200]), col.start_day <= end,
            col.end_day >= start, col.observed_at <= known,
        ).order_by(col.observed_at.desc(), col.version).limit(MAX_ACTION_RECEIPTS + 1)
        for row in await db.execute(query):
            count += 1
            if count > MAX_ACTION_RECEIPTS:
                return None
            if archive.verified_action_source(row.source, row.start_day, row.end_day):
                result[row.security_identity].append(row)
    return result


def comparable_window(market, listing, identity, window, history, schedule, receipts, known):
    if not window or any(day not in schedule for day in window):
        return None
    bars = [history.get(day) for day in window]
    for day, bar in zip(window, bars, strict=True):
        if not bar or archive.normalized_bar(market, listing, identity, day, bar) is None:
            return None
        received = archive.timestamp(bar["received_at"])
        close = archive.timestamp(schedule[day])
        if not close or archive.timestamp(bar["as_of"]) != close or not received or not close <= received <= known:
            return None
        if not bar.get("volume") or bar["volume"] <= 0:
            return None
    actions = []
    if market == "us":
        # A split-adjusted capture is coherent only within the same observed vintage.
        if any((bar["basis"], bar["feed"]) != ("provider-split-adjusted", "yahoo-venue-chart") for bar in bars):
            return None
        if len({archive.timestamp(bar["received_at"]) for bar in bars}) != 1:
            return None
    else:
        end_close = archive.timestamp(schedule[window[-1]])
        try:
            coverage = archive.combine_action_receipts(
                [row for row in receipts if end_close <= archive.utc_stamp(row.observed_at) <= known],
                date.fromisoformat(window[0]), date.fromisoformat(window[-1]))
        except (KeyError, TypeError, ValueError):
            return None
        if coverage is None:
            return None
        actions = coverage["actions"]
        if any(not isinstance(action, dict) or type(action.get("multiplier")) not in (float, int)
               or not isfinite(action["multiplier"]) or action["multiplier"] <= 0 for action in actions):
            return None
    prices, faults = technical_v3.normalise(bars, window, actions, schedule[window[-1]])
    if faults or set(prices) != set(window):
        return None
    return {day: {"open": values[0], "close": values[3]} for day, values in prices.items()}


async def load_outcomes(db, portfolio, cohorts, benchmark, cutoff, known, horizon):
    market = "us" if portfolio == "indmoney_us" else "india"
    exact, requests = frozen_requests(cohorts, market)
    if not requests:
        return {}, None, "no_frozen_identities"
    if len(exact) > MAX_IDENTITIES or len(requests) > MAX_SIGNALS:
        return {}, None, "archive_query_bound"
    start_day = min(day for _, day, _ in requests)
    calendar = ({"us": us_sessions(cutoff, 400)} if market == "us" else
                {venue: session_calendar(cutoff, venue, [], sessions=400) for venue in ("NSE", "BSE")})
    calendar = {venue: {day: close for day, close in schedule.items() if day > start_day}
                for venue, schedule in calendar.items()}
    primary_venue = "us" if market == "us" else "NSE"
    days = list(calendar[primary_venue])
    if not days:
        return {}, None, "calendar_unavailable"
    if market == "us":
        exact[benchmark] = archive.US_BENCHMARK
    else:
        # Use the identity attached to the verified exchange benchmark bars,
        # not a current ticker lookup or a guessed ETF identity.
        col = MarketDailyBar.__table__.c
        observed = (await db.execute(select(col.security_identity).distinct().where(
            col.market == market, col.listing == benchmark, col.known_at <= known,
            col.session.between(date.fromisoformat(days[0]), date.fromisoformat(days[-1])),
        ).limit(2))).scalars().all()
        if len(observed) != 1 or not archive.identity_matches(market, benchmark, observed[0]):
            return {}, None, "benchmark_identity_unavailable"
        exact[benchmark] = observed[0]
    histories = {}
    for venue, schedule in calendar.items():
        selected = {key: identity for key, identity in exact.items()
                    if market == "us" or key.partition(":")[0] == venue}
        histories.update(await archive.read_bars(db, market, selected, schedule, known))
    latest_bar = max(histories.get(benchmark, {}), default=None)
    receipts = await action_receipts(db, exact, date.fromisoformat(days[0]), date.fromisoformat(days[-1]), known) if market == "india" else {}
    if receipts is None:
        return {}, latest_bar, "action_receipt_query_bound"
    results, baseline = {}, {}
    for key, day, identity in sorted(requests):
        if key == benchmark:
            continue
        first = bisect_right(days, day)
        window = days[first:first + horizon] if horizon else days[first:]
        # No shortened horizon, no gaps around the start of a calendar segment.
        if not window or (horizon and len(window) != horizon) or (date.fromisoformat(window[0]) - date.fromisoformat(day)).days > 5:
            continue
        win = tuple(window)
        if win not in baseline:
            baseline[win] = comparable_window(market, benchmark, exact[benchmark], window, histories.get(benchmark, {}),
                calendar[primary_venue], receipts.get(exact[benchmark], ()), known)
        if not baseline[win]:
            continue
        venue = "us" if market == "us" else key.partition(":")[0]
        stock = comparable_window(market, key, identity, window, histories.get(key, {}), calendar[venue], receipts.get(identity, ()), known)
        if stock:
            result = _outcome_for_sessions(key, day, window, {key: stock, benchmark: baseline[win]}, benchmark, horizon)
            if result is not None:
                results[(key, day, identity)] = result
    return results, latest_bar, "complete_windows_only"
