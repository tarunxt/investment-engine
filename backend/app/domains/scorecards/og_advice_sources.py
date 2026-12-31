"""Read the existing public archive for OG advisories at an owned saved decision."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
import logging

from redis.exceptions import RedisError

from . import india_chart_actions, india_tight_base_identity, market_archive, technical_v3
from .india_chart_recovery import ChartRecovery
from .og_setup_gate import (
    MAX_PULLBACK_PCT, PULLBACK_SESSIONS, SHORT_REJECTION_SESSIONS, TREND_PULLBACK,
    pullback_depth_floor, tight_base_width_floor,
)
from .og_setup_gate import POLICY as SETUP_POLICY
from .og_chart_advice import (
    CHANNEL_HISTORY_SESSIONS, POLICY, SETUPS, TIGHT_BASE, TIGHT_BASE_MAX_WIDTH, TIGHT_BASE_SESSIONS,
    TIGHT_BASE_WIDTH_SESSIONS, chart_summary, fit, setup_fit,
)

log = logging.getLogger(__name__)


def archive_schedule(market, venue, cutoff, calendar_events=None):
    if market == "us":
        from .us_market import sessions

        return sessions(cutoff, 80)
    from .technical_sources import session_calendar

    return session_calendar(cutoff, venue, calendar_events, sessions=80)


def _contiguous_same_feed(history, schedule, coherent_adjusted=False):
    """Only a continuous ending window from one venue and basis can compare prices or volume."""
    rows = []
    expected = None
    for day in reversed(schedule):
        if not (current := history.get(day)):
            break
        feed = current.get("basis"), current.get("feed")
        if coherent_adjusted and feed[0] == "provider-split-adjusted":
            feed += (current.get("received_at"),)
        if expected is not None and feed != expected:
            break
        expected = feed
        rows.append((day, current))
    return rows[::-1]


async def _verified_price_rejections(db, exact, archive, schedule, decision, observed, setup):
    """Resolve only failures forced by actual exchange trades within the recent gate window."""
    if setup == TREND_PULLBACK:
        size, threshold, bound = PULLBACK_SESSIONS, MAX_PULLBACK_PCT, pullback_depth_floor
        reason, metric = "Verified trades prove the pullback exceeds 10%.", "pullback_depth_floor_pct"
    else:
        size, threshold, bound = TIGHT_BASE_WIDTH_SESSIONS, 100 * TIGHT_BASE_MAX_WIDTH, tight_base_width_floor
        reason, metric = "Verified trades prove the seven-session range exceeds 8%.", "tight_base_width_floor_pct"
    days = tuple(schedule)[-size:]
    if len(days) < size:
        return {}
    bounds = {}
    for listing in exact:
        venue = listing.split(":", 1)[0]
        history = archive.get(listing, {})
        records = [row for day in days if (row := history.get(day)) and row["basis"] == "venue-raw"
                   and row["url"] in market_archive.india_bar_sources(venue, day)]
        prices, _ = technical_v3.normalise(records, days, (), decision.isoformat())
        floor = bound({day: row for day, row in prices.items() if row[4] and row[4] > 0}, days)
        if floor is not None and floor > threshold:
            bounds[listing] = floor
    covering = dict.fromkeys(bounds, (days[0], days[-1]))
    ledgers = await market_archive.read_action_windows(db, exact, covering, observed, combine=True) if covering else {}
    # The bound above used raw trades. A corporate action within this window
    # would require a separate basis check before those prices can be compared.
    return {listing: {"short_rejection": True, "reasons": [reason],
                      "rejection_session_start": days[0], "rejection_session_end": days[-1],
                      metric: round(bounds[listing], 4),
                      "action_sources": [{"url": url} for url in ledger["sources"]]}
            for listing, ledger in ledgers.items() if not ledger["actions"]}


async def archived_windows(db, market, identities, decision_cutoff, known_at, *, calendar_events=None, schedules=None,
                           gaps=None, private=None, cached_owner=None, cached_report=None, short_windows=(), allowed_feeds=None,
                           required_sessions=CHANNEL_HISTORY_SESSIONS, decision_window=False, gap_details=None,
                           price_rejections=None, setup=None):
    decision = market_archive.timestamp(decision_cutoff)
    observed = market_archive.timestamp(known_at)
    if not decision or not observed or observed < decision:
        return {}
    if market == "india" and schedules is None and calendar_events is None:
        from .technical_sources import read_verified_calendar_events

        calendar_events = await read_verified_calendar_events(decision, db=db, known_at=observed,
            sessions=80, future_days=0, use_cache=False)
    groups = defaultdict(dict)
    for listing, identity in identities.items():
        if market_archive.identity_matches(market, listing, identity):
            groups[listing.partition(":")[0] if market == "india" else "us"][listing] = identity

    result = {}
    minimum = min(short_windows, default=required_sessions)
    for venue, exact in groups.items():
        schedule = (archive_schedule(market, venue, decision, calendar_events)
                    if schedules is None else schedules.get(venue, {}))
        if gaps is not None and len(schedule) < required_sessions:
            gaps.update(dict.fromkeys(exact, "calendar"))
            if gap_details is not None:
                for listing, identity in exact.items():
                    gap_details[listing] = {"identity": identity, "required_sessions": required_sessions,
                                            "calendar_sessions": len(schedule)}
            continue
        if not schedule:
            continue
        splits = {}
        options = {"include_feed": True} if market == "india" and allowed_feeds is not None else {}
        if market == "india" and gaps is not None:
            splits = india_tight_base_identity.split_transitions(exact, schedule)
            archive = await india_tight_base_identity.read_bars(db, exact, schedule, observed, splits, **options)
        else:
            archive = await market_archive.read_bars(db, market, exact, schedule, observed, **options)
        windows = {listing: _contiguous_same_feed(archive.get(listing, {}), schedule, decision_window) for listing in exact}
        if market == "india":
            if private:
                dates = dict.fromkeys(exact, (next(iter(schedule)), next(reversed(schedule))))
            else:
                dates = {listing: (rows[0][0], rows[-1][0]) for listing, rows in windows.items()
                         if rows and (gaps is None or len(rows) >= minimum)}
            action_windows = await market_archive.read_action_windows(
                db, exact, dates, observed, combine=gaps is not None or decision_window,
            )
            if cached_owner is not None:
                from .india_tight_base_upstox import cached_action_windows

                wanted = {key: exact[key] for key in dates.keys() - action_windows.keys()}
                cached = await cached_action_windows(cached_owner, wanted, schedule)
                action_windows.update(cached)
                if cached and cached_report is not None:
                    cached_report["private_cached_action_windows"] = cached_report.get("private_cached_action_windows", 0) + len(cached)
            if private:
                await private.fill(exact, schedule, archive, action_windows, splits=splits)
                observed = datetime.now(timezone.utc)
                windows = {listing: _contiguous_same_feed(archive.get(listing, {}), schedule) for listing in exact}
            # A recent, verified interval can prove a rule failure when older action evidence is missing.
            for size in short_windows:
                recent = {key: (rows[-size][0], rows[-1][0]) for key, rows in windows.items()
                          if key not in action_windows and len(rows) >= size}
                recovered = await market_archive.read_action_windows(db, exact, recent, observed, combine=True)
                for key in recovered:
                    windows[key] = windows[key][-size:]
                action_windows.update(recovered)
            if decision_window:
                # A short verified close window can still be used for chart
                # review and pricing when older action evidence is missing.
                for size in (22, 1):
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
            if gap_details is not None:
                raw_rows = archive.get(listing, {})
                gap_details[listing] = {
                    "required_sessions": required_sessions, "calendar_sessions": len(schedule),
                    "contiguous_sessions": len(rows),
                    "missing_sessions": sorted(schedule.keys() - raw_rows.keys()),
                    "missing_volume_sessions": sorted(day for day, row in raw_rows.items()
                                                      if row.get("volume") is None or row.get("volume") == 0),
                    "session_start": next(iter(schedule)), "session_end": next(reversed(schedule)),
                    "identity": exact[listing],
                }
            if allowed_feeds is not None and rows and rows[-1][1].get("feed") not in allowed_feeds:
                continue
            if gaps is not None:
                if len(rows) < required_sessions:
                    gaps[listing] = "bars"
                    if len(rows) < minimum or listing not in action_windows:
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
            receipts = []
            action_sources = actions.get("sources", []) if market == "india" else ()
            if market == "india" and gaps is not None and raw[-1].get("basis") == "venue-raw":
                demerger = india_chart_actions.demerger_price_receipt(listing, exact[listing], days, basis, decision)
                rights = india_tight_base_identity.rights_price_receipt(listing, exact[listing], basis, rows)
                receipts = [receipt for receipt in (demerger, rights) if receipt]
                if receipts:
                    action_sources = list(dict.fromkeys([*action_sources, *(url for receipt in receipts
                                                                            for url in receipt["sources"])]))
            factors = {receipt["session"]: receipt["price_factor"] for receipt in receipts}
            prices, faults = technical_v3.normalise(raw, days, basis, decision.isoformat(), price_factors=factors)
            session, last = rows[-1]
            if gap_details is not None:
                gap_details[listing]["normalized_sessions"] = len(prices)
                gap_details[listing]["normalization_missing_sessions"] = sorted(set(days) - prices.keys())
                gap_details[listing].update(basis=last.get("basis"), feed=last.get("feed"))
                reason_map = {"Corporate action price basis unresolved": "corporate_action_basis_unresolved",
                              "Invalid OHLC": "invalid_ohlc",
                              "Conflicting daily observations": "conflicting_daily_observations"}
                if faults:
                    gap_details[listing]["normalization_faults"] = dict(Counter(
                        reason_map.get(reason, "invalid_normalization_input") for reason in faults.values()))
                if market == "india" and faults:
                    action_receipts = []
                    for action in basis:
                        if action.get("multiplier") is not None or action["date"] in factors:
                            continue
                        kind = str(action.get("kind", "")).lower()
                        action_kind = ("rights" if "rights" in kind else "demerger" if "demerger" in kind
                                       else "merger" if "merger" in kind else "other")
                        action_receipts.append({"session": action.get("date"), "reason": "corporate_action_basis_unresolved",
                                                "action_kind": action_kind})
                    gap_details[listing]["action_receipts"] = action_receipts
                    gap_details[listing]["action_sources"] = [{"url": url} for url in action_sources]
                if receipts:
                    gap_details[listing].setdefault("action_receipts", []).extend(receipts)
                    gap_details[listing]["action_sources"] = [{"url": url} for url in action_sources]
                if split := splits.get(listing):
                    for step in split.steps():
                        if step.effective in schedule:
                            gap_details[listing].setdefault("action_receipts", []).append({
                                "session": step.effective, "reason": "verified_isin_transition", "action_kind": "split",
                                "previous_isin": step.previous_isin, "isin": step.new_isin, "multiplier": step.multiplier,
                            })
                    gap_details[listing]["action_sources"] = [{"url": url} for url in action_sources]
            if session not in prices or prices[session][4] == 0:
                if gaps is not None and len(rows) >= required_sessions:
                    gaps[listing] = "basis_or_volume"
                continue
            adjusted = []
            for day in reversed(days):
                if day not in prices:
                    break
                adjusted.append((day, prices[day]))
            result[listing] = {"bars": adjusted[::-1], "source": last["url"], "session": session,
                               "decision_at": last["as_of"], "known_at": observed.isoformat(),
                               "received_at": last["received_at"]}
            if decision_window:
                result[listing].update(basis=last["basis"], feed=last.get("feed"), session_times=schedule)
            if market == "india" and gaps is not None:
                result[listing]["action_sources"] = action_sources
                if receipts:
                    result[listing]["action_receipts"] = receipts
                if sources := sorted({bar["url"] for bar in raw if bar.get("provider_verified")}):
                    result[listing]["history_sources"] = sources
        if market == "india" and price_rejections is not None:
            incomplete = {key: isin for key, isin in exact.items()
                          if len(result.get(key, {}).get("bars", ())) < required_sessions}
            price_rejections.update(await _verified_price_rejections(
                db, incomplete, archive, schedule, decision, observed, setup,
            ))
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


async def india_tight_base_assessment(db, resolutions, captured_at, *, recover=False, allow_network=True,
                                      directory_unavailable=False, owner=None, setup=None, recovery=None, priority=None,
                                      resolved_receipts=None):
    from app.domains.bottom_fishing.archive_readiness import archive_scope
    from .research import INDIA

    state = recovery if recovery is not None else ChartRecovery()
    identities = {}
    excluded = 0
    for security, _, _ in resolutions:
        listing, isin = india_listing(security), (security or {}).get("isin")
        if listing and market_archive.identity_matches("india", listing, isin):
            identities[listing] = isin
        else:
            excluded += 1
    gaps, archive_check, private_report, private_failures, gap_details = {}, {}, {}, {}, {}
    short_windows = ()
    if recover:
        if setup in (None, TIGHT_BASE):
            short_windows = (TIGHT_BASE_SESSIONS, TIGHT_BASE_WIDTH_SESSIONS)
        else:
            short_windows = (SHORT_REJECTION_SESSIONS[setup],)
    if identities.keys() - state.decisions.keys():
        known_at = datetime.now(timezone.utc) if recover else captured_at
        schedules, manifest, _, _ = await archive_scope(db, captured_at.astimezone(INDIA).date(),
                                                        min(known_at, captured_at), None, None, CHANNEL_HISTORY_SESSIONS)

        async def read(candidates, observed, private=None, use_cached=False):
            cache_args = {"cached_owner": owner, "cached_report": private_report} if use_cached else {}
            price_rejections = {} if recover and setup in (TREND_PULLBACK, TIGHT_BASE) else None
            windows = await archived_windows(db, "india", candidates, captured_at, observed, schedules=schedules,
                                             gaps=gaps, gap_details=gap_details if recover else None,
                                             short_windows=short_windows, private=private,
                                             price_rejections=price_rejections, setup=setup, **cache_args)
            state.record_windows(windows, setup, recover=recover)
            for listing, evidence in (price_rejections or {}).items():
                state.decisions.setdefault(listing, evidence)
            return {key: isin for key, isin in candidates.items() if key not in state.decisions}

        # Evaluate every pending listing against saved evidence before choosing which can use network calls.
        missing = await read({key: isin for key, isin in identities.items() if key not in state.decisions}, known_at,
                             use_cached=recover and owner is not None)
        if recover and allow_network and missing:
            from .india_tight_base_archive import index_action_history, repair_india_tight_base_archive

            master = (manifest.payload.get("instruments") or {}) if manifest else {}
            if await index_action_history(db, missing, schedules, master, known_at):
                missing = await read(missing, known_at)
            if missing:
                batch = state.next_batch(missing, priority or {})
                archive_check = await repair_india_tight_base_archive(db, batch, schedules, master, known_at)
                for key in archive_check.pop("history_ineligible", ()):
                    state.decisions[key] = {"too_new": True}
                for receipt in archive_check.get("listing_date_receipts", ()):
                    gap_details.setdefault(receipt["listing"], {}).update(
                        listing_date=receipt["listing_date"], listing_sources=receipt["listing_sources"])
                observed = datetime.now(timezone.utc)
                if archive_check.get("actions") == "NSE ledger received":
                    # The official response covers the market. Share it with the other pending listings now.
                    await index_action_history(db, missing, schedules, master, observed)
                    await read(missing, observed)
                    batch = {key: isin for key, isin in batch.items() if key not in state.decisions}
                else:
                    batch = await read({key: isin for key, isin in batch.items() if key not in state.decisions}, observed)
                if batch:
                    from .india_tight_base_upstox import private_recovery

                    try:
                        async with private_recovery(owner) as private:
                            if private:
                                await read(batch, datetime.now(timezone.utc), private)
                                private_report.update(private.stats, private_requests=private.calls)
                                private_failures.update(private.failures)
                                if private.stop:
                                    private_report["private_stop"] = private.stop
                            elif owner is not None and any(key in gaps for key in batch):
                                private_report["private_stop"] = "connection"
                    except (RedisError, RuntimeError):
                        log.warning("India private Tight Base evidence unavailable", exc_info=True)
    eligible, coverage, unresolved = state.coverage(identities, excluded, setup)
    if setup:
        coverage["setup_policy"] = SETUP_POLICY
    if recovery is None:
        coverage.pop("recovery_batch", None)
    if directory_unavailable:
        coverage["directory_unavailable"] = True
    if recover and unresolved:
        reasons = {listing: gaps.get(listing, "basis_or_volume") for listing in unresolved}
        coverage["gaps"] = dict(Counter(reasons.values()))
        coverage["unverified_listings"] = [
            {"listing": listing, "reason": reasons[listing], **gap_details.get(listing, {}),
             **({"provider_issue": private_failures[listing]} if listing in private_failures else {})}
            for listing in sorted(unresolved)
        ]
    if recover and resolved_receipts is not None:
        # Retain actual newly evaluated, resolved listing outcomes separately
        # from incomplete history. No historical/replayed reasons are invented.
        for listing in sorted(gap_details.keys() - unresolved):
            decision = state.decisions.get(listing)
            if decision is None:
                continue
            detail = gap_details[listing]
            status = ("chart_qualified" if "chart" in decision else
                      "history_ineligible" if decision.get("too_new") else
                      "short_window_rejected" if decision.get("short_rejection") else "rule_rejected")
            resolved_receipts.append({
                "listing": listing, "status": status, "reason_codes": decision.get("reasons", []),
                **{key: detail[key] for key in ("identity", "required_sessions", "contiguous_sessions",
                                               "normalized_sessions", "session_start", "session_end",
                                               "action_receipts", "action_sources", "listing_date",
                                               "listing_sources") if key in detail},
                **{key: decision[key] for key in ("rejection_session_start", "rejection_session_end",
                                                 "pullback_depth_floor_pct", "tight_base_width_floor_pct",
                                                 "action_sources") if key in decision},
            })
    if private_report or (unresolved and archive_check):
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
