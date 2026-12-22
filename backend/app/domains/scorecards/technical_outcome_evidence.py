"""Verify independent forward prices on the original instrument and comparable share basis."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from math import isclose, isfinite
from urllib.parse import parse_qs, urlsplit

import httpx

from . import market_archive, technical_sources, us_market
from .research import INDIA, NEW_YORK, download

log = logging.getLogger(__name__)
SESSIONS = 20
REPLAY_HORIZONS = (1, 5, SESSIONS)


@dataclass(frozen=True)
class FrozenDecision:
    listing: str
    source_listing: str
    identity: str
    day: str
    decision_hash: str
    bar: dict
    observed_at: datetime
    uses_nse_actions: bool


def positive(value):
    try:
        return type(value) in (int, float) and isfinite(value) and value > 0
    except OverflowError:
        return False


def instant(value):
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def freeze(row, *, us):
    if not isinstance(row, dict):
        return None
    ledger = row.get("technical_v3") or {}
    if not isinstance(ledger, dict) or not isinstance(ledger.get("sources"), dict):
        return None
    source = ledger["sources"].get("stock") or {}
    if not isinstance(source, dict):
        return None
    bar = source.get("last_bar") or {}
    if not isinstance(bar, dict):
        return None
    listing, day = row.get("listing"), ledger.get("session")
    if ledger.get("vintage") != "prospective" or not isinstance(listing, str) or ":" not in listing:
        return None
    source_listing = ledger.get("canonical_listing") or listing
    if not isinstance(source_listing, str) or source_listing.partition(":")[0] != listing.partition(":")[0]:
        return None
    decision, observed, stamped = map(instant, (ledger.get("as_of"), ledger.get("observed_at"), bar.get("as_of")))
    if not all((decision, observed, stamped)) or not stamped <= decision <= observed or stamped.date().isoformat() != day:
        return None
    known = instant((bar.get("published_at") if not us else None) or bar.get("received_at"))
    if known is None or not stamped <= known <= (observed if us else decision):
        return None
    if not all(positive(bar.get(field)) for field in market_archive.OHLCV):
        return None
    identity, fingerprint = source.get("instrument"), ledger.get("input_hash")
    if not market_archive.identity_matches("us" if us else "india", source_listing, identity):
        return None
    if not isinstance(fingerprint, str) or not fingerprint:
        return None
    if any(issue in str(ledger.get("reason") or "").lower() for issue in ("identity changed", "price basis unresolved")):
        return None
    if us:
        if identity == market_archive.US_BENCHMARK or (bar.get("basis"), bar.get("feed")) not in market_archive.US_FEEDS:
            return None
    elif (bar.get("basis") != "venue-raw" or bar.get("isin") != identity or not source.get("action_url")):
        return None
    return FrozenDecision(listing, source_listing, identity, day, fingerprint, bar, observed,
                          str(source.get("action_url") or "").startswith(("https://www.nseindia.com/",
                                                                       "https://www.nseindia.in/")))


def horizon(decision, schedule):
    """Require a venue calendar, the exact original close, and twenty completed successors."""
    if decision.day not in schedule or instant(schedule[decision.day]) != instant(decision.bar["as_of"]):
        return {}
    days = [d for d in sorted(schedule) if d >= decision.day]
    if len(days) <= SESSIONS:
        return {}
    return {day: schedule[day] for day in days[:SESSIONS + 1]}


def verified_price(bar, day, calendar, decision, *, us, as_of):
    stamp = instant(bar.get("as_of"))
    received = instant(bar.get("received_at"))
    published = instant(bar.get("published_at"))
    if (
        stamp is None or stamp != instant(calendar[day]) or stamp > as_of
        or received is None or not stamp <= received <= as_of
        or published is not None and not stamp <= published <= as_of
        or not positive(bar.get("volume"))
    ):
        return False
    return market_archive.normalized_bar("us" if us else "india", decision.source_listing, decision.identity, day, bar) is not None


def covers_actions(raw, start, end, exit_close, observed_at):
    if not isinstance(raw, dict) or not isinstance(raw.get("actions"), list):
        return False
    action_stamp = instant(raw.get("observed_at"))
    if action_stamp is None or not exit_close <= action_stamp <= observed_at:
        return False
    try:
        source = parse_qs(urlsplit(raw["url"]).query)
        begin, finish = (datetime.strptime(source[key][0], "%d-%m-%Y").date()
                         for key in ("from_date", "to_date"))
        return (begin.isoformat() <= start <= end <= finish.isoformat()
                and market_archive.verified_action_source(raw["url"], begin, finish))
    except (KeyError, TypeError, ValueError):
        return False


def outcome(decision, calendar, bars, action_window, *, us, observed_at, india_open=None):
    days = list(calendar)
    if len(days) != SESSIONS + 1:
        return None
    decision_day, entry_day, exit_day = days[0], days[1], days[-1]
    # Indian special sessions can open at different times. Require prior-date
    # evidence where the published calendar only attests the closing time.
    entry_at = datetime.combine(date.fromisoformat(entry_day), time(9, 30) if us else india_open or time.min,
                                NEW_YORK if us else INDIA)
    # The original evidence must have been available before the separately measured entry.
    if decision.observed_at >= entry_at:
        return None
    points = tuple(bars.get(day) or {} for day in (decision_day, entry_day, exit_day))
    if not all(verified_price(b, d, calendar, decision, us=us, as_of=observed_at)
               for b, d in zip(points, (decision_day, entry_day, exit_day), strict=True)):
        return None
    anchor, entry, exit_quote = points
    # Verify the original, immutable price vintage on the exact refreshed listing.
    if not all(isclose(anchor[k], decision.bar[k], rel_tol=1e-8, abs_tol=1e-6)
               for k in market_archive.OHLCV):
        return None
    adjustments = {}
    if us:
        # Nasdaq's continuity heuristic cannot rule out a smaller split. A
        # verified adjusted capture can still label a Nasdaq decision when its
        # original OHLCV anchor independently agrees on the same share basis.
        if any((b["basis"], b["feed"]) != ("provider-split-adjusted", "yahoo-venue-chart") for b in points):
            return None
        # Independent captures cannot be mixed across split-adjusted vintages.
        if len({b["received_at"] for b in points}) != 1:
            return None
    else:
        if not covers_actions(action_window, decision_day, exit_day, instant(calendar[exit_day]), observed_at):
            return None
        for action in action_window["actions"]:
            effective = action.get("date") if isinstance(action, dict) else None
            try:
                date.fromisoformat(effective)
            except (TypeError, ValueError):
                return None
            if decision_day < effective <= exit_day:
                multiplier = action.get("multiplier")
                if not positive(multiplier):
                    return None
                adjustments[effective] = adjustments.get(effective, 1.) * multiplier

    def multiplier(start, end):
        factor = 1.
        for day, value in sorted(adjustments.items()):
            if start < day <= end:
                factor *= value
        return factor

    factor = multiplier(decision_day, exit_day)
    entry_factor = multiplier(entry_day, exit_day)
    exit_ref = exit_quote["close"]
    observed_close_return = exit_ref * factor / decision.bar["close"] - 1
    entry_return = exit_ref * entry_factor / entry["open"] - 1
    if not all(isfinite(value) for value in (observed_close_return, entry_return)):
        return None
    marks = {}
    for span in REPLAY_HORIZONS:
        day = days[span]
        bar = bars.get(day) or {}
        if not verified_price(bar, day, calendar, decision, us=us, as_of=observed_at):
            continue
        if us and (bar["received_at"], bar["basis"], bar["feed"]) != (entry["received_at"], entry["basis"], entry["feed"]):
            continue
        close_return = bar["close"] * multiplier(decision_day, day) / anchor["close"] - 1
        open_return = bar["close"] * multiplier(entry_day, day) / entry["open"] - 1
        if all(isfinite(value) for value in (close_return, open_return)):
            marks[str(span)] = {"session": day, "decision_close_return": close_return,
                                "next_open_return": open_return, "source": bar["url"]}
    gap = entry["open"] * multiplier(decision_day, entry_day) / anchor["close"] - 1
    return {
        "decision_hash": decision.decision_hash, "listing": decision.listing, "identity": decision.identity,
        "decision_session": decision_day, "entry_session": entry_day, "exit_session": exit_day,
        "decision_close_return": observed_close_return, "next_open_return": entry_return,
        "overnight_gap": gap if isfinite(gap) else None, "session_marks": marks,
        "share_multiplier": None if us else entry_factor, "observed_at": observed_at.isoformat(),
        "evidence": [
            {"session": day, **{key: b.get(key) for key in ("url", "as_of", "basis", "feed", "received_at", "published_at", "open", "close")}}
            for day, b in zip((decision_day, entry_day, exit_day), points, strict=True)
        ],
        "action_window": action_window if not us else None,
    }


def cutoff_for(day, now, *, us):
    zone = NEW_YORK if us else INDIA
    boundary = datetime.combine(date.fromisoformat(day) + timedelta(days=65), time.max, zone)
    return min(now, boundary)


def venue_calendar(day, venue, now, events, *, us):
    cutoff = cutoff_for(day, now, us=us)
    if us:
        return us_market.sessions(cutoff, 66)
    return technical_sources.session_calendar(cutoff, venue, events, 66)


def regular_india_open(venue, schedule, events):
    day = list(schedule)[1]
    close = instant(schedule[day])
    overrides = technical_sources.verified_calendar_events(events)
    special = overrides.get(day, {}).get("open_exchanges", ())
    if (close.weekday() >= 5 or close.time() != time(15, 30)
            or any(event["exchange"] == venue for event in special)):
        return None
    return time(9, 15)


async def india_calendar(client, archived):
    try:
        response = await client.get(technical_sources.HOLIDAYS)
        response.raise_for_status()
        current = response.json()["data"]
    except technical_sources.ERRORS:
        current = []
    return list({
        **technical_sources.verified_calendar_events(archived),
        **technical_sources.verified_calendar_events(current),
    }.values())


async def india_prices(client, venue, days, wanted):
    async def session(day, close):
        if venue not in ("NSE", "BSE") or not wanted:
            return {}
        # Each source serves the same dated venue file. Preserve the actual
        # source and the exact listing and ISIN carried by the exchange.
        options = {}
        if venue == "NSE":
            options = {
                "headers": {"User-Agent": "Cred-X/1.0", "Accept": "application/zip, application/octet-stream"},
                "timeout": 8,
            }
        for url in market_archive.india_bar_sources(venue, day):
            try:
                data = await download(client, url, limit=6_000_000, **options)
                received = datetime.now(timezone.utc).isoformat()
                parsed = await asyncio.to_thread(technical_sources.extract_archive, data, venue, day, close, wanted, url)
                accepted = {
                    listing: {**items[0], "received_at": received, "feed": "venue-archive"}
                    for listing, items in parsed.items() if len(items) == 1
                }
                if accepted:
                    return accepted
                log.info("Outcome archive contained no exact bars venue=%s session=%s", venue, day)
            except technical_sources.ERRORS as exc:
                log.warning("Outcome archive unavailable venue=%s session=%s reason=%s",
                            venue, day, technical_sources.action_failure_reason(exc))
        return {}
    fresh = await asyncio.gather(*(session(day, close) for day, close in days.items()))
    bars = {key: {} for key in wanted}
    for day, records in zip(days, fresh, strict=True):
        for key, value in records.items():
            bars[key][day] = value
    return bars


async def india_actions(client, start, end, identities):
    if not identities:
        return {}
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    try:
        rows, url = await technical_sources.verified_nse_action_ledger(client, first, last)
        actions = technical_sources.nse_actions(rows, set(identities))
    except technical_sources.ERRORS as exc:
        log.warning("Outcome corporate action window unavailable start=%s end=%s reason=%s",
                    start, end, technical_sources.action_failure_reason(exc))
        return {}
    receipt = datetime.now(timezone.utc).isoformat()
    return {
        identity: {"actions": events, "url": url, "observed_at": receipt, "from": start, "to": end}
        for identity, events in actions.items()
    }


async def us_prices(client, schedule, decisions):
    gate = asyncio.Semaphore(4)

    async def load(candidate):
        async with gate:
            # The venue adapter checks publication dates and rejects splits after this exact cutoff.
            rows = await us_market.history(client, candidate.source_listing,
                                           instant(next(reversed(schedule.values()))), schedule, allow_nasdaq=False)
        return us_market.captured_history(rows, candidate.identity)

    listings = {decision.source_listing: decision for decision in decisions}
    tasks = {listing: asyncio.create_task(load(decision)) for listing, decision in listings.items()}
    return await us_market.source_results(tasks, timeout=30)

