"""Replay frozen full comparisons, without model calls or changes to trading outputs."""
from sqlalchemy import select

from app.domains.runs.models import AutoRebalanceWorkflow as Workflow

from . import storage
from .final import calculate_final
from .pair_plan import pair_schedule, project_rows, ready
from .signals import risk_adjusted_shadow_score


SHADOW_VERSION = "risk-adjusted-features-selective-v1"
NEAR_TIE_POINTS = 4
CUTOFF_RADIUS = 3


def archived_balanced_votes(rows, keys):
    """Keep only symmetric, verified verdicts on the runtime Balanced schedule."""
    if len(keys) <= 9 or len(set(keys)) != len(keys) or any(row.get("valid") != len(keys) - 1 for row in rows):
        return None
    pairs = pair_schedule(keys, "balanced")
    matched = {pair: {} for pair in pairs}
    for row in rows:
        key = row["listing"]
        for item in row.get("comparisons", []):
            edge = tuple(sorted((key, item["opponent"])))
            if edge not in matched:
                continue
            verdict = item["verdict"]
            if verdict not in (*edge, "TIE") or key in matched[edge]:
                return None
            matched[edge][key] = verdict
    if any(len(sides) != 2 or len(set(sides.values())) != 1 for sides in matched.values()):
        return None
    return {edge: {1: {"result": next(iter(sides.values())), "slot": 1}} for edge, sides in matched.items()}


def trial_attempt(reference, votes, keys):
    rows = project_rows(votes, keys)
    judged = sum(row["valid"] for row in rows) // 2
    # Preserve method-version markers on which the final policy depends. Job and
    # readiness counts describe the original provider run and are not replay data.
    return {**reference, "rows": rows, "pair_counts": {
        "mode": "balanced",
        "expected": len(votes),
        "judged": judged,
        "complete_stocks": sum(row["coverage"] == "Complete" for row in rows),
        "scored_stocks": sum(row["score"] is not None for row in rows),
    }}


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
    features = {
        key: risk_adjusted_shadow_score(packet["features"])
        for key in keys
        if ready(packet := packets.get(key, {}))
    }
    if not any(score is not None for score in features.values()):
        return None
    rule_votes, gaps = {}, {}
    for edge in archive:
        left, right = edge
        x, y = features.get(left), features.get(right)
        if x is None or y is None:
            gaps[edge] = None
            rule_votes[edge] = {}
            continue
        distance = abs(x - y)
        if distance < NEAR_TIE_POINTS:
            gaps[edge] = distance
        result = "TIE" if distance < NEAR_TIE_POINTS else left if x > y else right
        rule_votes[edge] = {1: {"result": result, "slot": 1}}

    def replay(votes):
        method = trial_attempt(outputs["pairwise"], votes, keys)
        return method, calculate_final(manifest, {**outputs, "pairwise": method}, policy)

    rules, rules_final = replay(rule_votes)
    ranks = [row["listing"] for row in rules_final if row["final"] is not None]
    around_cutoff = set(ranks[max(0, top - CUTOFF_RADIUS):top + CUTOFF_RADIUS])
    candidates = sorted(
        (edge for edge in gaps if around_cutoff.intersection(edge)),
        key=lambda edge: (gaps[edge] is not None, gaps[edge] or 0, edge),
    )
    # Fixed offline budget of at most one in three Balanced comparisons.
    selected = candidates[:len(archive) // 3]
    selective, selective_final = replay({**rule_votes, **{edge: archive[edge] for edge in selected}})

    return {
        "methodology": SHADOW_VERSION,
        "sample_pairs": len(archive),
        "archive_only": True,
        "deterministic": {"paid_pairs_simulated": 0, "judged": rules["pair_counts"]["judged"],
                          **stage4_changes(full, rules_final, top)},
        "selective": {"paid_pairs_simulated": len(selected), "judged": selective["pair_counts"]["judged"],
                      **stage4_changes(full, selective_final, top)},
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
        replay = compare(revision.manifest, outputs, policy, packets=research.get("packets"))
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
