"""Replay frozen full comparisons, without model calls or changes to trading outputs."""
from asyncio import to_thread
from bisect import bisect_right
from collections import defaultdict
from datetime import date, timezone
from statistics import mean

from sqlalchemy import select

from app.domains.runs.models import AutoRebalanceWorkflow as Workflow

from . import pair_shadow, storage
from .evaluation import archived_market_data, pairwise_forward_evidence
from .final import calculate_final
from .pair_plan import pair_schedule
from .pair_rank import fit_rankings
from .research import INDIA, NEW_YORK


SHADOW_VERSION = "risk-adjusted-features-selective-v1"
MINIMUM_SESSIONS = 20
MINIMUM_TOP5_AGREEMENT = 90
PRIMARY_WEEKS = 4
RETURN_FLOOR_PCT = -0.25
DRAWDOWN_FLOOR_PCT = -1
MAX_RANKING_RUNS = 100
MAX_RANKING_LISTINGS = 250
MODELED_COST_BPS = 10


def archived_balanced_votes(rows, keys):
    """Keep only symmetric, verified verdicts on the runtime Balanced schedule."""
    if len(keys) <= 9:
        return None
    archive = pair_shadow.saved_votes(rows, keys, "full")
    if not archive or not all(archive.values()):
        return None
    return {edge: archive[edge] for edge in pair_schedule(keys, "balanced")}


def trial_attempt(reference, votes, keys):
    return pair_shadow.trial_attempt(reference, votes, keys, "balanced")


def top_set(rows, field, top):
    ranked = sorted((row for row in rows if row.get(field) is not None), key=lambda row: (-row[field], row["listing"]))
    return {row["listing"] for row in ranked[:top]}


def stage4_changes(reference, candidate, top):
    before, after = (top_set(rows, "final", top) for rows in (reference, candidate))
    previous = {row["listing"]: row for row in reference}
    return {
        "final_top5_overlap": len(before & after),
        "left_final_top5": sorted(before - after),
        "entered_final_top5": sorted(after - before),
        "action_changes": sorted(row["listing"] for row in candidate if row["action"] != previous[row["listing"]]["action"]),
        "suggested_quantity_changes": sorted(
            row["listing"] for row in candidate if row["suggested_units"] != previous[row["listing"]]["suggested_units"]
        ),
    }


def shadow_trials(manifest, outputs, policy, full, archive, keys, packets, top):
    """Simulate zero-LLM and capped judging using already archived verdicts."""
    features = pair_shadow.features_for(keys, packets)
    if not any(score is not None for score in features.values()):
        return None
    rule_votes, gaps = pair_shadow.feature_votes(archive, features)

    def replay(votes):
        method = trial_attempt(outputs["pairwise"], votes, keys)
        return method, calculate_final(manifest, {**outputs, "pairwise": method}, policy)

    rules, rules_final = replay(rule_votes)
    selected = pair_shadow.selective_edges(rules_final, gaps, archive, top)
    selective, selective_final = replay({**rule_votes, **{edge: archive[edge] for edge in selected}})
    fit = fit_rankings(keys, archive, features)
    strength = pair_shadow.strength_final(manifest, outputs, policy, fit, trial_attempt(outputs["pairwise"], archive, keys))

    return {
        "methodology": SHADOW_VERSION,
        "sample_pairs": len(archive),
        "archive_only": True,
        "deterministic": {"paid_pairs_simulated": 0, "judged": rules["pair_counts"]["judged"],
                          **stage4_changes(full, rules_final, top)},
        "selective": {"paid_pairs_simulated": len(selected), "judged": selective["pair_counts"]["judged"],
                      **stage4_changes(full, selective_final, top)},
        "bradley_terry": {"paid_pairs_simulated": len(archive), "judged": fit["judged_pairs"],
                          **stage4_changes(full, strength, top)},
    }


def compare(manifest, outputs, policy, top=5, *, packets=None):
    pair = outputs["pairwise"]
    rows = pair["rows"]
    keys = [row["listing"] for row in rows]
    if (pair.get("pair_counts") or {}).get("mode", "full") != "full":
        return None
    archive = archived_balanced_votes(rows, keys)
    if archive is None:
        return None
    balanced = trial_attempt(pair, archive, keys)
    full = calculate_final(manifest, outputs, policy)
    sampled = calculate_final(manifest, {**outputs, "pairwise": balanced}, policy)
    result = {
        "full_pairs": len(keys) * (len(keys) - 1) // 2,
        "balanced_pairs": len(archive),
        "pairwise_top5_overlap": len(top_set(rows, "score", top) & top_set(balanced["rows"], "score", top)),
        **stage4_changes(full, sampled, top),
    }
    if packets:
        shadow = shadow_trials(manifest, outputs, policy, full, archive, keys, packets, top)
        if shadow is not None:
            result["shadow"] = shadow
    return result


def _refs(final):
    saved = final.result_json or {}
    refs = saved.get("attempts") or {}
    revision_id = final.data.get("revision_id")
    if (not isinstance(refs, dict) or not refs.get("pairwise") or not saved.get("policy")
            or type(revision_id) is not int or saved.get("revision_id", revision_id) != revision_id
            or any(type(value) is not int for value in refs.values())):
        return None, {}
    return revision_id, refs


def _document(records, record_id, kind, card=None):
    row = records.get(record_id)
    return storage.Document(row, card) if row and row.stage.startswith(storage.prefix(kind)) else None


def _case(final, records, portfolio, *, include_rows=False):
    revision_id, refs = _refs(final)
    revision = _document(records, revision_id, "revision")
    if not revision:
        return None
    saved = final.result_json
    stocks = revision.manifest.get("stocks") or []
    expected = {row["listing"] for row in stocks}
    rows = saved.get("rows")
    if not 2 <= len(stocks) <= MAX_RANKING_LISTINGS or not isinstance(rows, list) or len(rows) != len(stocks):
        return None
    if (any(not isinstance(row, dict) or not {"final", "action", "suggested_units"} <= row.keys() for row in rows)
            or {row.get("listing") for row in rows} != expected):
        return None
    attempts = {card: _document(records, ref, "attempt") for card, ref in refs.items()}
    if any(not item or not item.result_json or item.data.get("card") != card
           or item.data.get("revision_id") != revision_id for card, item in attempts.items()):
        return None
    pair = attempts["pairwise"]
    settings = pair.data.get("settings") or {}
    packet_id = settings.get("packet_id")
    packet = _document(records, packet_id, "packet")
    research = settings.get("research") if not packet_id else None
    if packet and packet.data.get("revision_id") == revision_id:
        research = packet.data.get("research")
    replay = pair_shadow.ranking_replay(
        revision.manifest, {card: item.result_json for card, item in attempts.items()}, saved["policy"],
        packets=research.get("packets") if isinstance(research, dict) else None,
        saved_rows=rows, include_rows=include_rows,
    )
    if replay is None:
        return None
    when = final.row.created_at
    zone = NEW_YORK if portfolio == "indmoney_us" else INDIA
    if when and not when.tzinfo:
        when = when.replace(tzinfo=timezone.utc)
    day = when.astimezone(zone).date().isoformat() if when else None
    return {"final": final.id, "pairwise_output": pair.id, "as_of": revision.manifest.get("as_of"),
            "decision_session": day, **replay, **({"saved_rows": rows} if include_rows else {})}


def _scoped(owner, portfolio):
    return select(storage.Stage).join(Workflow).where(Workflow.user_id == owner, Workflow.portfolio == portfolio)


async def _related(db, owner, portfolio, finals):
    ids = set()
    for final in finals:
        revision_id, refs = _refs(final)
        if revision_id:
            ids.update((revision_id, *refs.values()))
    if not ids:
        return {}
    scope = _scoped(owner, portfolio)
    rows = (await db.scalars(scope.where(storage.Stage.id.in_(ids)))).all()
    pair_ids = {_refs(final)[1].get("pairwise") for final in finals}
    packet_ids = set()
    for row in rows:
        if row.id in pair_ids:
            packet_id = (row.summary_json.get("settings") or {}).get("packet_id")
            if type(packet_id) is int:
                packet_ids.add(packet_id)
    records = {row.id: row for row in rows}
    if packet_ids:
        rows = (await db.scalars(scope.where(storage.Stage.id.in_(packet_ids), storage.of_kind("packet")))).all()
        records.update((row.id, row) for row in rows)
    return records


async def ranking_case(db, owner, portfolio, final_id, *, include_rows=False):
    """Replay exactly one immutable final through the same owner and market checks."""
    final = await storage.lookup(db, owner, portfolio, "final", final_id)
    if not final:
        return None
    records = await _related(db, owner, portfolio, [final])
    return await to_thread(_case, final, records, portfolio, include_rows=include_rows)


def _review_cases(finals, records, portfolio):
    reviewed, revisions = [], set()
    for final in finals:
        revision_id, _ = _refs(final)
        if revision_id and revision_id not in revisions:
            replay = _case(final, records, portfolio)
            if replay:
                reviewed.append(replay)
                revisions.add(revision_id)
    return reviewed


def _forward_quality(weekly):
    primary = next(row for row in weekly if row["weeks"] == PRIMARY_WEEKS)
    matured = primary["matured_sessions"]
    interval = primary["net_difference_ci95_pct"]
    worst = primary["worst_drawdown_difference_pct"]
    if matured < MINIMUM_SESSIONS or interval is None or worst is None:
        return {"status": "insufficient_evidence", "detail":
                f"{matured}/{MINIMUM_SESSIONS} mature sessions with matched {PRIMARY_WEEKS}-week outcomes."}
    passed = interval[0] >= RETURN_FLOOR_PCT and worst >= DRAWDOWN_FLOOR_PCT
    return {"status": "passed" if passed else "failed", "detail":
            f"Across {matured} sessions, the {PRIMARY_WEEKS}-week return difference interval lower bound was "
            f"{interval[0]:+.2f} pp (floor {RETURN_FLOOR_PCT:+.2f} pp) and the worst drawdown difference "
            f"was {worst:+.2f} pp (floor {DRAWDOWN_FLOOR_PCT:+.2f} pp)."}


def _ranking_report(portfolio, trials, prices, benchmark, sessions, cost_bps):
    forward = pairwise_forward_evidence(trials, prices, benchmark, sessions, cost_bps=cost_bps,
                                        methods=pair_shadow.METHODS, top=pair_shadow.TOP)
    observed_days = sorted(set(sessions) | prices.get(benchmark, {}).keys())
    decision_days = {}
    for trial in trials:
        day = trial["decision_session"]
        if not day:
            continue
        prior_session = bisect_right(observed_days, day) - 1
        if prior_session >= 0:
            last_observed = observed_days[prior_session]
            if (date.fromisoformat(day) - date.fromisoformat(last_observed)).days <= 5:
                decision_days[trial["final"]] = last_observed
    methods = []
    for method in pair_shadow.METHODS:
        by_session = defaultdict(list)
        examples = [(trial, item) for trial in trials for item in trial["variants"] if item["method"] == method]
        for trial, item in examples:
            day = decision_days.get(trial["final"])
            if day and item["top5_reference_count"] == pair_shadow.TOP:
                by_session[day].append(item["top5_agreement_pct"])
        agreement = round(mean(map(mean, by_session.values())), 6) if by_session else None
        weekly = forward[method]
        outcome = _forward_quality(weekly)
        reasons = []
        if len(by_session) < MINIMUM_SESSIONS:
            reasons.append(f"{len(by_session)}/{MINIMUM_SESSIONS} verified market decision sessions with five saved Stage 4 names.")
        elif agreement < MINIMUM_TOP5_AGREEMENT:
            reasons.append(f"Stage 4 top-five agreement was {agreement:g}%. Minimum {MINIMUM_TOP5_AGREEMENT}%.")
        if outcome["status"] != "passed":
            reasons.append(outcome["detail"])
        status = ("insufficient_evidence" if len(by_session) < MINIMUM_SESSIONS
                  or outcome["status"] == "insufficient_evidence" else "review_required")
        if not reasons:
            reasons.append("Archived quality checks passed. Qualification also requires measured cost and latency.")
        variants = [item for _, item in examples]
        methods.append({"method": method, "sample_workflows": len(variants), "session_count": len(by_session),
                        "scored": sum(item["scored"] for item in variants),
                        "reference_scored": sum(item["reference_scored"] for item in variants),
                        "reference_scored_lost": sum(item["reference_scored_lost"] for item in variants),
                        "listing_count": sum(item["listing_count"] for item in variants),
                        "listing_rows_matched": sum(item["listing_rows_matched"] for item in variants),
                        "top5_agreement_pct": agreement,
                        "action_changes": sum(len(item["action_changes"]) for item in variants),
                        "quantity_changes": sum(len(item["quantity_changes"]) for item in variants),
                        "simulated_paid_pairs": sum(item["simulated_paid_pairs"] for item in variants),
                        "forward": weekly, "forward_quality": outcome,
                        "quality_gate": {"status": status, "reasons": reasons}})
    stamps = sorted({row["as_of"] for row in trials if isinstance(row["as_of"], str)})
    return {"portfolio": portfolio, "reviewed_workflows": len(trials),
            "earliest_as_of": stamps[0] if stamps else None, "latest_as_of": stamps[-1] if stamps else None,
            "methods": methods, "trials": trials,
            "evidence": {"minimum_sessions": MINIMUM_SESSIONS, "minimum_top5_agreement_pct": MINIMUM_TOP5_AGREEMENT,
                         "primary_weeks": PRIMARY_WEEKS, "one_way_cost_bps": cost_bps, "benchmark": benchmark,
                         "qualified_for_live": False,
                         "methodology": "Saved Stage 4 selections and frozen challenger inputs. Forward replays use equal-weight "
                         "baskets at the next recorded market open and matched archived bars, with modeled entry and exit costs. "
                         "Return intervals use five-session block resampling to account for some overlapping windows. "
                         "Paid comparisons are simulated counts."}}


async def ranking_validation(db, owner, portfolio, *, cost_bps=MODELED_COST_BPS):
    scope = _scoped(owner, portfolio)
    candidates = (await db.scalars(scope.where(storage.of_kind("final"))
                                   .order_by(storage.Stage.id.desc()).limit(MAX_RANKING_RUNS))).all()
    finals = [storage.Document(row) for row in candidates]
    records = await _related(db, owner, portfolio, finals)
    trials = await to_thread(_review_cases, finals, records, portfolio)
    benchmark, _, prices, sessions = await archived_market_data(db, owner, portfolio)
    return await to_thread(_ranking_report, portfolio, trials, prices, benchmark, sessions, cost_bps)


async def saved_trials(db, owner, portfolio="india"):
    data = storage.Stage.summary_json
    scoped = (Workflow.user_id == owner, Workflow.portfolio == portfolio)
    finals = (await db.execute(
        select(storage.Stage.id, data["revision_id"].as_integer(), data["result"]["attempts"], data["result"]["policy"])
        .join(Workflow).where(*scoped, storage.of_kind("final")).order_by(storage.Stage.id.desc()).limit(100)
    )).all()
    tested = set()
    result = []
    for final_id, revision_id, refs, policy in finals:
        pair_id = (refs or {}).get("pairwise")
        if not pair_id or not policy or revision_id in tested:
            continue
        pair = await storage.lookup(db, owner, portfolio, "attempt", pair_id)
        if not pair or not pair.result_json or not all(row.get("coverage") == "Complete" for row in pair.result_json["rows"]):
            continue
        revision = await storage.lookup(db, owner, portfolio, "revision", revision_id, card="pairwise")
        if not revision:
            continue
        outputs = {"pairwise": pair.result_json}
        for card, ref in refs.items():
            if card == "pairwise":
                continue
            source = await storage.lookup(db, owner, portfolio, "attempt", ref)
            if source and source.result_json:
                outputs[card] = source.result_json
        settings = pair.data.get("settings", {})
        packet_id = settings.get("packet_id")
        packet = await storage.lookup(db, owner, portfolio, "packet", packet_id) if packet_id else None
        research = packet.data.get("research", {}) if packet else settings.get("research") or {}
        replay = await to_thread(compare, revision.manifest, outputs, policy, packets=(research or {}).get("packets"))
        if replay is None:
            continue
        tested.add(revision_id)
        targets = settings.get("targets", [])
        balanced = None
        if packet and targets:
            balanced = await db.scalar(select(storage.Stage).join(Workflow).where(
                *scoped, storage.of_kind("attempt", revision_id),
                data["result"]["pair_counts"]["mode"].as_string() == "balanced",
                storage.Stage.status == "completed",
                data["settings"]["packet_id"].as_integer() == packet_id,
                data["settings"]["targets"][0]["model"].as_string() == targets[0]["model"],
                data["settings"]["targets"][0]["provider"].as_string() == targets[0]["provider"],
            ).order_by(storage.Stage.id.desc()).limit(1))
        other = balanced.summary_json["result"] if balanced else {}
        result.append({
            "final": final_id, "pairwise_output": pair_id, "portfolio": portfolio, **replay,
            "full_attempt_inr": pair.result_json.get("attempt_cost_inr"),
            "full_attempt_seconds": pair.result_json.get("attempt_elapsed_seconds"),
            "balanced_measured_output": balanced.id if balanced else None,
            "balanced_attempt_inr": other.get("attempt_cost_inr"),
            "balanced_attempt_seconds": other.get("attempt_elapsed_seconds"),
        })
    return result
