"""Read the existing public archive for OG advisories at an owned saved decision."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
import logging

from redis.exceptions import RedisError

from . import india_tight_base_identity, market_archive, technical_v3
from .og_setup_gate import POLICY as SETUP_POLICY, chart_gate
from .og_chart_advice import (
    CHANNEL_HISTORY_SESSIONS, POLICY, SETUPS, TIGHT_BASE, TIGHT_BASE_SESSIONS, TIGHT_BASE_WIDTH_SESSIONS, chart_summary,
    eligible_tight_base_channel, exceeds_tight_base_width, fit, setup_fit, tight_base, tight_base_channel,
)

log = logging.getLogger(__name__)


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
                           gaps=None, private=None, allow_short=False, allowed_feeds=None,
                           required_sessions=CHANNEL_HISTORY_SESSIONS):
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
        if gaps is not None and len(schedule) < required_sessions:
            gaps.update(dict.fromkeys(exact, "calendar"))
            continue
        if not schedule:
            continue
        splits = {}
        if market == "india" and gaps is not None:
            splits = india_tight_base_identity.split_transitions(exact, schedule)
            archive = await india_tight_base_identity.read_bars(db, exact, schedule, observed, splits)
        else:
            archive = await market_archive.read_bars(db, market, exact, schedule, observed)
        windows = {listing: _contiguous_same_feed(archive.get(listing, {}), schedule) for listing in exact}
        if market == "india":
            if private:
                dates = dict.fromkeys(exact, (next(iter(schedule)), next(reversed(schedule))))
            else:
                dates = {listing: (rows[0][0], rows[-1][0]) for listing, rows in windows.items()
                         if rows and (gaps is None or len(rows) >= (
                             TIGHT_BASE_WIDTH_SESSIONS if allow_short else required_sessions))}
            action_windows = await market_archive.read_action_windows(db, exact, dates, observed, combine=gaps is not None)
            if private:
                await private.fill(exact, schedule, archive, action_windows, splits=splits)
                observed = datetime.now(timezone.utc)
                windows = {listing: _contiguous_same_feed(archive.get(listing, {}), schedule) for listing in exact}
            if allow_short:
                # A recent, verified window can rule out a base even when an older action interval is missing.
                for size in (TIGHT_BASE_SESSIONS, TIGHT_BASE_WIDTH_SESSIONS):
                    recent = {key: (rows[-size][0], rows[-1][0]) for key, rows in windows.items()
                              if key not in action_windows and len(rows) >= size}
                    recovered = await market_archive.read_action_windows(db, exact, recent, observed, combine=True)
                    for key in recovered:
                        windows[key] = windows[key][-size:]
                    action_windows.update(recovered)
            for listing, split in splits.items():
                if listing in action_windows:
                    action_windows[listing] = split.adjust_ledger(action_windows[listing])
        for listing, rows in windows.items():
            if allowed_feeds is not None and (not rows or rows[-1][1].get("feed") not in allowed_feeds):
                continue
            if gaps is not None:
                if len(rows) < required_sessions:
                    gaps[listing] = "bars"
                    if not (allow_short and len(rows) >= TIGHT_BASE_WIDTH_SESSIONS and listing in action_windows):
                        continue
                else:
                    gaps.pop(listing, None)
            if not rows:
                continue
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
                if sources := sorted({bar["url"] for bar in raw if bar.get("provider_verified")}):
                    result[listing]["history_sources"] = sources
    return result


def india_listing(security):
    return f"{security['exchange']}:{security['symbol']}" if security else None


def india_tight_base_error(coverage):
    if coverage.get("directory_unavailable"):
        return "The India listing directory was unavailable."
    if unverified := coverage["unverified"]:
        if unverified == 1:
            return "1 candidate lacked verified six-month chart data."
        return f"{unverified} candidates lacked verified six-month chart data."
    if coverage.get("query_unverified"):
        return f"{coverage['query_unverified']} chart-qualified candidates lacked verifiable query inputs."
    if coverage["candidates"] and coverage["candidates"] == coverage.get("excluded"):
        return "No source candidate could be matched to a verified India listing."
    return None


def _short_rejection(bars):
    return len(bars) < CHANNEL_HISTORY_SESSIONS and (
        exceeds_tight_base_width(bars) or tight_base(bars)["status"] in {"Partial", "Does not fit"})


def _needs_chart(identities, windows, allow_short=True):
    return {key: isin for key, isin in identities.items()
            if len(bars := windows.get(key, {}).get("bars", ())) < CHANNEL_HISTORY_SESSIONS
            and not (allow_short and _short_rejection(bars))}


async def india_tight_base_assessment(db, resolutions, captured_at, *, recover=False, directory_unavailable=False,
                                    owner=None, setup=None):
    from app.domains.bottom_fishing.archive_readiness import archive_scope
    from .research import INDIA

    allow_short = setup in (None, TIGHT_BASE)
    identities = {}
    excluded = 0
    for security, _, _ in resolutions:
        listing, isin = india_listing(security), (security or {}).get("isin")
        if listing and market_archive.identity_matches("india", listing, isin):
            identities[listing] = isin
        else:
            excluded += 1
    gaps, archive_check, history_ineligible = {}, {}, set()
    private_report, private_failures = {}, {}
    if identities:
        known_at = datetime.now(timezone.utc) if recover else captured_at
        schedules, manifest, _, _ = await archive_scope(db, captured_at.astimezone(INDIA).date(),
                                                        min(known_at, captured_at), None, None, CHANNEL_HISTORY_SESSIONS)
        windows = await archived_windows(db, "india", identities, captured_at, known_at, schedules=schedules, gaps=gaps,
                                         allow_short=recover and allow_short)
        missing = _needs_chart(identities, windows, allow_short)
        if recover and missing:
            from .india_tight_base_archive import index_action_history, repair_india_tight_base_archive

            master = (manifest.payload.get("instruments") or {}) if manifest else {}
            if await index_action_history(db, missing, schedules, master, known_at):
                windows.update(await archived_windows(db, "india", missing, captured_at, known_at, schedules=schedules,
                                                      gaps=gaps, allow_short=allow_short))
                missing = _needs_chart(missing, windows, allow_short)
        if recover and missing:
            archive_check = await repair_india_tight_base_archive(db, missing, schedules, master, known_at)
            history_ineligible = set(archive_check.pop("history_ineligible", ()))
            for key in history_ineligible:
                missing.pop(key, None)
                gaps.pop(key, None)
            if missing:
                windows.update(await archived_windows(db, "india", missing, captured_at, datetime.now(timezone.utc),
                                                      schedules=schedules, gaps=gaps, allow_short=allow_short))
                missing = _needs_chart(missing, windows, allow_short)
            if missing:
                from .india_tight_base_upstox import private_recovery

                try:
                    async with private_recovery(owner) as private:
                        windows.update(await archived_windows(db, "india", missing, captured_at,
                                                              datetime.now(timezone.utc), schedules=schedules,
                                                              gaps=gaps, private=private, allow_short=allow_short))
                        if private:
                            private_report.update(private.stats, private_requests=private.calls)
                            private_failures.update(private.failures)
                            if private.stop:
                                private_report["private_stop"] = private.stop
                        elif owner is not None and any(key in gaps for key in missing):
                            private_report["private_stop"] = "connection"
                except (RedisError, RuntimeError):
                    log.warning("India private Tight Base evidence unavailable", exc_info=True)
                    windows.update(await archived_windows(db, "india", missing, captured_at,
                                                          datetime.now(timezone.utc), schedules=schedules, gaps=gaps,
                                                          allow_short=allow_short))
    else:
        windows = {}
    measured, early_rejected, eligible = set(), 0, {}
    rejected = Counter()
    for listing, observation in windows.items():
        if setup:
            gate = chart_gate(setup, observation["bars"])
            if gate["status"] != "Unverified":
                measured.add(listing)
                if gate["status"] == "Fits":
                    chart = tight_base_channel(observation["bars"]) if setup == TIGHT_BASE else gate
                    eligible[listing] = {**chart, "setup_chart": gate, "listing": listing,
                                         **{name: value for name, value in observation.items() if name != "bars"}}
                else:
                    rejected.update(gate["reasons"])
                continue
            if not allow_short or len(observation["bars"]) >= CHANNEL_HISTORY_SESSIONS:
                continue
        chart = tight_base_channel(observation["bars"])
        if chart is None:
            bars = observation["bars"]
            if _short_rejection(bars):
                measured.add(listing)
                early_rejected += 1
                gaps.pop(listing, None)
            continue
        measured.add(listing)
        if eligible_tight_base_channel(chart):
            eligible[listing] = {**chart, "listing": listing,
                                 **{name: value for name, value in observation.items() if name != "bars"}}
    unresolved = identities.keys() - measured - history_ineligible
    unverified = len(unresolved)
    coverage = {"candidates": len(identities) + excluded, "qualified": len(eligible), "unverified": unverified}
    if setup:
        coverage.update(setup_policy=SETUP_POLICY, rejected_reasons=dict(rejected))
    if early_rejected:
        coverage["verified_short_window_rejections"] = early_rejected
    if history_ineligible:
        coverage["history_ineligible"] = len(history_ineligible)
    if excluded:
        coverage["excluded"] = excluded
    if directory_unavailable:
        coverage["directory_unavailable"] = True
    if recover and unverified:
        reasons = {listing: gaps.get(listing, "basis_or_volume") for listing in unresolved}
        coverage["gaps"] = dict(Counter(reasons.values()))
        coverage["unverified_listings"] = [
            {"listing": listing, "reason": reasons[listing],
             **({"provider_issue": private_failures[listing]} if listing in private_failures else {})}
            for listing in sorted(unresolved)[:100]
        ]
    if private_report or (unverified and archive_check):
        coverage["archive_check"] = {**archive_check, **private_report}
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
