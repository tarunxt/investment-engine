"""Out-of-sample comparisons of saved outputs. No provider calls or order execution."""
from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, timezone
from math import isfinite
from statistics import mean

from sqlalchemy import JSON, Text, case, cast, column, func, literal, select, type_coerce
from sqlalchemy.dialects.postgresql import JSONB
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow
from . import storage
from .investor_profiles import pair_evidence
from .research import INDIA, NEW_YORK
from .storage import Stage


INDIA_BENCHMARK = "NSE:NIFTYBEES"
US_BENCHMARK = "NYSEARCA:SPY"


def sparse_agreement(rows, top=5):
    """Compare a balanced, lower-cost schedule to the actual full round robin."""
    from .pair_plan import project_rows
    from .pair_trial import archived_balanced_votes, top_set

    keys = [row["listing"] for row in rows]
    if len(keys) <= 16 or any(row.get("coverage") != "Complete" for row in rows):
        return None
    archive = archived_balanced_votes(rows, keys)
    if archive is None:
        return None
    sampled = project_rows(archive, keys)
    return {"full_pairs": len(keys) * (len(keys) - 1) // 2, "sample_pairs": len(archive),
            "top_overlap": len(top_set(rows, "score", top) & top_set(sampled, "score", top)), "top_n": top}


def compare_dates(decisions, prices, top, cost_bps, *, benchmark_listing=INDIA_BENCHMARK,
                  sessions=None, require_pairwise=True):
    benchmark = prices.get(benchmark_listing, {})
    days = sorted(sessions if sessions is not None else benchmark)
    results=[]
    for decision in decisions:
        required = ("current", "revised", "pairwise") if require_pairwise else ("current", "revised")
        eligible = {key: signals for key, signals in decision["signals"].items()
                    if all(signals.get(field) is not None for field in required)}
        if len(eligible)<top:
            continue
        start = bisect_right(days, decision["day"])
        # Reject a stale entry rather than silently jumping over a missing month of prices.
        if start==len(days) or (datetime.fromisoformat(days[start])-datetime.fromisoformat(decision["day"])).days>5:
            continue
        weights=decision["weights"]
        if sum(weights)<=0:
            continue
        def ranked(mode):
            def score(k):
                s=eligible[k]
                if mode != "combined":
                    return s[mode]
                if s.get("pairwise") is None:
                    return s["revised"]
                pair_weight = weights[1] * s.get("pairwise_fraction", 1)
                denominator = weights[0] + pair_weight
                return (s["revised"] * weights[0] + s["pairwise"] * pair_weight) / denominator if denominator else s["revised"]
            return sorted(eligible,key=lambda k:(-score(k),k))[:top]
        baskets={m:ranked(m) for m in ("current","revised","combined")}
        for weeks in (2,4,8,12):
            stop=start+weeks*5-1
            if stop>=len(days):
                continue
            window=days[start:stop+1]
            # Missing benchmark sessions cannot be treated as a full return horizon.
            if (datetime.fromisoformat(window[-1])-datetime.fromisoformat(window[0])).days > weeks*7+7:
                continue
            names=set().union(*baskets.values())
            if not all(valid_window(prices.get(k, {}), window) for k in {*names, benchmark_listing}):
                continue
            breturn=benchmark[window[-1]]["close"]/benchmark[window[0]]["open"]-1
            added=set(baskets["combined"])-set(baskets["revised"])
            displaced=set(baskets["revised"])-set(baskets["combined"])
            def gain(k):
                return prices[k][window[-1]]["close"]/prices[k][window[0]]["open"]-1
            cutoff_effect=100*(mean(map(gain,added))-mean(map(gain,displaced))) if added and displaced else None
            for mode,names in baskets.items():
                curve=[1.0]
                for day in window:
                    curve.append(mean(prices[k][day]["close"]/prices[k][window[0]]["open"] for k in names))
                # Equal-weight entry and liquidation: one-way modeled costs on each leg.
                fee=cost_bps/10000
                curve[1:]=[v/(1+fee) for v in curve[1:]]
                curve[-1]*=1-fee
                peak=1.0
                dd=0.0
                for v in curve:
                    peak=max(peak,v)
                    dd=min(dd,v/peak-1)
                results.append({"sequence":decision["sequence"],"entry":window[0],"weeks":weeks,"variant":mode,
                                "net_return_pct":100*(curve[-1]-1),"excess_pct":100*(curve[-1]-1-breturn),
                                "drawdown_pct":100*dd,"top":names,"changed_at_cutoff":len(added),"cutoff_excess_pct":cutoff_effect})
    grouped=[]
    for weeks in (2,4,8,12):
        for mode in ("current","revised","combined"):
            rows=sorted((r for r in results if r["weeks"]==weeks and r["variant"]==mode),key=lambda r:r["entry"])
            turnover=[100*(1-len(set(a["top"])&set(b["top"]))/top) for a,b in zip(rows,rows[1:])]
            swaps=[r["cutoff_excess_pct"] for r in rows if r["cutoff_excess_pct"] is not None]
            grouped.append({"weeks":weeks,"variant":mode,"matured_cohorts":len(rows),
                            "mean_excess_pct":mean(r["excess_pct"] for r in rows) if rows else None,
                            "cutoff_changes":sum(r["changed_at_cutoff"] for r in rows) if mode=="combined" else None,
                            "mean_added_minus_displaced_pct":mean(swaps) if mode=="combined" and swaps else None,
                            "mean_net_pct":mean(r["net_return_pct"] for r in rows) if rows else None,
                            "worst_cohort_drawdown_pct":min((r["drawdown_pct"] for r in rows),default=None),
                            "mean_top_basket_turnover_pct":mean(turnover) if turnover else None})
    return grouped


def valid_window(prices, window):
    """Avoid scoring a missing session or an apparent splice across price bases."""
    bars = []
    for day in window:
        bar = prices.get(day)
        if not bar or any(type(bar.get(field)) not in (int, float) or not isfinite(bar[field]) or bar[field] <= 0
                          for field in ("open", "close")):
            return False
        bars.append(bar)
    return all(max(a["close"], b["open"]) / min(a["close"], b["open"]) <= 1.45
               for a, b in zip(bars, bars[1:]))


def saved_decision(stamp, sequence, technical, pairwise, weights, zone):
    pairs = {row["listing"]: row for row in pairwise}
    signals = {}
    for row in technical:
        key = row["listing"]
        old = pairs.get(key, {})
        used, fraction, _ = pair_evidence(old)
        legacy = row.get("legacy_score") if row.get("technical_v3") else row.get("score")
        revised = row.get("score") if row.get("technical_v3") else (row.get("features") or {}).get("shadow_score")
        signals[key] = {
            "current": legacy, "revised": revised,
            "pairwise": old.get("score") if old.get("coverage") == "Complete" else None,
            "supported_pairwise": used, "supported_fraction": fraction,
        }
    local_day = (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).astimezone(zone).date().isoformat()
    return {"sequence": sequence, "day": local_day, "signals": signals,
            "weights": [weights.get("technical", 0), weights.get("pairwise", 0)]}


def _project_research_packets(recent, benchmark_listing, listings):
    """Send only the archive data used by a listing-scoped report."""
    venue = benchmark_listing.split(":", 1)[0]
    raw = recent.c.research
    # Technical v3 packets only contribute calendars to this normalized-price report.
    # Materialize each v2 packet as JSONB once so its large JSON text is not parsed
    # again for each field in the projection.
    calendar_packet = func.jsonb_build_object(
        "version", raw["version"],
        "benchmark_listing", func.coalesce(raw["benchmark_listing"], literal(INDIA_BENCHMARK, type_=JSON)),
        "calendars", func.json_build_object(venue, raw["calendars"][venue]),
    )
    archived = select(
        recent.c.id,
        type_coerce(case((cast(raw["version"], Text) == "2", cast(raw, JSONB)), else_=calendar_packet), JSONB)
        .label("research"),
    ).cte().prefix_with("MATERIALIZED")

    research = archived.c.research
    version = research["version"]
    normalized_packet = cast(version, Text) == "2"
    calendar = func.jsonb_build_object(venue, research["calendars"][venue])
    listing_map = research["listings"]
    listing_objects = case(
        (func.jsonb_typeof(listing_map) == "object", listing_map),
        else_=literal({}, type_=JSONB),
    )
    series = func.jsonb_each(listing_objects).table_valued(column("key", Text), column("value", JSONB))
    selected_series = (
        select(func.jsonb_object_agg(series.c.key, series.c.value))
        .select_from(series)
        .where(series.c.key.in_(sorted(listings - {benchmark_listing})))
        .correlate(archived)
        .scalar_subquery()
    )
    packet = func.jsonb_build_object(
        "version", version,
        "benchmark_listing", func.coalesce(research["benchmark_listing"], literal(INDIA_BENCHMARK, type_=JSONB)),
        "calendars", calendar,
        "benchmark", case((normalized_packet, research["benchmark"])),
        "listings", case((normalized_packet, selected_series)),
    )
    return select(type_coerce(packet, JSONB)).select_from(archived).order_by(archived.c.id.desc())


async def archived_market_data(db, owner, portfolio, *, listings=None):
    is_us = portfolio == "indmoney_us"
    benchmark_listing, zone = (US_BENCHMARK, NEW_YORK) if is_us else (INDIA_BENCHMARK, INDIA)
    def scope(*cols):
        return select(*cols).select_from(Stage).join(Workflow).where(Workflow.user_id == owner, Workflow.portfolio == portfolio)
    data = Stage.summary_json
    recent = (scope(Stage.id, data["research"].label("research"))
        .where(storage.of_kind("packet"), data["research"]["version"].as_integer().in_([2, 3]))
        .order_by(Stage.id.desc()).limit(180)).subquery()
    query = select(recent.c.research).order_by(recent.c.id.desc())
    if listings is not None and db.get_bind().dialect.name == "postgresql":
        query = _project_research_packets(recent, benchmark_listing, listings)
    packets = (await db.execute(query)).scalars().all()
    prices = defaultdict(dict)
    recorded_sessions = set()
    for packet in packets:
        if not isinstance(packet, dict) or packet.get("benchmark_listing", INDIA_BENCHMARK) != benchmark_listing:
            continue
        calendars = packet.get("calendars") or {}
        if isinstance(calendars, dict):
            calendar = calendars.get(benchmark_listing.split(":")[0]) or {}
            if isinstance(calendar, dict):
                for day in calendar:
                    try:
                        if date.fromisoformat(day).isoformat() == day:
                            recorded_sessions.add(day)
                    except (TypeError, ValueError):
                        continue
        if packet.get("version") != 2:
            # Version-3 evidence may contain raw instrument bars, before the
            # corporate-action normalization applied to saved Pairwise packets.
            continue
        packet_listings = packet.get("listings") or {}
        if not isinstance(packet_listings, dict):
            continue
        for key, observations in {**packet_listings, benchmark_listing: packet.get("benchmark")}.items():
            if listings is not None and key != benchmark_listing and key not in listings:
                continue
            if not isinstance(observations, list):
                continue
            for bar in observations:
                if not isinstance(bar, dict) or bar.get("kind") != "daily_bar":
                    continue
                try:
                    stamp = datetime.fromisoformat(bar["as_of"])
                except (KeyError, TypeError, ValueError):
                    continue
                if stamp.tzinfo:
                    prices[key].setdefault(stamp.astimezone(zone).date().isoformat(), bar)
    return benchmark_listing, zone, prices, recorded_sessions


async def evaluate(db, owner, portfolio, top, cost_bps):
    is_us = portfolio == "indmoney_us"
    benchmark_listing, zone, prices, recorded_sessions = await archived_market_data(db, owner, portfolio)
    def scope(*cols):
        return select(*cols).select_from(Stage).join(Workflow).where(Workflow.user_id == owner, Workflow.portfolio == portfolio)
    data = Stage.summary_json
    finals = (await db.execute(scope(Workflow.sequence, Stage.created_at, data["result"]["attempts"],
                data["result"]["policy"]["weights"])
            .where(storage.of_kind("final")).order_by(Stage.id.desc()).limit(150))).all()
    unique = {}
    for seq, stamp, refs, weights in finals:
        if refs and refs.get("technical") and weights:
            unique.setdefault(seq, (stamp, refs, weights))
    ids = {refs[card] for _, refs, _ in unique.values() for card in ("technical", "pairwise") if refs.get(card)}
    outputs = dict((await db.execute(scope(Stage.id, data["result"]["rows"])
        .where(storage.of_kind("attempt"), Stage.id.in_(ids)))).all()) if ids else {}
    decisions = [
        saved_decision(stamp, seq, outputs.get(refs["technical"]) or [], outputs.get(refs.get("pairwise")) or [], weights, zone)
        for seq, (stamp, refs, weights) in unique.items()
    ]
    coverage_decisions = []
    for decision in decisions:
        signals = {key: {**row, "pairwise": row["supported_pairwise"], "pairwise_fraction": row["supported_fraction"]}
                   for key, row in decision["signals"].items()}
        coverage_decisions.append({**decision, "signals": signals})
    # Recorded calendars prevent a missing benchmark observation from becoming a
    # shorter horizon. Include older benchmark observations from legacy packets.
    options = {"benchmark_listing": benchmark_listing,
               "sessions": recorded_sessions | prices[benchmark_listing].keys()}
    return {"eligible_workflows": len(decisions), "top_n": top, "one_way_cost_bps": cost_bps,
            "benchmark": benchmark_listing, "market": "us" if is_us else "india",
            "currency": "USD" if is_us else "INR", "session_timezone": zone.key,
            "rows": compare_dates(decisions, prices, top, cost_bps, **options),
            "coverage_aware_rows": compare_dates(coverage_decisions, prices, top, cost_bps, **options, require_pairwise=False)}


def _basket_outcome(prices, keys, window, cost_bps):
    fee = cost_bps / 10_000
    opens = {key: prices[key][window[0]]["open"] for key in keys}
    curve = [mean(prices[key][day]["close"] / opens[key] for key in keys) / (1 + fee) for day in window]
    curve[-1] *= 1 - fee
    peak, drawdown = 1.0, 0.0
    for value in curve:
        peak = max(peak, value)
        drawdown = min(drawdown, value / peak - 1)
    return (curve[-1] - 1) * 100, drawdown * 100


def _session_mean_interval(values):
    """Resample adjacent session blocks to preserve some return-window dependence."""
    if len(values) < 2:
        return None
    from random import Random

    generator = Random(0)
    block = min(5, len(values) - 1)
    blocks = [values[index:index + block] for index in range(len(values) - block + 1)]
    count = (len(values) + block - 1) // block
    samples = sorted(mean([value for segment in generator.choices(blocks, k=count)
                           for value in segment][:len(values)]) for _ in range(400))
    return [round(samples[9], 6), round(samples[389], 6)]


def pairwise_forward_evidence(trials, prices, benchmark, sessions, *, cost_bps, methods=None, top=5):
    """Compare candidates and saved Stage 4 on matched, mature venue sessions."""
    days = sorted(set(sessions) | prices.get(benchmark, {}).keys())
    observed = defaultdict(lambda: defaultdict(list))
    for trial in trials:
        cohort = trial.get("decision_session")
        before = trial["baseline_top_listings"]
        if not cohort or len(before) != top:
            continue
        start = bisect_right(days, cohort)
        if start == len(days) or (datetime.fromisoformat(days[start]) - datetime.fromisoformat(cohort)).days > 5:
            continue
        for weeks in (2, 4, 8, 12):
            window = days[start:start + weeks * 5]
            if len(window) != weeks * 5 or (datetime.fromisoformat(window[-1]) -
                                           datetime.fromisoformat(window[0])).days > weeks * 7 + 7:
                continue
            if not all(valid_window(prices.get(key, {}), window) for key in {*before, benchmark}):
                continue
            reference_return, reference_drawdown = _basket_outcome(prices, before, window, cost_bps)
            for variant in trial["variants"]:
                after = variant["top_listings"]
                if len(before) != len(after) or not all(valid_window(prices.get(key, {}), window) for key in after):
                    continue
                if variant["method"] != "without_pairwise" and not variant["pairwise_scored"]:
                    continue
                change, drawdown = _basket_outcome(prices, after, window, cost_bps)
                overlap = len(set(before) & set(after)) / len(before)
                observed[variant["method"], weeks][window[0]].append(
                    (change - reference_return, drawdown - reference_drawdown, 100 * (1 - overlap))
                )

    def summarize(method, weeks):
        rows = observed.get((method, weeks), {})
        sessions = [tuple(map(mean, zip(*group))) for _, group in sorted(rows.items())]
        returns = [row[0] for row in sessions]
        return {
            "weeks": weeks,
            "matured_sessions": len(sessions),
            "paired_workflows": sum(map(len, rows.values())),
            "mean_net_difference_pct": round(mean(returns), 6) if returns else None,
            "net_difference_ci95_pct": _session_mean_interval(returns),
            "worst_drawdown_difference_pct": round(min(item[1] for group in rows.values() for item in group), 6) if rows else None,
            "mean_changed_names_pct": round(mean(row[2] for row in sessions), 6) if sessions else None,
        }

    if methods is None:
        methods = sorted({row["method"] for trial in trials for row in trial["variants"]})
    return {method: [summarize(method, weeks) for weeks in (2, 4, 8, 12)] for method in methods}
