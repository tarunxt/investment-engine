"""Completed-session chart and score evidence for OG basket exits."""
from datetime import date
from math import isfinite

from app.domains.scorecards.og_advice_sources import archived_windows
from app.domains.scorecards.og_chart_advice import CHANNEL_HISTORY_SESSIONS, chart_summary
from app.domains.scorecards.og_setup_gate import SCANS, chart_gate
from app.domains.scorecards.technical_sources import session_calendar
from app.domains.scorecards.threat_lineage import cutoff
from app.domains.scorecards.us_market import sessions as us_sessions

from .anti_churning import score, score_signature
from .imports import MARKET_TIME

INVALIDATED = "Original thesis invalidated"
NO_CHART = "Verified completed-session chart unavailable"


def setup_tags(row):
    return {tag.partition(":")[0] for tag in (row.get("screener_runs") or ()) if isinstance(tag, str)}


def setup_support(row, bars):
    if len(bars) < CHANNEL_HISTORY_SESSIONS:
        return {}
    tags = setup_tags(row)
    supports = {}
    for scan in SCANS:
        if scan in tags:
            fit = chart_gate(scan, bars)
            if fit["status"] == "Fits":
                metrics = fit["metrics"]
                support = metrics.get("base_support") or metrics.get("cross_level") or metrics.get("pullback_low")
                if support:
                    supports[scan] = support
    return supports


def entry_setup(row, window):
    if not window:
        return None
    bars = window["bars"]
    supports = setup_support(row, bars)
    if not supports:
        return None
    return {"session": bars[-1][0], "close": bars[-1][1][3], "support": min(supports.values()),
            "setups": list(supports), "basis": window["basis"], "feed": window["feed"], "source": window["source"]}


def before_purchase(window, first, final_time, market):
    cutoff_day = final_time.astimezone(MARKET_TIME[market]).date() if final_time else first.trade_date
    return [bar for bar in window["bars"] if date.fromisoformat(bar[0]) < first.trade_date and
            (date.fromisoformat(bar[0]) < cutoff_day or date.fromisoformat(bar[0]) == cutoff_day and
             (close := cutoff(window["session_times"].get(bar[0]))) and close <= final_time)]


def original_support(row, window, first, final_time, market):
    """Use the linked entry anchor, or recover it from bars before the purchase."""
    if not window:
        return None, NO_CHART
    if frozen := getattr(first, "purchase_setup", None):
        basis = (window.get("basis"), window.get("feed"))
        if basis == (frozen.get("basis"), frozen.get("feed")):
            current = next((bar[3] for day, bar in window["bars"] if day == frozen.get("session")), None)
            anchor, support = frozen.get("close"), frozen.get("support")
            if current and all(type(value) in (int, float) and isfinite(value) and value > 0
                               for value in (anchor, support)):
                return support * current / anchor, "Frozen purchase setup, adjusted to the current chart basis"
    if not (setup_tags(row) & set(SCANS)):
        return None, "No verified original setup linked to the purchase"
    bars = before_purchase(window, first, final_time, market)
    if len(bars) < CHANNEL_HISTORY_SESSIONS:
        return None, f"Original setup needs {CHANNEL_HISTORY_SESSIONS} verified pre-purchase sessions; found {len(bars)}"
    supports = setup_support(row, bars)
    if not supports:
        return None, "The original setup could not be confirmed from the purchase chart"
    return min(supports.values()), "Original setup reconstructed from verified pre-purchase closes"


async def chart_windows(db, market, identities, now, schedules, calendar_events, data, lots_by_key):
    windows = await archived_windows(db, market, identities, now, now, schedules=schedules, decision_window=True)
    # Read a longer window only for held listings with a documented entry to
    # recover. Require the same recent close and corporate-action price basis.
    pending = {}
    for key, lots in lots_by_key.items():
        if not lots or not identities.get(key):
            continue
        first = lots[0][0]
        previous = data["previous"].get(first.purchase_workflow_final_id, {})
        prior = previous.get(data["projected"].get(key, key), {})
        if not getattr(first, "purchase_setup", None) and not (setup_tags(prior) & set(SCANS)):
            continue
        time = data["purchase_final_times"].get(first.purchase_workflow_final_id)
        window = windows.get(key)
        if not window or len(window["bars"]) < CHANNEL_HISTORY_SESSIONS:
            continue
        support, _ = original_support(prior, window, first, time, market)
        if support is None and len(before_purchase(window, first, time, market)) < CHANNEL_HISTORY_SESSIONS:
            pending[key] = identities[key]
    if pending:
        longer = ({"us": us_sessions(now, 400)} if market == "us" else
                  {venue: session_calendar(now, venue, calendar_events, sessions=400) for venue in ("NSE", "BSE")})
        recovered = await archived_windows(db, market, pending, now, now, schedules=longer, decision_window=True)
        for key, window in recovered.items():
            existing = windows.get(key)
            if not existing or (window["session"] == existing["session"] and len(window["bars"]) > len(existing["bars"])):
                windows[key] = window
    return windows


def chart_checks(row, window, lots, prior, final_time, market):
    bars = window["bars"] if window else []
    status = chart_summary(bars).get("exit_status", "Unverified")
    setup = entry_setup(row, window) if status in ("Allocation-led", "Review breakout") else None
    if setup:
        status = "Verified buy setup"
    thesis = None
    if lots:
        level, reason = original_support(prior, window, lots[0][0], final_time, market)
        thesis = {"status": "unverified", "reason": reason, "support": level}
        if level is not None and len(bars) >= 2:
            invalidated = all(bar[1][3] < level * .99 for bar in bars[-2:])
            thesis["status"] = "invalidated" if invalidated else "intact"
            thesis["closes"] = [{"session": day, "close": bar[3]} for day, bar in bars[-2:]]
            if invalidated:
                status = INVALIDATED
    return status, setup, thesis


def persistence_evidence(row, lots, purchase_rows, sessions, daily_rows, seen, score_key, policy):
    if not lots:
        return []
    first = lots[0][0]
    purchase = score(first.purchase_final_score)
    old = purchase_rows.get(first.purchase_workflow_final_id)
    signature = score_signature(row)
    comparable = old and signature and score_signature(old) == signature and score(old.get("final")) == purchase
    items = []
    for day in sessions[-policy.confirmation_sessions:]:
        observation = daily_rows.get(day, {})
        observed = score(observation.get("final"))
        if day <= first.trade_date:
            status = "before_purchase"
        elif not comparable or purchase is None:
            status = "purchase_score_unverified"
        elif observed is None:
            status = "incomparable" if score_key in seen.get(day, ()) else "missing"
        else:
            status = "confirmed" if purchase - observed >= policy.decline_points else "within_threshold"
        items.append({"session": day.isoformat(), "status": status, "purchase_score": purchase,
                      "score": observed, "final_id": observation.get("evidence_final_id")})
    return items
