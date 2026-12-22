"""Read verified retrospective outcome windows for a frozen strategy cohort.

No provider requests, no scoring reruns, and no mixing price bases or listing
identities. The legacy research-packet reader stays independent.
"""
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import date
from math import isfinite

from sqlalchemy import func, select

from . import market_archive as archive, technical_v3
from .market_archive_models import MarketActionWindow, MarketDailyBar
from .og_advice_sources import manifest_identity
from .strategy_performance_metrics import _outcome_for_sessions
from .technical_sources import session_calendar, read_verified_calendar_events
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
    table = MarketActionWindow.__table__
    col = table.c
    for offset in range(0, len(values), 200):
        # Once known_at is applied, a later receipt for the same identity,
        # exact date range and source supersedes the older versions for every
        # exit cutoff. Keep all different source/range observations, while
        # avoiding an ever-growing set of superseded copies on every read.
        ranked = select(table, func.row_number().over(
            partition_by=(col.security_identity, col.start_day, col.end_day, col.source),
            order_by=(col.observed_at.desc(), col.version),
        ).label("capture_rank")).where(
            col.security_identity.in_(values[offset:offset + 200]), col.start_day <= end,
            col.end_day >= start, col.observed_at <= known,
        ).subquery()
        query = select(*(ranked.c[column.name] for column in table.c)).where(
            ranked.c.capture_rank == 1,
        ).order_by(ranked.c.observed_at.desc(), ranked.c.version).limit(MAX_ACTION_RECEIPTS + 1)
        for row in await db.execute(query):
            count += 1
            if count > MAX_ACTION_RECEIPTS:
                return None
            if archive.verified_action_source(row.source, row.start_day, row.end_day):
                result[row.security_identity].append(row)
    return result


def comparable_window(market, listing, identity, window, history, schedule, receipts, known, *, failures=None):
    def reject(reason):
        if failures is not None:
            failures.append(reason)
        return None
    if not window or any(day not in schedule for day in window):
        return reject("calendar")
    bars = [history.get(day) for day in window]
    for day, bar in zip(window, bars, strict=True):
        if not bar:
            return reject("missing_bars")
        if archive.normalized_bar(market, listing, identity, day, bar) is None:
            return reject("bar_identity_or_source")
        received = archive.timestamp(bar["received_at"])
        close = archive.timestamp(schedule[day])
        if not close or archive.timestamp(bar["as_of"]) != close or not received or not close <= received <= known:
            return reject("bar_timestamp")
        if not bar.get("volume") or bar["volume"] <= 0:
            return reject("no_trade_volume")
    actions = []
    if market == "us":
        # A split-adjusted capture is coherent only within the same observed vintage.
        if any((bar["basis"], bar["feed"]) != ("provider-split-adjusted", "yahoo-venue-chart") for bar in bars):
            return reject("adjusted_basis")
        if len({archive.timestamp(bar["received_at"]) for bar in bars}) != 1:
            return reject("mixed_capture")
    else:
        end_close = archive.timestamp(schedule[window[-1]])
        try:
            coverage = archive.combine_action_receipts(
                [row for row in receipts if end_close <= archive.utc_stamp(row.observed_at) <= known],
                date.fromisoformat(window[0]), date.fromisoformat(window[-1]))
        except (KeyError, TypeError, ValueError):
            return reject("action_receipt_invalid")
        if coverage is None:
            return reject("action_receipt_missing")
        actions = coverage["actions"]
        if any(not isinstance(action, dict) or type(action.get("multiplier")) not in (float, int)
               or not isfinite(action["multiplier"]) or action["multiplier"] <= 0 for action in actions):
            return reject("action_multiplier_unresolved")
    prices, faults = technical_v3.normalise(bars, window, actions, schedule[window[-1]])
    if faults or set(prices) != set(window):
        return reject("normalization")
    return {day: {"open": values[0], "close": values[3]} for day, values in prices.items()}


def capture_window(listing, identity, window, newest, captures, schedule, known, failures):
    # Preserve the newest-per-day result if it is already a verified coherent
    # capture. Otherwise try independently complete captures, not a patched
    # together series; never choose a candidate by its measured return.
    for history in (newest, *captures):
        if result := comparable_window("us", listing, identity, window, history, schedule, (), known,
                                      failures=failures):
            return result
    return None


def needs_coherent_capture(history, window):
    bars = [history.get(day) for day in window]
    if not bars or any(not bar or (bar.get("basis"), bar.get("feed")) !=
                       ("provider-split-adjusted", "yahoo-venue-chart") or not bar.get("volume") for bar in bars):
        return True
    stamps = {archive.timestamp(bar.get("received_at")) for bar in bars}
    return None in stamps or len(stamps) != 1


async def load_outcomes(db, portfolio, cohorts, benchmark, cutoff, known, horizon, *, diagnostics=None):
    market = "us" if portfolio == "indmoney_us" else "india"
    exact, requests = frozen_requests(cohorts, market)
    if diagnostics is not None:
        diagnostics.update(frozen_identities=len(exact), requested_windows=len(requests))
    if not requests:
        return {}, None, "no_frozen_identities"
    if len(exact) > MAX_IDENTITIES or len(requests) > MAX_SIGNALS:
        return {}, None, "archive_query_bound"
    start_day = min(day for _, day, _ in requests)
    events = (await read_verified_calendar_events(cutoff, db=db, known_at=known,
                first_day=date.fromisoformat(start_day), future_days=0, use_cache=False) if market == "india" else [])
    calendar = ({"us": us_sessions(cutoff, 400)} if market == "us" else
                {venue: session_calendar(cutoff, venue, events, sessions=400) for venue in ("NSE", "BSE")})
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
    def mature_window(day):
        first = bisect_right(days, day)
        window = days[first:first + horizon] if horizon else days[first:]
        # No shortened horizon, no gaps around the start of a calendar segment.
        if not window or (horizon and len(window) != horizon) or (date.fromisoformat(window[0]) - date.fromisoformat(day)).days > 5:
            return ()
        return tuple(window)

    histories, baseline, receipts = {}, {}, {}
    if market == "india":
        # A stock outcome cannot be used unless its exact benchmark window
        # is mature and independently verified. Read that evidence first;
        # avoid scanning archived stock captures/receipts for windows which
        # will inevitably be excluded. Keep all benchmark sessions for the
        # coverage diagnostic, even if every requested window is immature.
        histories.update(await archive.read_bars(db, market, {benchmark: exact[benchmark]}, calendar[primary_venue], known))
        windows = {mature_window(day) for key, day, _ in requests if key != benchmark} - {()}
        start, end = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
        if windows:
            receipts = await action_receipts(db, {benchmark: exact[benchmark]}, start, end, known)
            if receipts is None:
                return {}, max(histories.get(benchmark, {}), default=None), "action_receipt_query_bound"
        for window in sorted(windows):
            reasons = []
            base = comparable_window(market, benchmark, exact[benchmark], window,
                histories.get(benchmark, {}), calendar[primary_venue], receipts.get(exact[benchmark], ()),
                known, failures=reasons)
            baseline[window] = (base, reasons[0] if reasons and not base else None)
        needed = defaultdict(set)
        for key, day, identity in requests:
            window = mature_window(day)
            if key != benchmark and window and baseline[window][0]:
                needed[key].add(window)
        for venue, schedule in calendar.items():
            selected = {key: exact[key] for key in needed if key.partition(":")[0] == venue}
            if selected:
                histories.update(await archive.read_bars(db, market, selected, schedule, known))
        # The bar checks precede corporate-action checks. If every candidate
        # window lacks a bar, an action receipt cannot change its result.
        receipt_keys = {key: exact[key] for key, windows in needed.items()
            if exact[key] != exact[benchmark] and any(
                all(histories.get(key, {}).get(day) for day in window) for window in windows)}
        if receipt_keys:
            stock_receipts = await action_receipts(db, receipt_keys, start, end, known)
            if stock_receipts is None:
                return {}, max(histories.get(benchmark, {}), default=None), "action_receipt_query_bound"
            receipts.update(stock_receipts)
        if diagnostics is not None:
            diagnostics.update(mature_benchmark_windows=len(baseline),
                               verified_benchmark_windows=sum(bool(value[0]) for value in baseline.values()),
                               stock_archive_identities_read=len(needed), stock_action_identities_read=len(set(receipt_keys.values())))
    else:
        for venue, schedule in calendar.items():
            selected = {key: identity for key, identity in exact.items()}
            histories.update(await archive.read_bars(db, market, selected, schedule, known))
    coherent = {}
    if market == "us":
        # A coherent lookup is needed only for affected listings/windows. Do
        # not reread every archive version when the latest read suffices.
        missing = set()
        for key, day, _ in requests:
            first = bisect_right(days, day)
            window = days[first:first + horizon] if horizon else days[first:]
            if not window or horizon and len(window) != horizon:
                continue
            for listing in (key, benchmark):
                if listing not in missing and needs_coherent_capture(histories.get(listing, {}), window):
                    missing.add(listing)
        if missing:
            coherent = await archive.read_us_coherent_captures(db, {key: exact[key] for key in missing},
                calendar[primary_venue], known, capture_limit=2)
    latest_bar = max(histories.get(benchmark, {}), default=None)
    results = {}
    counts = Counter()
    def evaluate(key, identity, window, venue):
        reasons = []
        if market == "us":
            value = capture_window(key, identity, window, histories.get(key, {}), coherent.get(key, ()),
                                   calendar[venue], known, reasons)
        else:
            value = comparable_window(market, key, identity, window, histories.get(key, {}), calendar[venue],
                                      receipts.get(identity, ()), known, failures=reasons)
        return value, (reasons[0] if reasons and not value else None)
    for key, day, identity in sorted(requests):
        if key == benchmark:
            counts["benchmark_signal_excluded"] += 1
            continue
        win = mature_window(day)
        if not win:
            counts["immature_or_calendar"] += 1
            continue
        window = win
        if win not in baseline:
            baseline[win] = evaluate(benchmark, exact[benchmark], window, primary_venue)
        base, reason = baseline[win]
        if not base:
            counts[f"benchmark_{reason or 'unavailable'}"] += 1
            continue
        venue = "us" if market == "us" else key.partition(":")[0]
        stock, reason = evaluate(key, identity, window, venue)
        if stock:
            result = _outcome_for_sessions(key, day, window, {key: stock, benchmark: base}, benchmark, horizon)
            if result is not None:
                results[(key, day, identity)] = result
                counts["complete"] += 1
            else:
                counts["return_continuity"] += 1
        else:
            counts[f"stock_{reason or 'unavailable'}"] += 1
    if diagnostics is not None:
        diagnostics.update(window_status_counts=dict(sorted(counts.items())),
                           benchmark_bar_sessions=len(histories.get(benchmark, {})))
    return results, latest_bar, "complete_windows_only"

