"""Read the existing public archive for OG advisories at an owned saved decision."""

from collections import defaultdict

from . import market_archive, technical_v3
from .og_chart_advice import (
    CHANNEL_HISTORY_SESSIONS, POLICY, SETUPS, chart_summary, eligible_tight_base_channel, fit, setup_fit,
    tight_base_channel,
)


def archive_schedule(market, venue, cutoff, calendar_events=None):
    if market == "us":
        from .us_market import sessions

        return sessions(cutoff, 80)
    from .technical_sources import session_calendar

    return session_calendar(cutoff, venue, calendar_events, sessions=80)


def _contiguous_same_feed(history, schedule):
    """Only a continuous ending window from one venue and basis can compare prices or volume."""
    rows = []
    expected = None
    for day in reversed(schedule):
        if not (current := history.get(day)):
            break
        feed = current.get("basis"), current.get("feed")
        if expected is not None and feed != expected:
            break
        expected = feed
        rows.append((day, current))
    return rows[::-1]


async def archived_windows(db, market, identities, decision_cutoff, known_at, *, calendar_events=None, schedules=None):
    decision = market_archive.timestamp(decision_cutoff)
    observed = market_archive.timestamp(known_at)
    if not decision or not observed or observed < decision:
        return {}
    groups = defaultdict(dict)
    for listing, identity in identities.items():
        if market_archive.identity_matches(market, listing, identity):
            groups[listing.partition(":")[0] if market == "india" else "us"][listing] = identity

    result = {}
    for venue, exact in groups.items():
        schedule = (archive_schedule(market, venue, decision, calendar_events)
                    if schedules is None else schedules.get(venue, {}))
        if not schedule:
            continue
        archive = await market_archive.read_bars(db, market, exact, schedule, observed)
        windows = {}
        for listing in exact:
            if rows := _contiguous_same_feed(archive.get(listing, {}), schedule):
                windows[listing] = rows
        if market == "india":
            dates = {listing: (rows[0][0], rows[-1][0]) for listing, rows in windows.items()}
            action_windows = await market_archive.read_action_windows(db, exact, dates, observed)
        for listing, rows in windows.items():
            if market == "india" and not (actions := action_windows.get(listing)):
                continue
            days, raw = zip(*rows, strict=True)
            basis = actions["actions"] if market == "india" else ()
            prices, _ = technical_v3.normalise(raw, days, basis, decision.isoformat())
            session, last = rows[-1]
            if session not in prices or prices[session][4] == 0:
                continue
            adjusted = []
            for day in reversed(days):
                if day not in prices:
                    break
                adjusted.append((day, prices[day]))
            result[listing] = {"bars": adjusted[::-1], "source": last["url"], "session": session,
                               "decision_at": last["as_of"], "known_at": observed.isoformat(),
                               "received_at": last["received_at"]}
    return result


def india_listing(security):
    return f"{security['exchange']}:{security['symbol']}" if security else None


async def india_tight_base_assessment(db, resolutions, captured_at):
    from app.domains.bottom_fishing.archive_readiness import archive_scope
    from .research import INDIA

    identities = {india_listing(security): security.get("isin") for security, _, _ in resolutions if security}
    if identities:
        schedules, _, _, _ = await archive_scope(db, captured_at.astimezone(INDIA).date(), captured_at,
                                                 None, None, CHANNEL_HISTORY_SESSIONS)
        windows = await archived_windows(db, "india", identities, captured_at, captured_at, schedules=schedules)
    else:
        windows = {}
    measured, eligible = 0, {}
    for listing, observation in windows.items():
        chart = tight_base_channel(observation["bars"])
        if chart is None:
            continue
        measured += 1
        if eligible_tight_base_channel(chart):
            eligible[listing] = {**chart, "listing": listing,
                                 **{name: value for name, value in observation.items() if name != "bars"}}
    total = len(identities) + sum(security is None for security, _, _ in resolutions)
    return eligible, {"candidates": total, "qualified": len(eligible), "unverified": total - measured}


def manifest_identity(stock, market):
    return stock.get("isin") if market == "india" else stock.get("identity")


async def basket_chart_reviews(db, portfolio, manifest, final_at=None, *, calendar_events=None):
    market = "us" if portfolio == "indmoney_us" else "india"
    stocks = {row["listing"]: row for row in manifest.get("stocks", ())}
    identities = {key: manifest_identity(row, market) for key, row in stocks.items()}
    cutoff = manifest.get("as_of")
    published = market_archive.timestamp(cutoff)
    observed = final_at if published and final_at and final_at >= published else cutoff
    observations = await archived_windows(db, market, identities, cutoff, observed, calendar_events=calendar_events)
    result = {}
    for listing, stock in stocks.items():
        row = {"listing": listing, "research_listing": listing}
        if observed := observations.get(listing):
            evidence = {key: value for key, value in observed.items() if key != "bars"}
            bars = observed["bars"]
            tags = {value.partition(":")[0] for value in stock.get("screener_runs", ())}
            setups = {name: setup_fit(name, bars) for name in SETUPS if name in tags}
            row.update(evidence, **chart_summary(bars), setup_fits=setups)
        else:
            row.update(exit_status="Unverified", reason="Completed same-listing archive evidence was unavailable at this cutoff.")
        result[listing] = row
        # Canonical equity and execution aliases can differ. Preserve the research listing
        # so quote-time advice can decline a cross-venue estimate.
        for execution in stock.get("venue_listings", ()):
            if execution not in stocks and execution != listing:
                result[execution] = {**row, "listing": execution}
    return {"policy": POLICY, "rows": result}


async def captured_setup_fit(db, market, scan, listing, identity, close, known_at, *, capture, tier=None):
    saved = await archived_windows(db, market, {listing: identity}, close, known_at)
    if evidence := saved.get(listing):
        result = setup_fit(scan, evidence["bars"])
        result.update({key: value for key, value in evidence.items() if key != "bars"})
    else:
        result = fit(scan, "Unverified", "Completed same-listing archive evidence was unavailable at this cutoff.")
    return {"listing": listing, "capture": capture, "match_tier": tier, **result}
