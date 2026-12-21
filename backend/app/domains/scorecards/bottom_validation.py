"""Point-in-time review of published Bottom Fishing shadow decisions.

Evaluates owner-owned receipts and retained Technical price packets. No vendor
calls, writes, order simulation side effects, or promotion changes.
"""
import asyncio
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
import json
from math import isfinite
import re
from statistics import mean
from time import perf_counter
from zoneinfo import ZoneInfo

from sqlalchemy import JSON, case, cast, column, func, literal, select, true

from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing.strategy import WEIGHTS
from . import storage, technical_v3
from .technical_validation import interval
from .universe import utc

HORIZONS = (5, 10, 20, 40, 60)
BENCHMARK = {"india": "NSE:NIFTYBEES", "indmoney_us": "NYSEARCA:SPY"}
ZONE = {"india": ZoneInfo("Asia/Kolkata"), "indmoney_us": ZoneInfo("America/New_York")}
TECHNICAL_FACTORS = ("bounce", "proximity", "strength", "recovery")
VARIANTS = ("active", "shadow", "technical_only", "price_only")
# Declared independently of the query and outcomes. Only this specification is
# eligible for the review gate, so exploratory cost/top inputs cannot select it.
DEVELOPMENT_START = date(2026, 12, 2)
HOLDOUT_START = date(2026, 12, 2)
HOLDOUT_END = date(2027, 12, 2)
PRIMARY_HORIZON = 20
PRIMARY_TOP = 5
PRIMARY_COST_BPS = 10
MIN_PAIRED_DATES = 40
RECEIPT_LIMIT = 180
PACKET_LIMIT = 100


def timestamp(value):
    if isinstance(value, datetime):
        return utc(value)
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value)
        except ValueError:
            return None
        if stamp.tzinfo is not None:
            return utc(stamp)
    return None


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def score(value):
    return value if finite(value) and 0 <= value <= 100 else None


def listing_identity(stock, *, us):
    value = stock.get("identity" if us else "isin")
    if isinstance(value, str) and (value.startswith("us:") if us else re.fullmatch(r"IN[A-Z0-9]{10}", value)):
        return value
    return None


def score_pair(row, shadow, *, us):
    active = score(row.get("score"))
    evidence = row.get("evidence") or {}
    if us:
        alternate = evidence.get("financial_shadow") or {}
        if alternate.get("version") == 2 and alternate.get("reason_code") != "shadow_evidence_error":
            return active, score(alternate.get("score")), True
        return active, None, row.get("setup_state") == "no_setup"
    alternate = shadow.get(row.get("listing"))
    return active, score(alternate.get("score")) if alternate else None, alternate is not None


def technical_signal(row, weights):
    points = row.get("points") or {}
    required = [k for k in TECHNICAL_FACTORS if weights.get(k)]
    total = sum(weights.get(k, 0) for k in required)
    if not total or not all(finite(points.get(k)) and 0 <= points[k] <= weights[k] for k in required):
        return None
    return score(100 * sum(points[k] for k in required) / total)


def parse_receipt(receipt, portfolio):
    """Keep the original publication time. Never backdate a later comparison."""
    published = timestamp(receipt.get("published"))
    started = timestamp(receipt.get("started"))
    market = timestamp(receipt.get("as_of"))
    if not (published and started and market and market <= published and started <= published <= started + timedelta(minutes=30)):
        return None
    us = portfolio == "indmoney_us"
    max_market_age = timedelta(days=5 if us else 4)
    if published - market > max_market_age:
        return None
    if us:
        from .us_market import sessions
        complete = next(iter(sessions(published, 1).values()), None)
        if timestamp(complete) != market:
            return None
    if receipt.get("paper") and not us and published - market > timedelta(minutes=30):
        return None
    weights = receipt.get("weights") or WEIGHTS
    if not all(finite(weights.get(k)) and weights[k] >= 0 for k in WEIGHTS):
        return None
    rows = {}
    raw_rows = receipt.get("rows") or []
    for row in raw_rows:
        listing = row.get("listing")
        if not isinstance(listing, str) or ":" not in listing or listing in rows:
            # Neither side of a duplicate or malformed frozen listing defines a cohort.
            return None
        active, shadow, observed = score_pair(row, receipt.get("shadow") or {}, us=us)
        evidence = row.get("evidence") or {}
        facts = evidence.get("financials") or {}
        if not us and facts and any(weights[k] for k in ("roce", "sales", "profit", "leverage")):
            observed_at = timestamp(facts.get("observed"))
            if not observed_at or observed_at > published:
                active, shadow, observed = None, None, False
        source = (receipt.get("stocks") or {}).get(listing, {})
        identity = listing_identity(source, us=us)
        if not us and not identity and evidence.get("identity_matches") is True:
            identity = listing_identity(evidence, us=False)
        rows[listing] = {
            "listing": listing, "identity": identity,
            "active": active, "shadow": shadow, "shadow_observed": observed,
            "technical_only": technical_signal(row, weights),
        }
    return {"published": published, "market_day": market.astimezone(ZONE[portfolio]).date().isoformat(),
            "receipt_id": receipt["id"], "rows": rows}


def known_price(record, close, archive_at, *, us, listing, identity=None):
    if record.get("kind") != "daily_bar" or not str(record.get("url") or "").startswith("https://"):
        return False
    observed = timestamp(record.get("received_at"))
    published_at = timestamp(record.get("published_at"))
    values = [record.get(k) for k in ("open", "high", "low", "close", "volume")]
    if not all(finite(v) and v > 0 for v in values):
        return False
    op, hi, lo, cl, _ = values
    if not (
        timestamp(record.get("as_of")) == close and observed and close <= observed <= archive_at
        and lo <= min(op, cl) <= max(op, cl) <= hi
        and (not published_at or close <= published_at <= archive_at)
    ):
        return False
    if us:
        return (record.get("basis") == "provider-split-adjusted" and record.get("listing") == listing
                and (identity is None or record.get("security_identity") == identity))
    return record.get("basis") == "venue-raw" and (identity is None or record.get("isin") == identity)


def series(archive, listing, days, *, portfolio, identity=None):
    at, packet = archive
    us = portfolio == "indmoney_us"
    benchmark = listing == BENCHMARK[portfolio]
    venue = listing.partition(":")[0]
    calendar = (packet.get("calendars") or {}).get(venue) or {}
    if not all(day in calendar for day in days):
        return None
    closes = {d: timestamp(calendar[d]) for d in days}
    if not all(closes.values()):
        return None
    technical = packet.get("technical") or {}
    if benchmark:
        records = packet.get("benchmark") or []
        sources = [
            (ledger.get("sources") or {}).get("benchmark") or {}
            for ledger in technical.values()
        ]
        source = next((item for item in sources if item.get("instrument")), {})
    else:
        records = (packet.get("listings") or {}).get(listing) or []
        source = ((technical.get(listing) or {}).get("sources") or {}).get("stock") or {}
        if not identity or source.get("instrument") != identity:
            return None
    validated = []
    for item in records:
        stamp = timestamp(item.get("as_of"))
        day = stamp.astimezone(ZONE[portfolio]).date().isoformat() if stamp else None
        if day in closes and known_price(item, closes[day], at, us=us, listing=listing, identity=identity):
            validated.append(item)
    if us and len({(item.get("basis"), item.get("feed"), item["url"].split("/")[2]) for item in validated}) != 1:
        return None
    if not us and not source.get("action_url"):
        return None
    if not us and any(item.get("isin") != source.get("instrument") for item in validated):
        return None
    actions = source.get("actions") or []
    # The action ledger can contain events after the holding window. The common
    # normaliser applies only effective in-window split/bonus multipliers.
    try:
        prices, conflicts = technical_v3.normalise(validated, days, actions if not us else (), at.isoformat())
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if conflicts or not all(day in prices for day in days):
        return None
    return [prices[day] for day in days]


def decision_momentum(archives, listing, identity, decision, portfolio):
    """A five-session price-only momentum benchmark with a pre-publication vintage."""
    venue = listing.partition(":")[0]
    for archive in reversed(archives):
        at, packet = archive
        if at > decision["published"]:
            continue
        closes = (packet.get("calendars") or {}).get(venue) or {}
        dates = sorted(day for day in closes if day <= decision["market_day"] and
                       (stamp := timestamp(closes[day])) and stamp <= decision["published"])
        days = dates[-6:]
        if len(days) == 6 and days[-1] == decision["market_day"]:
            if values := series(archive, listing, days, portfolio=portfolio, identity=identity):
                return values[-1][3] / values[0][3] - 1
    return None


def benchmark_schedule(packet, portfolio):
    return (packet.get("calendars") or {}).get(BENCHMARK[portfolio].partition(":")[0]) or {}


def anchored_entry(archives, decision_at, portfolio):
    """Require agreement from retained calendars covering the decision and entry."""
    day = decision_at.astimezone(ZONE[portfolio]).date().isoformat()
    entries = set()
    for _, packet in archives:
        dates = sorted(benchmark_schedule(packet, portfolio))
        if dates and dates[0] <= day < dates[-1]:
            entries.add(next(d for d in dates if d > day))
    return next(iter(entries)) if len(entries) == 1 else None


def assigned_window(archive, entry, horizon, portfolio, report_at):
    at, packet = archive
    schedule = benchmark_schedule(packet, portfolio)
    future = sorted(d for d in schedule if d >= entry)
    if len(future) < horizon or future[0] != entry:
        return None
    days = future[:horizon]
    end = timestamp(schedule[days[-1]])
    if not end or end > min(at, report_at):
        return None
    return days


def outcomes(decision, ranked, archives, horizon, portfolio, report_at, cost_bps):
    picks = set().union(*(set(names) for names in ranked.values()))
    if not picks or not (entry := decision["entry"]):
        return {}
    fee = cost_bps / 10_000
    for archive in archives:
        days = assigned_window(archive, entry, horizon, portfolio, report_at)
        if not days:
            continue
        benchmark = series(archive, BENCHMARK[portfolio], days, portfolio=portfolio)
        if not benchmark:
            continue
        prices = {listing: series(archive, listing, days, portfolio=portfolio,
                                  identity=decision["rows"][listing]["identity"]) for listing in picks}
        if not all(prices.values()):
            continue
        index_return = benchmark[-1][3] / benchmark[0][0] - 1
        return {
            variant: basket_outcome(names, prices, index_return, fee)
            for variant, names in ranked.items()
        }
    return {}


def basket_outcome(names, prices, benchmark_gain, fee):
    windows = [prices[listing] for listing in names]
    curve = [mean(day[3] / bars[0][0] / (1 + fee) for bars, day in zip(windows, observations))
             for observations in zip(*windows)]
    curve[-1] *= 1 - fee
    peak, dd = 1.0, 0.0
    for value in curve:
        peak = max(peak, value)
        dd = min(dd, value / peak - 1)
    net = curve[-1] - 1
    adverse = mean(min(0.0, min(day[2] / bars[0][0] - 1 for day in bars)) for bars in windows)
    return {"net": net, "excess": net - benchmark_gain, "drawdown": dd, "adverse": adverse,
            "tickers": list(names)}


def aggregate(window, horizon, variant, runs):
    def percent(key):
        return 100 * mean(row[key] for row in runs) if runs else None

    turnover = [1 - len(set(a["tickers"]) & set(b["tickers"])) / len(a["tickers"]) for a, b in zip(runs, runs[1:])]
    return {"window": window, "horizon_sessions": horizon, "variant": variant, "cohorts": len(runs),
            "mean_excess_pct": percent("excess"), "mean_net_pct": percent("net"),
            "hit_rate_pct": 100 * mean(row["excess"] > 0 for row in runs) if runs else None,
            "worst_drawdown_pct": 100 * min(row["drawdown"] for row in runs) if runs else None,
            "mean_adverse_excursion_pct": percent("adverse"),
            "mean_turnover_pct": 100 * mean(turnover) if turnover else None,
            "mean_selection_coverage_pct": percent("coverage")}


def paired_rows(decision):
    """Use one representative per verified security, as in the frozen ranking."""
    eligible = (row for row in decision["rows"].values()
                if row["identity"] and row["active"] is not None and row["shadow"] is not None)
    distinct = {}
    for row in sorted(eligible, key=lambda row: row["listing"]):
        distinct.setdefault(row["identity"], row)
    return list(distinct.values())


def statistics(decisions, archives, *, report_at, portfolio, top, cost_bps, readiness=None):
    archives = [archive for archive in archives if archive[0] <= report_at]
    results = defaultdict(list)
    readiness = readiness if readiness is not None else {h: Counter() for h in HORIZONS}
    seen_entries = set()
    for decision in sorted(decisions, key=lambda item: (item["published"], item["receipt_id"])):
        day = decision["published"].astimezone(ZONE[portfolio]).date()
        window = "development" if day < HOLDOUT_START else "holdout" if day < HOLDOUT_END else "monitoring"
        entry = anchored_entry(archives, decision["published"], portfolio)
        if entry in seen_entries:
            continue
        if entry:
            seen_entries.add(entry)
        decision = {**decision, "entry": entry}
        paired = paired_rows(decision)
        if len(paired) < top:
            continue
        common = []
        for row in paired:
            if row["technical_only"] is not None:
                momentum = decision_momentum(archives, row["listing"], row["identity"], decision, portfolio)
                if momentum is not None:
                    common.append({**row, "price_only": momentum})
        # A baseline with missing evidence cannot change the primary test.
        ranked = {v: [r["listing"] for r in sorted(paired, key=lambda r: (-r[v], r["listing"]))[:top]]
                  for v in VARIANTS[:2]}
        extended = {v: [r["listing"] for r in sorted(common, key=lambda r: (-r[v], r["listing"]))[:top]]
                    for v in VARIANTS} if len(common) >= top else {}
        for horizon in HORIZONS:
            labels = readiness[horizon]
            labels["paired_score_dates"] += 1
            entry = decision["entry"]
            if not entry or not any(assigned_window(a, entry, horizon, portfolio, report_at) for a in archives):
                labels["maturity_unconfirmed_dates"] += 1
                continue
            comparison = outcomes(decision, ranked, archives, horizon, portfolio, report_at, cost_bps)
            labels["labeled_dates" if comparison else "missing_labels_dates"] += 1
            for variant, out in comparison.items():
                results[(window, horizon, variant)].append({
                    **out, "coverage": len(paired) / len(decision["rows"]),
                })
            for variant, out in outcomes(decision, extended, archives, horizon, portfolio, report_at, cost_bps).items():
                results[(window + "_baseline", horizon, variant)].append({
                    **out, "coverage": len(common) / len(decision["rows"]),
                })
    return results


def review_gate(results, decisions, *, top, cost_bps, start, limited, portfolio):
    holdout = [r for d in decisions if HOLDOUT_START <= d["published"].astimezone(ZONE[portfolio]).date() < HOLDOUT_END
               for r in d["rows"].values()]
    base = results.get(("holdout", PRIMARY_HORIZON, "active"), ())
    candidate = results.get(("holdout", PRIMARY_HORIZON, "shadow"), ())
    deltas = [b["excess"] - a["excess"] for a, b in zip(base, candidate)]
    # Test the fixed first chronological sample at one predeclared horizon.
    sample = deltas[:MIN_PAIRED_DATES]
    ci = interval(sample, PRIMARY_HORIZON)
    base_coverage = 100 * mean(r["active"] is not None for r in holdout) if holdout else None
    candidate_coverage = 100 * mean(r["shadow"] is not None for r in holdout) if holdout else None
    status, reason = "awaiting_maturity", "No eligible 20-session cohort has matured."
    if (top, cost_bps, start) != (PRIMARY_TOP, PRIMARY_COST_BPS, DEVELOPMENT_START):
        status, reason = "exploratory", "Exploratory query settings are excluded from the predeclared review."
    elif limited:
        status, reason = "incomplete_archive", "The bounded archive omitted records needed to verify completeness."
    elif deltas and (len(sample) < MIN_PAIRED_DATES or ci is None or base_coverage is None):
        status, reason = "insufficient_evidence", "Fewer than 40 matured, paired 20-session cohorts."
    elif ci and (ci[0] <= 0 or candidate_coverage < base_coverage):
        status, reason = "below_review_threshold", "The shadow method has insufficient paired lift or lower coverage."
    elif ci:
        status, reason = "eligible_for_review", "The predeclared thresholds passed. Review trade eligibility before promotion."
    return {"status": status, "reason": reason, "eligible_for_review": status == "eligible_for_review",
            "promoted": False, "holdout_start": HOLDOUT_START.isoformat(), "holdout_end": HOLDOUT_END.isoformat(),
            "primary_horizon": PRIMARY_HORIZON, "paired_cohorts": len(deltas), "baseline_coverage_pct": base_coverage,
            "candidate_coverage_pct": candidate_coverage, "paired_excess_lift_pct": 100 * mean(sample) if sample else None,
            "paired_lift_ci95": [100 * v for v in ci] if ci else None}


def india_shadow(state):
    comparison = state.get("setup_shadow") or {}
    if comparison.get("version") != 2:
        return {}
    return {r["symbol"]: r for r in comparison.get("rows") or () if r.get("symbol")}


def stocks_by_listing(rows):
    return {r["listing"]: r for r in rows if r.get("listing")}


async def og_receipts(db, select_owner, start_at, end_at, portfolio):
    stage = storage.Stage
    data = stage.summary_json
    query = select_owner(stage.id, stage.created_at, stage.updated_at,
                         data["revision_id"].as_integer(), data["settings"], data["result"])
    values = (await db.execute(query.where(
        storage.of_kind("attempt"), data["card"].as_string() == "bottom",
        data["recovered_from"].as_integer().is_(None),
        stage.status.in_(("completed", "partial", "unassessed", "failed")),
        stage.updated_at >= start_at, stage.updated_at <= end_at,
    ).order_by(stage.updated_at, stage.id).limit(RECEIPT_LIMIT + 1))).all()
    revision_ids = {r[3] for r in values if r[3]}
    manifests = dict((await db.execute(select_owner(stage.id, data["manifest"]["stocks"]).where(
        storage.of_kind("revision"), stage.id.in_(revision_ids)))).all()) if revision_ids else {}
    result = []
    for row_id, started, saved, revision, settings, output in values[:RECEIPT_LIMIT]:
        if not output or not settings:
            continue
        if portfolio == "india":
            if not settings.get("setup_shadow"):
                continue
            shadow = india_shadow(((output.get("native_output") or {}).get("state") or {}))
        else:
            if not settings.get("financial_shadow"):
                continue
            shadow = {}
        result.append({"id": row_id, "published": saved, "started": started, "as_of": output.get("as_of"),
                       "weights": settings.get("weights"), "stocks": stocks_by_listing(manifests.get(revision) or []),
                       "shadow": shadow, "rows": output.get("rows") or []})
    return result, len(values) > RECEIPT_LIMIT


def paper_receipt(row_id, saved, record, portfolio):
    if portfolio == "india":
        state = record.get("state") or {}
        shadow = india_shadow(state)
        if not shadow:
            return None
        setups = state.get("setups") or {}
        observations = {f'{r.get("exchange")}:{r.get("symbol")}': r
                        for r in (state.get("original_results") or {}).get("rows", [])}
        rows = [{**r, "listing": r["symbol"], "evidence": {
            **observations.get(r["symbol"], {}), **setups.get(r["symbol"], {}),
            "financials": r.get("financials"),
        }} for r in state.get("rows", []) if r.get("symbol")]
        return {"id": row_id, "published": saved, "started": state.get("market_as_of"),
                "as_of": state.get("market_as_of"), "shadow": shadow, "rows": rows,
                "weights": (record.get("settings") or {}).get("weights"), "paper": True,
                "source_id": record.get("request_id")}
    has_us_shadow = any(((r.get("evidence") or {}).get("financial_shadow") or {}).get("version") == 2
                        for r in record.get("rows") or ())
    if record.get("financial_evidence_version") != 1 or not has_us_shadow:
        return None
    return {"id": row_id, "published": record.get("finished_at"), "started": record.get("requested_at"),
            "as_of": record.get("as_of"), "rows": record.get("rows") or [], "paper": True,
            "stocks": stocks_by_listing(record.get("candidates") or []), "source_id": (record.get("screen") or {}).get("id")}


async def paper_receipts(db, owner, start_at, end_at, portfolio):
    if portfolio == "india":
        from app.domains.bottom_fishing.store import REVIEW, STAGE_OUTPUT
        actions = (REVIEW, STAGE_OUTPUT + "score")
    else:
        from .us_bfs import FINISHED
        actions = (FINISHED,)
    saved = (await db.execute(select(ActivityLog.id, ActivityLog.created_at, ActivityLog.details).where(
        ActivityLog.user_id == owner, ActivityLog.action.in_(actions),
        ActivityLog.created_at >= start_at, ActivityLog.created_at <= end_at,
    ).order_by(ActivityLog.created_at, ActivityLog.id).limit(RECEIPT_LIMIT + 1))).all()
    receipts, seen_sources = [], set()
    for receipt_id, created_at, raw in saved[:RECEIPT_LIMIT]:
        try:
            record = json.loads(raw or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(record, dict):
            continue
        receipt = paper_receipt(receipt_id, created_at, record, portfolio)
        if receipt is not None:
            source = receipt.get("source_id")
            if parse_receipt(receipt, portfolio) is None:
                receipts.append(receipt)
                continue
            if source and source in seen_sources:
                continue
            if source:
                seen_sources.add(source)
            receipts.append(receipt)
    return receipts, len(saved) > RECEIPT_LIMIT


def first_by_session(receipts, portfolio, start, report_at):
    selected, invalid = {}, 0
    for item in receipts:
        decision = parse_receipt(item, portfolio)
        if not decision or decision["published"] > report_at:
            invalid += 1
            continue
        local_day = decision["published"].astimezone(ZONE[portfolio]).date()
        if local_day < start:
            continue
        old = selected.get(local_day)
        if old is None or (decision["published"], decision["receipt_id"]) < (old["published"], old["receipt_id"]):
            selected[local_day] = decision
    return [v for _, v in sorted(selected.items())], invalid


def packets_for_labels(records):
    packets = []
    for stamp, packet in records:
        at = timestamp(stamp)
        if at and isinstance(packet, dict) and packet.get("version") == 3:
            packets.append((at, packet))
    return packets


def retained_packet_ids(select_owner, start_at, end_at):
    stage = storage.Stage
    version = stage.summary_json["research", "version"]
    rank = func.row_number().over(
        partition_by=func.date(stage.created_at), order_by=(stage.created_at.desc(), stage.id.desc()),
    ).label("daily_rank")
    dated = select_owner(stage.id, stage.created_at, version.label("version"), rank).where(
        storage.of_kind("packet"), version.as_integer() == 3,
        stage.created_at >= start_at - timedelta(days=15), stage.created_at <= end_at,
    ).subquery()
    return (select(dated.c.id, dated.c.created_at, dated.c.version).where(dated.c.daily_rank == 1)
            .order_by(dated.c.created_at).limit(PACKET_LIMIT + 1)).cte("retained_packets")


def projected_packets(days, listings):
    stage = storage.Stage
    sections = func.json_to_record(stage.summary_json["research"]).table_valued(
        column("calendars", JSON), column("benchmark", JSON), column("technical", JSON), column("listings", JSON),
    ).render_derived(with_types=True).lateral()
    is_object = func.json_typeof(sections.c.listings) == "object"
    prices = func.json_each(case((is_object, sections.c.listings), else_=cast(literal("{}"), JSON))).table_valued("key", "value")
    selected = (select(func.json_object_agg(prices.c.key, prices.c.value, type_=JSON))
                .where(prices.c.key.in_(sorted(listings))).correlate(sections).scalar_subquery())
    # Preserve the original technical JSON order: its first verified benchmark
    # source can belong to a listing outside the evaluated cohort.
    return (select(days.c.created_at, days.c.version, sections.c.calendars, sections.c.benchmark,
                   sections.c.technical, case((is_object, selected), else_=sections.c.listings))
            .select_from(days.join(stage, stage.id == days.c.id).join(sections, true()))
            .order_by(days.c.created_at, days.c.id))


async def read_archives(db, select_owner, start_at, end_at, listings):
    stage = storage.Stage
    days = retained_packet_ids(select_owner, start_at, end_at)
    if not listings:
        # The count and completeness gate still describe all eligible packets.
        # With no qualifying decision cohort none of their price bars can be used.
        rows = (await db.execute(select(days.c.created_at, days.c.version)
                                 .order_by(days.c.created_at, days.c.id))).all()
        records = [(stamp, {"version": version}) for stamp, version in rows]
    elif db.get_bind().dialect.name == "postgresql":
        rows = (await db.execute(projected_packets(days, listings))).all()
        records = [(stamp, {"version": version, "calendars": calendars, "benchmark": benchmark,
                            "technical": technical, "listings": prices})
                   for stamp, version, calendars, benchmark, technical, prices in rows]
    else:
        records = (await db.execute(select(days.c.created_at, stage.summary_json["research"])
                                    .join_from(days, stage, stage.id == days.c.id)
                                    .order_by(days.c.created_at, days.c.id))).all()
    return packets_for_labels(records[:PACKET_LIMIT]), len(records) > PACKET_LIMIT


async def evaluate(db, owner, portfolio, as_of, *, scope="og", start=None, top=5, cost_bps=10, timings=None):
    """Read a bounded history for the authenticated owner and requested market."""
    if portfolio not in BENCHMARK or scope not in {"og", "paper"}:
        raise ValueError("Unsupported Bottom Fishing validation scope")
    today = datetime.now(timezone.utc)
    end = min(datetime.combine(as_of + timedelta(days=1), time(), ZONE[portfolio]).astimezone(timezone.utc), today)
    from_day = start or DEVELOPMENT_START
    start_at = datetime.combine(from_day, time(), ZONE[portfolio]).astimezone(timezone.utc).replace(tzinfo=None)
    end_at = end.replace(tzinfo=None)
    stage = storage.Stage
    workflow = storage.Workflow

    def select_owner(*cols):
        return select(*cols).select_from(stage).join(workflow).where(
            workflow.user_id == owner, workflow.portfolio == portfolio,
        )

    receipt_start = perf_counter()
    if scope == "og":
        receipts, limited = await og_receipts(db, select_owner, start_at, end_at, portfolio)
    else:
        receipts, limited = await paper_receipts(db, owner, start_at, end_at, portfolio)
    decisions, invalid = first_by_session(receipts, portfolio, from_day, end)
    counts = Counter()
    for item in decisions:
        for row in item["rows"].values():
            counts["shadow_rows"] += row["shadow_observed"]
            counts["paired_scores"] += row["active"] is not None and row["shadow"] is not None
            counts["verified_identities"] += bool(row["identity"])
    archives = []
    archive_start = perf_counter()
    if top <= counts["paired_scores"]:
        pairs_by_decision = (paired_rows(decision) for decision in decisions)
        listings = {row["listing"] for pairs in pairs_by_decision if len(pairs) >= top for row in pairs}
        archives, archive_limited = await read_archives(db, select_owner, start_at, end_at, listings)
        limited = limited or archive_limited
    label_start = perf_counter()
    readiness = {h: Counter(paired_score_dates=0, maturity_unconfirmed_dates=0,
                            labeled_dates=0, missing_labels_dates=0) for h in HORIZONS}
    results = await asyncio.to_thread(
        statistics, decisions, archives, report_at=end, portfolio=portfolio, top=top, cost_bps=cost_bps,
        readiness=readiness,
    )
    gate = review_gate(results, decisions, top=top, cost_bps=cost_bps,
                       start=from_day, limited=limited, portfolio=portfolio)
    if timings is not None:
        timings.update(receipts=(archive_start - receipt_start) * 1000, archive=(label_start - archive_start) * 1000,
                       labels=(perf_counter() - label_start) * 1000)
    return {"version": 1, "portfolio": portfolio, "status": gate["status"], "benchmark": BENCHMARK[portfolio],
            "as_of": end.isoformat(), "start": from_day.isoformat(), "top_n": top, "one_way_cost_bps": cost_bps,
            "horizons": list(HORIZONS),
            "evidence": {"source": "retained_decisions_and_technical_archive", "scope": scope,
                         "attempts": len(receipts), "decision_sessions": len(decisions), "technical_packets": len(archives),
                         "invalid_cutoffs": invalid, "query_limited": limited,
                         "label_coverage": [{"horizon_sessions": h, **readiness[h]} for h in HORIZONS], **dict.fromkeys(
                             ("shadow_rows", "paired_scores", "verified_identities"), 0), **dict(counts)},
            "metrics": [aggregate(w, h, v, values) for (w, h, v), values in sorted(results.items())],
            "gate": gate}
