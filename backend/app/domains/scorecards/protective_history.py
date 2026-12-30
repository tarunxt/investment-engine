"""Strict daily protection evidence, independent of shorter ordinary chart views.

Read only. Original decision-time receipts and later research observations use
different known-at boundaries. A complete 60-session suffix is sufficient;
missing older adjustment coverage must neither discard it nor trim it to 22.
"""
from datetime import date, datetime, time, timedelta

from app.domains.dashboard.market_sessions import NEW_YORK
from . import india_tight_base_identity, market_archive, technical_v3
from .og_advice_sources import _contiguous_same_feed, archive_schedule

MIN_SESSIONS = 60
HISTORY_SESSIONS = 80
VERSION = "protective-history-v2"


def _ending_window(choices, schedule, coherent_adjusted):
    return max((_contiguous_same_feed(rows, schedule, coherent_adjusted) for rows in choices),
               key=lambda rows: (len(rows), rows[-1][1]["received_at"] if rows else ""),
               default=[])


async def _previous_session_windows(db, market, exact, schedule, archive, windows):
    """Recover only the immediately preceding complete window for review."""
    if len(schedule) <= MIN_SESSIONS:
        return {}
    latest = next(reversed(schedule))
    previous_schedule = dict(schedule)
    previous_schedule.pop(latest)
    preceding = next(reversed(previous_schedule))
    missing = {}
    for listing, identity in exact.items():
        known_sessions = archive.get(listing, {})
        if not windows[listing] and latest not in known_sessions and preceding in known_sessions:
            missing[listing] = identity
    if not missing:
        return {}
    if market == "us":
        from .protective_history_us import read_captures

        # Exclude adjusted vintages created on the missing session's date.
        # That day's corporate actions can affect older adjusted prices.
        prior_boundary = datetime.combine(date.fromisoformat(latest), time.min, NEW_YORK)
        archived = await read_captures(db, missing, previous_schedule,
                                       prior_boundary - timedelta(microseconds=1))
    else:
        archived = {key: [archive.get(key, {})] for key in missing}
    result = {}
    for listing, choices in archived.items():
        rows = _ending_window(choices, previous_schedule, market == "us")
        if len(rows) >= MIN_SESSIONS:
            result[listing] = rows
    return result


async def read_history(db, market, identities, cutoff, known_at, *, schedules=None, us_witnesses=(),
                       previous_session_reference=False):
    decision, observed = map(market_archive.timestamp, (cutoff, known_at))
    if not decision or not observed or observed < decision:
        raise ValueError("Aware input cutoff and later observation boundary required")
    if schedules is None:
        events = None
        if market == "india":
            from .technical_sources import read_verified_calendar_events
            events = await read_verified_calendar_events(decision, db=db, known_at=observed,
                                                          sessions=HISTORY_SESSIONS, future_days=0, use_cache=False)
        venues = {key.partition(":")[0] for key in identities}
        schedules = {venue: archive_schedule(market, venue, decision, events) for venue in venues}
    diagnostics, observations = {}, {}
    # A US adjusted capture made after the decision may incorporate a later
    # split. The shared bar table has no after-cutoff split witness; do not
    # borrow that vintage even for a retrospectively recovered setup.
    archive_known = decision if market == "us" else observed
    for venue, schedule in schedules.items():
        exact = {key: identity for key, identity in identities.items()
                 if key.startswith(venue + ":") and market_archive.identity_matches(market, key, identity)}
        if not exact:
            continue
        splits = india_tight_base_identity.split_transitions(exact, schedule) if market == "india" else {}
        archive = (await india_tight_base_identity.read_bars(db, exact, schedule, observed, splits)
                   if market == "india" else await market_archive.read_bars(db, market, exact, schedule, archive_known))
        if market == "us":
            from .protective_history_us import read_captures, witnessed_captures
            captures = await read_captures(db, exact, schedule, archive_known)
            witnessed = await witnessed_captures(db, exact, schedule, decision, observed, us_witnesses)
            for key, histories in witnessed.items():
                captures.setdefault(key, []).extend(histories)
        else:
            captures = {}
        windows = {}
        for listing in exact:
            choices = (captures.get(listing) or [{}]) if market == "us" else [archive.get(listing, {})]
            # Newer short refreshes cannot fracture an already verified full
            # adjusted capture. Never stitch different split-adjusted vintages.
            windows[listing] = _ending_window(choices, schedule, market == "us")
        previous_windows = {}
        if previous_session_reference:
            previous_windows = await _previous_session_windows(db, market, exact, schedule, archive, windows)
            windows.update(previous_windows)
        actions = {}
        if market == "india":
            # Prefer the longest independently verified ending interval, while
            # retaining the unchanged minimum and exact final session.
            pending = {key for key, rows in windows.items() if len(rows) >= MIN_SESSIONS}
            for size in (None, MIN_SESSIONS):
                dates = {key: (windows[key][-(size or len(windows[key]))][0], windows[key][-1][0])
                         for key in pending}
                found = await market_archive.read_action_windows(db, exact, dates, observed, combine=True)
                for key, ledger in found.items():
                    actions[key] = splits[key].adjust_ledger(ledger) if key in splits else ledger
                    windows[key] = windows[key][-(size or len(windows[key])):]
                    pending.remove(key)
                if not pending:
                    break
        for listing, identity in exact.items():
            raw = archive.get(listing, {})
            rows = windows[listing]
            detail = {"policy": VERSION, "listing": listing, "identity": identity,
                      "currency": "INR" if market == "india" else "USD",
                      "input_cutoff": decision.isoformat(), "observed_at": observed.isoformat(),
                      "archive_known_at": archive_known.isoformat(),
                      "expected_sessions": len(schedule), "raw_count": len(raw),
                      "contiguous_count": len(rows), "accepted_count": 0,
                      "expected_end": next(reversed(schedule)) if schedule else None,
                      "missing_sessions": [day for day in schedule if day not in raw],
                      "reason": None}
            diagnostics[listing] = detail
            if len(schedule) < MIN_SESSIONS:
                detail["reason"] = "Verified venue calendar has fewer than 60 completed sessions"
            elif len(rows) < MIN_SESSIONS:
                detail["reason"] = (f"Only {len(rows)}/60 contiguous completed sessions at the saved cutoff; "
                                    "missing session, source basis or capture vintage")
            elif market == "india" and listing not in actions:
                detail["reason"] = "Corporate-action evidence does not cover any 60-session ending window"
            elif market == "us" and rows[-1][1].get("basis") != "provider-split-adjusted":
                detail["reason"] = "A coherent provider split-adjusted capture is required"
            if detail["reason"]:
                continue
            days, records = zip(*rows, strict=True)
            ledger = actions.get(listing, {})
            prices, faults = technical_v3.normalise(records, days, ledger.get("actions", []), decision.isoformat())
            adjusted = []
            for day in reversed(days):
                if day not in prices or prices[day][4] is None or prices[day][4] <= 0:
                    break
                adjusted.append((day, prices[day]))
            adjusted.reverse()
            detail.update(accepted_count=len(adjusted), normalization_faults=faults)
            if len(adjusted) < MIN_SESSIONS:
                detail["reason"] = f"Only {len(adjusted)}/60 verified adjusted OHLCV sessions; invalid price, volume or action basis"
                continue
            used = records[-len(adjusted):]
            latest_receipt = max(market_archive.timestamp(item["received_at"]) for item in used)
            if ledger.get("observed_at"):
                latest_receipt = max(latest_receipt, market_archive.timestamp(ledger["observed_at"]))
            if latest_receipt > observed:
                detail["reason"] = "Historical receipt is later than the observation boundary"
                continue
            detail.update(session_start=adjusted[0][0], session_end=adjusted[-1][0],
                          basis=used[-1]["basis"], feed=used[-1].get("feed"),
                          received_at=latest_receipt.isoformat(), action_sources=ledger.get("sources", []),
                          archive_revision=market_archive.version(list(used)))
            if listing in previous_windows:
                detail["previous_completed_session"] = True
            if market == "us" and latest_receipt > decision:
                detail.update(archive_known_at=observed.isoformat(), retrospective_only=True,
                              capture_policy="protective-history-capture-v1")
            observations[listing] = {
                "bars": adjusted, "source": used[-1]["url"], "session": adjusted[-1][0],
                "decision_at": schedule[adjusted[-1][0]], "known_at": observed.isoformat(),
                "received_at": latest_receipt.isoformat(), "basis": used[-1]["basis"],
                "feed": used[-1].get("feed"), "session_times": schedule,
                "action_sources": ledger.get("sources", []),
                "history_sources": sorted({used[0]["url"], used[-1]["url"]}),
                "archive_revision": detail["archive_revision"],
            }
    for listing, identity in identities.items():
        diagnostics.setdefault(listing, {"listing": listing, "identity": identity, "accepted_count": 0,
                                        "reason": "Exact listing identity unverified"})
    return observations, diagnostics
