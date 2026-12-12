"""Read the existing public archive for OG advisories at an owned saved decision."""

from collections import Counter, defaultdict
from datetime import datetime, timezone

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


async def archived_windows(db, market, identities, decision_cutoff, known_at, *, calendar_events=None, schedules=None,
                           gaps=None):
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
        if gaps is not None and len(schedule) < CHANNEL_HISTORY_SESSIONS:
            gaps.update(dict.fromkeys(exact, "calendar"))
            continue
        if not schedule:
            continue
        archive = await market_archive.read_bars(db, market, exact, schedule, observed)
        windows = {}
        for listing in exact:
            rows = _contiguous_same_feed(archive.get(listing, {}), schedule)
            if gaps is not None and len(rows) < CHANNEL_HISTORY_SESSIONS:
                gaps[listing] = "bars"
            elif rows:
                if gaps is not None:
                    gaps.pop(listing, None)
                windows[listing] = rows
        if market == "india":
            dates = {listing: (rows[0][0], rows[-1][0]) for listing, rows in windows.items()}
            action_windows = await market_archive.read_action_windows(db, exact, dates, observed, combine=gaps is not None)
        for listing, rows in windows.items():
            if market == "india" and not (actions := action_windows.get(listing)):
                if gaps is not None:
                    gaps[listing] = "actions"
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
            if market == "india" and gaps is not None:
                result[listing]["action_sources"] = actions["sources"]
    return result


def india_listing(security):
    return f"{security['exchange']}:{security['symbol']}" if security else None


def india_tight_base_error(coverage):
    if coverage.get("directory_unavailable"):
        return "The India listing directory was unavailable."
    if unverified := coverage["unverified"]:
        return f"{unverified} candidates lacked verified six-month chart data."
    if coverage["candidates"] and coverage["candidates"] == coverage.get("excluded"):
        return "No source candidate could be matched to a verified India listing."
    return None


async def india_tight_base_assessment(db, resolutions, captured_at, *, recover=False, directory_unavailable=False):
    from app.domains.bottom_fishing.archive_readiness import archive_scope
    from .research import INDIA

    identities = {}
    excluded = 0
    for security, _, _ in resolutions:
        listing, isin = india_listing(security), (security or {}).get("isin")
        if listing and market_archive.identity_matches("india", listing, isin):
            identities[listing] = isin
        else:
            excluded += 1
    gaps, archive_check, history_ineligible = {}, {}, set()
    if identities:
        known_at = datetime.now(timezone.utc) if recover else captured_at
        schedules, manifest, _, _ = await archive_scope(db, captured_at.astimezone(INDIA).date(),
                                                        min(known_at, captured_at), None, None, CHANNEL_HISTORY_SESSIONS)
        windows = await archived_windows(db, "india", identities, captured_at, known_at, schedules=schedules, gaps=gaps)
        missing = {key: isin for key, isin in identities.items()
                   if len(windows.get(key, {}).get("bars", ())) < CHANNEL_HISTORY_SESSIONS}
        if recover and missing:
            from .india_tight_base_archive import repair_india_tight_base_archive

            master = (manifest.payload.get("instruments") or {}) if manifest else {}
            archive_check = await repair_india_tight_base_archive(db, missing, schedules, master, known_at)
            history_ineligible = set(archive_check.pop("history_ineligible", ()))
            for key in history_ineligible:
                missing.pop(key, None)
                gaps.pop(key, None)
            windows.update(await archived_windows(db, "india", missing, captured_at, datetime.now(timezone.utc),
                                                  schedules=schedules, gaps=gaps))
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
    unverified = len(identities) - measured - len(history_ineligible)
    coverage = {"candidates": len(identities) + excluded, "qualified": len(eligible), "unverified": unverified}
    if history_ineligible:
        coverage["history_ineligible"] = len(history_ineligible)
    if excluded:
        coverage["excluded"] = excluded
    if directory_unavailable:
        coverage["directory_unavailable"] = True
    if recover and unverified:
        reasons = Counter(gaps.values())
        if unresolved := unverified - sum(reasons.values()):
            reasons["basis_or_volume"] = unresolved
        coverage["gaps"] = dict(reasons)
        if archive_check:
            coverage["archive_check"] = archive_check
    return eligible, coverage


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
