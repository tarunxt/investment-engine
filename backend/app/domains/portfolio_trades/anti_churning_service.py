"""Owner-scoped review evidence for a saved OG final.

Read only: no broker requests, no AI calls, no changes to historical evidence.
The published final and actual ledger are the sources of truth. The chart
archive is refreshed by its existing ingestion workflow, not by opening a basket.
"""
from bisect import bisect_right
from collections import defaultdict
from dataclasses import replace
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from sqlalchemy import select

from app.domains.scorecards import storage, threat_lineage, market_archive
from app.domains.scorecards.og_advice_sources import manifest_identity
from app.domains.scorecards.technical_sources import session_calendar, read_verified_calendar_events
from app.domains.scorecards.us_market_sessions import session_schedule
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot

from .anti_churning import POLICY_VERSION, completed_after, evaluate, open_lots, replacement_review, score, score_signature
from .anti_churning_settings import PolicyValues, read_settings
from .exit_evidence import chart_checks, chart_windows, persistence_evidence
from .imports import MARKET_TIME
from .models import PortfolioTrade
from app.domains.scorecards.us_market import sessions as us_sessions
from .provenance import utc
from .reconciliation import _holdings, last_reconciliation, newer_executions
from .refined_exits import VERSION as REFINED_VERSION, refined_exit
from .schemas import HoldingListing
from .service import read_history

ZERO = Decimal(0)
Stage, Workflow = storage.Stage, storage.Workflow
CALIBRATION_THRESHOLDS = (5, 10, 15, 20)


def schedule_for(market, now, calendar_events=(), venue="NSE", sessions=80):
    if market == "india":
        # This function intentionally declines a year with no verified calendar.
        return {date.fromisoformat(d): datetime.fromisoformat(t)
                for d, t in session_calendar(now, venue, list(calendar_events), sessions=sessions).items()}
    local = now.astimezone(MARKET_TIME[market])
    return dict((day, close) for day, close in session_schedule(local.date(), 120) if close <= local)


async def verified_schedule_for(market, now, db=None):
    """Shared admission/read path; India uses the stored published year events."""
    events = await read_verified_calendar_events(now, db=db) if market == "india" else []
    return schedule_for(market, now, events)


def forward_sessions(market, now, events, venue="NSE"):
    """Future recheck dates are projections only, limited to covered years."""
    local = now.astimezone(MARKET_TIME[market])
    horizon = local.date() + timedelta(days=40)
    if market == "india":
        # Stop before the first year for which there is no saved publication.
        years = {date.fromisoformat(event["date"]).year for event in events} | {2026}
        if local.year not in years:
            return []
        if horizon.year not in years:
            horizon = date(local.year, 12, 31)
        end = datetime.combine(horizon, datetime.max.time(), MARKET_TIME[market])
        projected = schedule_for(market, end, events, venue, sessions=60)
        return [day for day, close in projected.items() if close > local]
    return [day for day, close in session_schedule(horizon, 40) if close > local]


def projected_expiry(remaining, future):
    """After-close expiry, not permission to place a trade."""
    return future[remaining - 1].isoformat() if remaining and 0 < remaining <= len(future) else None


def final_rows(result, methods=None):
    """Attach a comparison fingerprint only to the evidence used in this saved final."""
    methods = methods or {}
    rows = {}
    duplicate = set()
    for row in (result or {}).get("rows", []):
        if not isinstance(row, dict):
            continue
        key = row.get("listing")
        if not isinstance(key, str) or ":" not in key:
            continue
        if key in rows:
            duplicate.add(key)
        row = dict(row)
        if row.get("aggregation") == "scorecard-mean-v1":
            cards = {card for card, value in (row.get("scores") or {}).items() if score(value) is not None}
            if cards and cards <= methods.keys():
                row["formula_version"] = json.dumps({card: methods[card] for card in sorted(cards)}, sort_keys=True)
        rows[key] = row
    return {key: row for key, row in rows.items() if key not in duplicate}


def method_fingerprints(db, owner, portfolio, results):
    ids = {i for result in results if isinstance(result, dict) for i in (result.get("attempts") or {}).values()
           if isinstance(i, int)}
    if not ids:
        return {}
    methods = {}
    for item in db.execute(select(Stage.id, Stage.summary_json).join(Workflow).where(
            Workflow.user_id == owner, Workflow.portfolio == portfolio, storage.of_kind("attempt"), Stage.id.in_(ids))):
        data = item[1] or {}
        output = data.get("result") or {}
        # Explicit version fields and frozen scoring settings; do not infer an absent method.
        keys = ("method", "formula_version", "scoring_version", "assessment_version", "threat_protocol",
                "stage4_method", "rubric_version", "rebalance_version", "bottom_version", "shared_method_version")
        versions = {key: output[key] for key in keys if output.get(key) is not None}
        if versions:
            methods[item.id] = {**versions, "weights": output.get("weights"), "factors": output.get("factors")}
    return methods


def with_methods(result, methods):
    return final_rows(result, {card: methods[i] for card, i in (result.get("attempts") or {}).items() if i in methods})


def saved_finals(db, owner, portfolio, predicate):
    return db.execute(select(Stage.id, Stage.created_at, Stage.summary_json["result"], Workflow.sequence)
        .join(Workflow).where(Workflow.user_id == owner, Workflow.portfolio == portfolio,
          storage.of_kind("final"), Stage.status == "completed", predicate)
        .order_by(Stage.created_at, Stage.id)).all()


def completed_session_scores(db, owner, portfolio, now, schedule, purchase_finals, result):
    """The latest comparable row per holding and close survives a later partial final."""
    history = []
    zone = MARKET_TIME["india" if portfolio == "india" else "us"]
    trading_days = sorted(schedule)
    if schedule:
        first = trading_days[-10:][0]  # Maximum configurable confirmation window.
        start = datetime.combine(first, datetime.min.time(), tzinfo=zone).astimezone(timezone.utc)
        history = [
            entry
            for entry in saved_finals(db, owner, portfolio, Stage.created_at >= start.replace(tzinfo=None))
            if utc(entry.created_at) <= now
        ]
    methods = method_fingerprints(
        db, owner, portfolio, [result, *(r[2] for r in purchase_finals), *(r[2] for r in history)],
    )
    current = with_methods(result, methods)
    signatures = {key: score_signature(row) for key, row in current.items()}
    revision_ids = {entry[2]["revision_id"] for entry in history + purchase_finals
                    if type((entry[2] or {}).get("revision_id")) is int}
    cutoffs = dict(db.execute(select(Stage.id, Stage.summary_json["manifest"]["as_of"].as_string())
        .join(Workflow).where(Workflow.user_id == owner, Workflow.portfolio == portfolio,
                             storage.of_kind("revision"), Stage.id.in_(revision_ids))).all()) if revision_ids else {}
    daily, seen = {}, defaultdict(set)
    closes = [schedule[day] for day in trading_days]
    for entry in history:
        source = entry[2] or {}
        stamp = utc(entry.created_at)
        if type(source.get("revision_id")) is int:
            cutoff = threat_lineage.cutoff(cutoffs.get(source["revision_id"]))
            if not cutoff or cutoff > stamp:
                continue
            # Assign an observation to its actual completed input session.
            # An early morning rerun can update yesterday, never add another day.
            index = bisect_right(closes, cutoff) - 1
            if index < 0 or stamp - cutoff > timedelta(days=5):
                continue
            day = trading_days[index]
        else:
            day = stamp.astimezone(zone).date()
            if day not in schedule or schedule[day] > stamp:
                continue
            cutoff = stamp
        day_rows = daily.setdefault(day, {})
        for key, observation in with_methods(source, methods).items():
            if key not in signatures:
                continue
            seen[day].add(key)
            if signatures[key] and score_signature(observation) == signatures[key] and score(observation.get("final")) is not None:
                day_rows[key] = {**observation, "evidence_final_id": entry.id, "evidence_cutoff": cutoff}
    purchase_times = {
        r.id: min(utc(r.created_at), threat_lineage.cutoff(cutoffs.get(r[2].get("revision_id"))) or utc(r.created_at))
        for r in purchase_finals if isinstance(r[2], dict)
    }
    return current, {r.id: with_methods(r[2], methods) for r in purchase_finals}, daily, seen, purchase_times


def india_execution_lineage(rows, holdings, manifest):
    """Resolve a canonical score only against an explicit frozen venue alias + broker ISIN.

    Never infer identities from equal ticker text. A split holding or conflicting
    research row stays separately reviewable; cross-venue price and trade
    eligibility are not inherited from the research listing.
    """
    records = defaultdict(list)
    for stock in (manifest or {}).get("stocks", ()):
        if isinstance(stock, dict) and market_archive.identity_matches("india", stock.get("listing"), stock.get("isin")):
            records[stock["isin"]].append(stock)
    exact = {stock["listing"]: isin for isin, stocks in records.items() if len(stocks) == 1 for stock in stocks}
    aliases = (manifest or {}).get("listing_aliases") or {}
    if not isinstance(aliases, dict):
        aliases = {}
    projected = {}
    for hold in holdings:
        if not hold.isin or hold.listing in rows or sum(h.isin == hold.isin for h in holdings) != 1:
            continue
        stocks = records.get(hold.isin, ())
        if len(stocks) != 1:
            continue
        stock, = stocks
        source = stock["listing"]
        venues = stock.get("venue_listings") or ()
        if (source not in rows or not isinstance(venues, list) or source not in venues or hold.listing not in venues
                or aliases.get(hold.listing) != source
                or any(key != source and key in rows for key in venues)
                or rows[source].get("isin") not in (None, "", hold.isin)):
            continue
        projected[hold.listing] = source
        exact[hold.listing] = hold.isin
    return projected, exact


def project_scores(rows, projected):
    result = dict(rows)
    for execution, source in projected.items():
        if source in result:
            # Preserve the immutable signal, but do not reuse its trade
            # eligibility or price at another execution venue.
            result[execution] = {**result.pop(source), "listing": execution, "trade_eligible": False}
    return result


def context(db, owner, portfolio, result, now, schedule, manifest=None):
    market = "india" if portfolio == "india" else "us"
    model = ZerodhaPortfolioSnapshot if market == "india" else IndMoneyUsPortfolioSnapshot
    snap = db.scalar(select(model).where(model.user_id == owner)
                     .order_by(model.captured_at.desc(), model.id.desc()).limit(1))
    rows = final_rows(result)
    # Include every holding even if an incomplete final omitted it.
    holdings = _holdings(snap.holdings, market) if snap else []
    projected, exact_isins = india_execution_lineage(rows, holdings, manifest) if market == "india" else ({}, {})
    rows = project_scores(rows, projected)
    by_key = defaultdict(list)
    symbol_listings = defaultdict(list)
    for key, row in rows.items():
        symbol_listings[key.split(":", 1)[1]].append(key)
    for hold in holdings:
        if market == "india":
            key = hold.listing
        else:
            matches = symbol_listings[hold.symbol]
            if len(matches) != 1:
                # Show the broker symbol without inventing a research venue.
                key = "US:" + hold.symbol
            else:
                key = matches[0]
        by_key[key].append(hold)
    for key in by_key:
        if key not in rows:
            rows[key] = {"listing": key}
    # For a new India listing, a related ISIN already held on another venue is
    # not a new issuer or a fresh position. Never create duplicate exposure.
    isins = {h.isin for h in holdings if h.isin}
    ambiguous = {key for key, row in rows.items() if market == "india" and
                 (exact_isins.get(key) or row.get("isin")) in isins and key not in by_key}
    listing_inputs = []
    for key, row in rows.items():
        venue, symbol = key.split(":", 1)
        if venue not in ({"NSE","BSE"} if market == "india" else {"NASDAQ","NYSE","NYSEARCA","NYSEAMERICAN"}):
            continue
        held = by_key.get(key, [])
        # Only the exact listing or verified ISIN; don't pass user supplied aliases.
        isin = held[0].isin if len(held) == 1 and market == "india" else (
            exact_isins.get(key) if not held and market == "india" else None)
        if isin and exact_isins.get(key) not in (None, isin):
            ambiguous.add(key)
            isin = None
        if isin and sum(h.isin == isin for h in holdings) > 1:
            ambiguous.add(key)
            isin = None
        listing_inputs.append(HoldingListing(symbol=symbol, exchange=venue, isin=isin))
    fills = read_history(db, owner, portfolio, listing_inputs, utc(snap.captured_at) if snap and market == "india" else now) if listing_inputs else {}
    old_ids = {f.purchase_workflow_final_id for items in fills.values() for f in items if f.purchase_workflow_final_id}
    old_finals = saved_finals(db, owner, portfolio, Stage.id.in_(old_ids)) if old_ids else []
    current, previous, daily, daily_seen, purchase_times = completed_session_scores(
        db, owner, portfolio, now, schedule, old_finals, result,
    )
    rows.update(project_scores(current, projected))
    rec = last_reconciliation(db, owner, market)
    if not snap:
        stale_reason = "No broker holdings snapshot available"
    elif not schedule:
        stale_reason = "Verified market session calendar unavailable"
    elif not snap.market_session_date:
        stale_reason = "Holdings snapshot has no verified market session; refresh or confirm the source session"
    elif snap.market_session_date < max(schedule):
        stale_reason = f"Holdings snapshot session {snap.market_session_date} precedes latest completed session {max(schedule)}"
    elif newer_executions(db, owner, market, utc(snap.captured_at)):
        stale_reason = "Broker executions exist after the holdings snapshot; refresh holdings"
    else:
        stale_reason = None
    if not rec:
        pending_reason = "Broker trade reconciliation unavailable"
    elif not snap or rec.snapshot_id != snap.id or rec.snapshot_at is None or utc(rec.snapshot_at) != utc(snap.captured_at):
        pending_reason = "Broker trade reconciliation does not match the current holdings snapshot"
    else:
        pending_reason = None
    issues = {i.listing: i.reason for i in rec.issues} if rec else {}
    total, cash = None, None
    if snap:
        total = snap.holdings_market_value if market == "india" else snap.current_value
        cash = snap.available_margin if market == "india" else snap.wallet_balance
    def money(v):
        try:
            d = Decimal(str(v))
            return d if d.is_finite() and d >= ZERO else None
        except Exception:
            return None
    cash, total = money(cash), money(total)
    assets = total + cash if total is not None and cash is not None else None
    local_zone = MARKET_TIME[market]
    week_start = now.astimezone(local_zone).date()
    week_start -= timedelta(days=week_start.weekday())
    sales = db.execute(select(PortfolioTrade.quantity, PortfolioTrade.price).where(
        PortfolioTrade.user_id == owner, PortfolioTrade.market == market, PortfolioTrade.side == "SELL",
        PortfolioTrade.trade_date >= week_start, PortfolioTrade.trade_date <= now.astimezone(local_zone).date())).all()
    weekly_sold = sum((quantity * price for quantity, price in sales), ZERO)
    return dict(weekly_sold=weekly_sold, rows=rows, snap=snap, holdings=holdings, by_key=by_key, fills=fills, daily=daily,
                daily_seen=daily_seen, purchase_final_times=purchase_times,
                previous=previous, stale=bool(stale_reason), pending=bool(pending_reason),
                stale_reason=stale_reason, pending_reason=pending_reason, issues=issues, ambiguous=ambiguous,
                cash=cash, assets=assets, projected=projected)


def threat_status(row, final_result, now, schedule, assessment):
    source = final_result.get("threats") or {}
    evidence = row.get("threats") or {}
    try:
        stamp = datetime.fromisoformat(source["assessment_as_of"])
        fresh = bool(schedule and stamp.tzinfo and max(schedule.values()) <= stamp <= now
                     and evidence.get("assessment_freshness") == "current")
    except (KeyError, ValueError, TypeError):
        fresh = False
    if not fresh:
        return "Inconclusive — fresh verified threat assessment unavailable"
    if not assessment:
        return "Inconclusive — saved source assessment unavailable"
    accepted = [event for event in assessment.get("evidence", ()) if event.get("Disposition") == "Accepted"
                and event.get("Source") and event.get("As of")]
    if evidence.get("severe") and any(str(event.get("Impact")) == "5" for event in accepted):
        return "Verified major threat"
    if any(str(event.get("Scenario", "")).lower() not in ("clear", "") for event in accepted):
        return "Inconclusive — verified adverse evidence needs review"
    return ("No verified material threat" if evidence.get("assessment_status") == "Complete"
            and evidence.get("verified_categories") == 8 and len(accepted) >= 8
            else "Inconclusive — incomplete threat categories")


async def review(db, owner, portfolio, final_id, *, now=None, policy=None, max_stocks=25, calibration=False, include_replay=True):
    now = now or datetime.now(timezone.utc)
    policy_revision = None
    if policy is None:
        saved = await read_settings(db, owner, portfolio)
        policy_revision = saved["revision"]
        policy = PolicyValues.model_validate(saved["values"]).to_policy()
    policy_settings = PolicyValues.from_policy(policy).model_dump()
    market = "india" if portfolio == "india" else "us"
    final = await storage.lookup(db, owner, portfolio, "final", final_id)
    if final and isinstance(final.result_json, dict) and final.result_json.get("analysis_only"):
        from app.domains.scorecards.degraded_stage2_policy import BLOCKER

        raise ValueError(BLOCKER)
    if final is None or final.row.status != "completed" or not isinstance(final.result_json, dict):
        raise ValueError("Saved final unavailable for this portfolio")
    result = final.result_json
    revision = await storage.lookup(db, owner, portfolio, "revision", result["revision_id"])
    if revision is None or revision.manifest.get("strategy") != "og":
        raise ValueError("Anti-churning review requires a saved OG workflow")
    latest = await storage.latest_final(db, owner, portfolio)
    calendar_events = await read_verified_calendar_events(now, db=db, sessions=400) if market == "india" else []
    schedule = schedule_for(market, now, calendar_events)
    data = await db.run_sync(context, owner, portfolio, result, now, schedule, revision.manifest)
    identities = {stock["listing"]: manifest_identity(stock, market)
                  for stock in revision.manifest.get("stocks", [])}
    # Chart evidence must use the execution venue; only the immutable score
    # and explicitly bound threat lineage use the canonical research listing.
    for execution, source_key in data["projected"].items():
        identities[execution] = identities.get(source_key)
    schedules = ({venue: session_calendar(now, venue, calendar_events, sessions=180) for venue in ("NSE", "BSE")}
                 if market == "india" else {"us": us_sessions(now, 180)})
    held_lots = {key: open_lots(data["fills"].get(key, [])) for key in data["by_key"]}
    windows = await chart_windows(db, market, identities, now, schedules, calendar_events, data,
                                  {key: lots for key, (lots, error) in held_lots.items() if not error})
    source = result.get("threats") or {}
    assessment_doc = (await storage.lookup(db, owner, portfolio, "attempt", source["assessment_output_id"])
                      if isinstance(source.get("assessment_output_id"), int) else None)
    # A same-revision Threats attempt can finish after the saved final. It is
    # reviewed independently without rewriting the score or historical receipt.
    latest_assessment = await threat_lineage.latest_assessment(
        db, workflow_id=final.row.workflow_id, revision_id=revision.id)
    if latest_assessment and threat_lineage.final_source(latest_assessment, revision, final.row.workflow_id):
        assessment_doc = latest_assessment
        # Decorate projected rows through their frozen canonical source, never
        # through an invented BSE/NSE grade.
        risk_rows = {key: ({**row, "listing": data["projected"][key]} if key in data["projected"] else row)
                     for key, row in data["rows"].items()}
        result = {**result, "threats": threat_lineage.decorate(
            list(risk_rows.values()), assessment=assessment_doc, assessment_revision=revision,
            used=None, used_revision=None, revision_id=revision.id, as_of=revision.manifest.get("as_of"),
            assigned_weight=0, available_weight=0)}
        for key in data["projected"]:
            data["rows"][key]["threats"] = risk_rows[key]["threats"]
    grades = final_rows(assessment_doc.result_json) if assessment_doc and assessment_doc.data.get("card") == "threats" else {}
    rows, refined_rows = {}, {}
    shadows = {n: {} for n in CALIBRATION_THRESHOLDS if n != policy.protection_sessions} if calibration else {}
    shadow_policies = {n: replace(policy, protection_sessions=n) for n in shadows}
    ranked = sorted((key for key, row in data["rows"].items() if row.get("status") == "Complete" and score(row.get("final")) is not None),
                    key=lambda key: (-data["rows"][key]["final"], key))
    ranks = {key: i + 1 for i, key in enumerate(ranked)}
    challengers = {key: data["rows"][key] for key in ranked[:max_stocks] if not data["by_key"].get(key)}
    sessions = sorted(schedule)
    venue_schedules = ({venue: schedule_for(market, now, calendar_events, venue) for venue in ("NSE", "BSE")}
                       if market == "india" else {"us": schedule})
    future_by_venue = {venue: forward_sessions(market, now, calendar_events, venue) for venue in venue_schedules}
    for key, row in data["rows"].items():
        venue = key.partition(":")[0] if market == "india" else "us"
        row_schedule = venue_schedules.get(venue, {})
        row_sessions = sorted(row_schedule)
        future = future_by_venue.get(venue, [])
        score_key = data["projected"].get(key, key)
        held = data["by_key"].get(key, [])
        position = sum((h.quantity or ZERO for h in held), ZERO)
        issue = None
        if latest is None or latest.id != final_id:
            issue = "Saved final is not the latest published final"
        elif data["stale_reason"] or data["pending_reason"] or None in data["issues"]:
            issue = data["stale_reason"] or data["pending_reason"] or "Broker trade reconciliation has an unresolved account-level issue"
        elif key.startswith("US:") or key in data["ambiguous"] or len(held) > 1:
            issue = "Holding identity or venue ambiguous"
        elif data["issues"].get(key) or any(h.quantity is None or h.average_price is None for h in held):
            issue = data["issues"].get(key) or "Holding quantity/cost unknown"
        elif market == "us" and data["issues"].get(key.split(":")[1]):
            issue = data["issues"][key.split(":")[1]]
        elif row.get("status") != "Complete" or score(row.get("final")) is None:
            issue = "Saved final score unavailable"
        fills = data["fills"].get(key, [])
        lots, fifo_error = held_lots.get(key, ([], None))
        if fifo_error:
            issue = issue or fifo_error
        delivery_netted = any(getattr(fill, "delivery_quantity", None) is not None for fill in fills)
        if position and len(held) == 1 and held[0].average_price is not None:
            cost = sum((Decimal(str(fill.price)) * units for fill, units in lots), ZERO)
            if abs(cost / position - held[0].average_price) > Decimal("0.005" if delivery_netted else "0.02"):
                issue = issue or "Open lot cost no longer agrees with broker snapshot"
        if abs(sum((q for _, q in lots), ZERO) - position) > (ZERO if market == "india" else Decimal("0.00000001")):
            issue = issue or "Open purchase lots disagree with holdings"
        chart_window = windows.get(key)
        if chart_window and (not row_sessions or chart_window.get("session") != row_sessions[-1].isoformat()):
            chart_window = None
        bars = chart_window["bars"] if chart_window else []
        first_id = lots[0][0].purchase_workflow_final_id if lots else None
        prior = data["previous"].get(first_id, {}).get(score_key, {})
        status, setup, thesis = chart_checks(row, chart_window, lots, prior, data["purchase_final_times"].get(first_id), market)
        sold = [f.trade_date for f in fills if f.side == "SELL"]
        age = completed_after(max(sold), row_sessions) if sold else None
        recent_sale = (None if age is None else age < policy.reentry_sessions) if sold else None
        if not sold and row_sessions:
            recent_sale = False
        inputs = dict(row=row, holding=position, lots=lots, data_issue=issue, sessions=row_sessions,
                            purchase_rows={i: r[score_key] for i, r in data["previous"].items() if score_key in r},
                            daily_rows={day: r[score_key] for day, r in data["daily"].items()
                                        if score_key in r and day in row_schedule
                                        and row_schedule[day] <= r[score_key]["evidence_cutoff"]},
                            threat=threat_status(row, result, now, row_schedule, grades.get(score_key)), chart=status,
                            rank=ranks.get(key), max_stocks=max_stocks, recent_sale=recent_sale)
        decision = evaluate(**inputs, policy=policy)
        decision["entry_setup"] = setup
        decision["thesis_evidence"] = thesis
        decision["persistence_evidence"] = persistence_evidence(
            row, lots, inputs["purchase_rows"], row_sessions, inputs["daily_rows"], data["daily_seen"], score_key, policy,
        )
        for lot in decision["fifo_lots"]:
            purchase_day = date.fromisoformat(lot["purchase_date"])
            # Today's still-open acquisition session must not count toward its own protection.
            lot["projected_expiry"] = projected_expiry(lot["remaining_sessions"], [d for d in future if d > purchase_day])
        decision["reentry_remaining_sessions"] = max(0, policy.reentry_sessions - age) if sold and age is not None else None
        decision["reentry_projected_expiry"] = projected_expiry(decision["reentry_remaining_sessions"],
            [d for d in future if not sold or d > max(sold)])
        decision["calendar_session"] = row_sessions[-1].isoformat() if row_sessions else None
        if score_key != key:
            decision["score_source_listing"] = score_key
            if not issue:
                decision["checks"]["data"] = f"Verified holdings and saved final · research {score_key}, execution {key}"
            # Never let an execution alias inherit a trade-authorizing score.
            if decision["decision"] in ("Trim", "Sell All", "Buy New", "Add more"):
                decision["decision"] = "Manual Review"
                decision["reason"] = "Cross-venue execution needs separate verified eligibility"
                decision["max_sell_quantity"] = "0"
            for side in ("entry_blockers", "exit_blockers"):
                decision[side].append({"code": "cross_venue", "reason": "Cross-venue execution needs separate verified eligibility"})
        if delivery_netted and not issue:
            decision["checks"]["data"] += " · Broker-corroborated delivery netting"
        decision["holding_quantity"] = str(position)
        decision["rank"] = ranks.get(key)
        decision["chart_source"] = chart_window.get("source") if chart_window else None
        decision["chart_session"] = chart_window.get("session") if chart_window else None
        decision["threat_output_id"] = assessment_doc.id if assessment_doc else None
        observed = [inputs["daily_rows"][day]["final"] for day in row_sessions[-5:] if day in inputs["daily_rows"]]
        decision["five_session_mean"] = sum(observed) / len(observed) if observed else None
        decision["five_session_count"] = len(observed)
        decision["reference_price"] = str(bars[-1][1][3]) if bars else None
        price = Decimal(decision["reference_price"] or "0")
        decision["max_buy_amount"] = str(max(ZERO, (data["assets"] or ZERO) * Decimal(".10") - price * position)) if price else "0"
        if key in ranks and position and challengers:
            decision["checks"]["replacement"] = replacement_review(row, challengers, policy)

        # No buy based on hypothetical sale proceeds. The existing basket also
        # applies live quote and broker funding checks.
        portfolio_blockers = []
        if not position and len(data["holdings"]) >= max_stocks:
            portfolio_blockers.append({"code": "capacity", "reason": "No new stock slot available"})
        if data["cash"] is None or not data["assets"] or data["cash"] <= data["assets"] * policy.cash_reserve_fraction:
            portfolio_blockers.append({"code": "cash", "reason": "Available cash does not exceed required reserve"})
        if not price or not data["assets"] or Decimal(decision["max_buy_amount"]) < data["assets"] * policy.weight_tolerance:
            portfolio_blockers.append({"code": "weight", "reason": "Verified price or meaningful position capacity unavailable"})
        decision["entry_blockers"].extend(portfolio_blockers)
        if portfolio_blockers:
            decision["checks"]["restrictions"] = " · ".join(item["reason"] for item in portfolio_blockers)
            if decision["decision"] in ("Buy New", "Add more"):
                decision["decision"] = "Watchlist"
                decision["reason"] = portfolio_blockers[0]["reason"]
        rows[key] = decision
        if position:
            settled = held[0].settled_quantity if len(held) == 1 else None
            alternative = refined_exit(decision, row, settled, data["assets"], policy)
            refined_rows[key] = {**alternative, "checks": dict(alternative["checks"]),
                                 "exit_blockers": list(alternative["exit_blockers"])}
        for n, shadow in shadows.items():
            # A holding-period change only affects disposals; entries and the
            # re-entry cooldown retain the current policy. Run the same exit
            # evaluator and the same account-level turnover allocation.
            alternative = evaluate(**inputs, policy=shadow_policies[n]) if position and score_key == key else decision
            shadow[key] = {
                **alternative, "rank": decision["rank"], "reference_price": decision["reference_price"],
                "holding_quantity": decision["holding_quantity"], "checks": dict(alternative["checks"]),
                "exit_blockers": list(alternative["exit_blockers"]),
            }
    budget = max(ZERO, (data["assets"] or ZERO) * policy.weekly_sell_fraction - data["weekly_sold"])
    apply_sale_budget(rows, market, budget, data["weekly_sold"], data["assets"])
    apply_sale_budget(refined_rows, market, budget, data["weekly_sold"], data["assets"])
    for shadow in shadows.values():
        apply_sale_budget(shadow, market, budget, data["weekly_sold"], data["assets"])
    replay = None
    if not calibration and include_replay:
        from .anti_churning_replay import read_replay
        replay = await db.run_sync(read_replay, owner, market, sessions, policy.protection_sessions)
    from .exit_replay import passed_replay
    qualification = (await db.run_sync(passed_replay, owner, portfolio, policy_revision or 0)
                     if policy_revision is not None and not calibration else None)
    enabled = bool(qualification) and not calibration
    refinement = {"version": REFINED_VERSION, "enabled": enabled, "qualified": bool(qualification),
                  "preview": {key: {**{name: row.get(name) for name in (
                      "decision", "reason", "max_sell_quantity", "exit_caution", "exit_path",
                  )}, "current_sell_quantity": (rows[key]["max_sell_quantity"]
                      if rows[key]["decision"] in ("Trim", "Sell All") else "0")} for key, row in refined_rows.items()}}
    return {"policy": REFINED_VERSION if enabled else POLICY_VERSION,
            "policy_revision": policy_revision, "policy_settings": policy_settings, "refinement": refinement,
            "final_id": final_id, "replay": replay, "weekly_sold": str(data["weekly_sold"]),
            "weekly_sell_budget": str(budget),
            "snapshot_id": data["snap"].id if data["snap"] else None,
            "snapshot_at": utc(data["snap"].captured_at).isoformat() if data["snap"] else None,
            "checked_at": now.isoformat(), "rows": {**rows, **refined_rows} if enabled else rows,
            "available_cash": str(data["cash"]) if data["cash"] is not None else None,
            "assets": str(data["assets"]) if data["assets"] is not None else None,
            "holding_count": len(data["holdings"]), "max_stocks": max_stocks,
            **({"shadow_rows": shadows, "refined_rows": refined_rows,
                "snapshot_issue": data["stale_reason"] or data["pending_reason"] or data["issues"].get(None)}
               if calibration else {})}


def apply_sale_budget(rows, market, starting_budget, weekly_sold, assets):
    # Allocate from verified actual weekly turnover, with identical priority
    # and conservative pricing for every policy.
    remaining = starting_budget
    if not starting_budget:
        for decision in rows.values():
            if Decimal(decision["holding_quantity"]) > ZERO:
                decision["exit_blockers"].append({"code": "turnover", "reason": "Weekly executed-sale budget exhausted"})
    for key in sorted(rows, key=lambda k: (rows[k]["rank"] or 100000, k), reverse=True):
        decision = rows[key]
        if decision["decision"] not in ("Trim", "Sell All"):
            continue
        price = Decimal(decision["reference_price"] or "0")
        max_qty = Decimal(decision["max_sell_quantity"])
        if price <= ZERO or assets is None:
            max_qty = ZERO
        else:
            max_qty = min(max_qty, remaining / (price * Decimal("1.01")))
        max_qty = max_qty.quantize(Decimal("1") if market == "india" else Decimal("0.00000001"), rounding="ROUND_DOWN")
        decision["max_sell_quantity"] = str(max_qty)
        if not max_qty:
            decision["decision"] = "Hold"
            decision["reason"] = "Weekly turnover budget exhausted or verified price unavailable"
            decision["exit_blockers"].append({"code": "turnover", "reason": decision["reason"]})
        elif max_qty < Decimal(decision["holding_quantity"]):
            decision["decision"] = "Trim"
            remaining -= max_qty * price * Decimal("1.01")
        else:
            remaining -= max_qty * price * Decimal("1.01")
        decision["checks"]["restrictions"] = f"Executed weekly sales: {weekly_sold:.2f}; allocated quantity: {max_qty}"


def validate_plan(review_result, orders):
    """Reject orders outside the current owner-scoped guarded plan.

    Uses actual ledger turnover and existing cash, never client-projected sell
    proceeds. Reference prices come from completed, verified market observations.
    The execution venue still independently validates funding and order prices.
    """
    from decimal import InvalidOperation
    assets = Decimal(review_result["assets"] or "0")
    cash = Decimal(review_result["available_cash"] or "0")
    budget = Decimal(review_result["weekly_sell_budget"])
    policy = PolicyValues.model_validate(review_result.get("policy_settings") or {}).to_policy()
    reserve = assets * policy.cash_reserve_fraction
    remaining = max(ZERO, cash - reserve)
    capacity = max(0, review_result["max_stocks"] - review_result["holding_count"])
    seen = set()
    for order in orders:
        key, side, quantity, amount = order
        if key in seen:
            raise ValueError(f"{key}: duplicate listing in anti-churning plan")
        seen.add(key)
        item = review_result["rows"].get(key)
        if not item:
            raise ValueError(f"{key}: anti-churning review missing")
        try:
            qty = Decimal(str(quantity)) if quantity is not None else ZERO
            value = Decimal(str(amount)) if amount is not None else ZERO
            price = Decimal(item["reference_price"] or "0")
        except (InvalidOperation, TypeError):
            raise ValueError(f"{key}: invalid trade size") from None
        if not all(v.is_finite() and v >= ZERO for v in (qty, value, price)) or price <= ZERO:
            raise ValueError(f"{key}: verified reference price and finite trade size required")
        if side == "SELL":
            if item["decision"] not in ("Sell All", "Trim") or not ZERO < qty <= Decimal(item["max_sell_quantity"]):
                raise ValueError(f"{key}: anti-churning sale blocked — {item['reason']}")
            cost = max(value, qty * price) * Decimal("1.01")
            if cost > budget:
                raise ValueError(f"{key}: weekly executed-sales budget exceeded")
            budget -= cost
        elif side == "BUY":
            if item["decision"] not in ("Buy New", "Add more"):
                raise ValueError(f"{key}: anti-churning buy blocked — {item['reason']}")
            cost = max(value, qty * price) * Decimal("1.01")
            if (not ZERO < cost <= remaining or cost > Decimal(item["max_buy_amount"])
                    or cost < assets * policy.weight_tolerance):
                raise ValueError(f"{key}: cash reserve, minimum meaningful adjustment or issuer-weight cap would be violated")
            remaining -= cost
            if item["decision"] == "Buy New":
                capacity -= 1
                if capacity < 0:
                    raise ValueError(f"{key}: portfolio stock-cap exceeded")
        else:
            raise ValueError(f"{key}: invalid order side")


async def guard_saved_final(db, owner, portfolio, final_id, orders):
    # Standalone manual orders and the separate Swing workflows remain unchanged.
    if final_id is None:
        return None
    final = await storage.lookup(db, owner, portfolio, "final", final_id)
    if not final or not isinstance(final.result_json, dict):
        raise ValueError("Saved final unavailable for this portfolio")
    if final.result_json.get("analysis_only"):
        from app.domains.scorecards.degraded_stage2_policy import BLOCKER

        raise ValueError(BLOCKER)
    if not any(row.get("aggregation") == "scorecard-mean-v1" for row in final.result_json.get("rows", ())):
        return None
    revision = await storage.lookup(db, owner, portfolio, "revision", final.result_json["revision_id"])
    if not revision or revision.manifest.get("strategy") != "og":
        return None
    # Serialize against owner policy edits until the guarded approval commits.
    from .basket_receipts import _lock_owner
    await db.run_sync(_lock_owner, owner)
    reviewed = await review(db, owner, portfolio, final_id)
    validate_plan(reviewed, orders)
    return reviewed
