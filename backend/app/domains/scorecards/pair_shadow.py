"""Read-only Stage 4 comparison from archived results and frozen input features."""
from .final import calculate_final
from .pair_plan import pair_schedule, project_rows, ready
from .pair_rank import fit_rankings
from .signals import risk_adjusted_shadow_score

VERSION = "pairwise-ranking-shadow-v2"
TOP = 5
NEAR_TIE_POINTS = 4
CUTOFF_RADIUS = 3
METHODS = ("bradley_terry", "deterministic", "selective", "without_pairwise")


def saved_votes(rows, keys, mode):
    """Require valid schedule and bilateral agreement. Preserve unobserved edges."""
    if not isinstance(rows, list) or any(not isinstance(row, dict) or not isinstance(row.get("listing"), str)
                                         for row in rows):
        return None
    pairs = pair_schedule(keys, mode)
    accepted = {edge: {} for edge in pairs}
    rows_by_key = {row["listing"]: row for row in rows}
    if set(rows_by_key) != set(keys) or len(rows_by_key) != len(rows) or len(set(keys)) != len(keys):
        return None
    for key, row in rows_by_key.items():
        comparisons = row.get("comparisons", [])
        if not isinstance(comparisons, list) or any(not isinstance(item, dict) for item in comparisons):
            return None
        for item in comparisons:
            other = item.get("opponent")
            if not isinstance(other, str) or other == key:
                return None
            edge = tuple(sorted((key, other)))
            if edge not in accepted or key in accepted[edge]:
                return None
            verdict = item.get("verdict")
            if verdict not in (*edge, "TIE", "UNKNOWN"):
                return None
            accepted[edge][key] = verdict
    votes = {}
    for edge, sides in accepted.items():
        distinct = set(sides.values())
        if len(distinct) > 1 or (len(sides) == 1 and distinct != {"UNKNOWN"}):
            return None
        verdict = next(iter(distinct), "UNKNOWN")
        votes[edge] = {1: {"result": verdict, "slot": 1}} if verdict != "UNKNOWN" else {}
    judged = {key: 0 for key in keys}
    for edge, votes_in_edge in votes.items():
        if votes_in_edge:
            for key in edge:
                judged[key] += 1
    if any(row.get("valid") != judged[row["listing"]] for row in rows):
        return None
    return votes


def trial_attempt(reference, votes, keys, mode):
    rows = project_rows(votes, keys)
    # No new model work happens in archived replay. Counts describe this sample.
    return {**reference, "rows": rows, "pair_counts": {
        "mode": mode,
        "expected": len(votes),
        "judged": sum(row["valid"] for row in rows) // 2,
        "complete_stocks": sum(row["coverage"] == "Complete" for row in rows),
        "scored_stocks": sum(row["score"] is not None for row in rows),
    }}


def features_for(keys, packets):
    if not isinstance(packets, dict):
        return {}
    return {
        key: risk_adjusted_shadow_score(packet["features"])
        for key in keys
        if isinstance(packet := packets.get(key), dict) and isinstance(packet.get("features"), dict) and ready(packet)
    }


def feature_votes(votes, features):
    rule_votes, gaps = {}, {}
    for edge in votes:
        left, right = edge
        x, y = features.get(left), features.get(right)
        if x is None or y is None:
            gaps[edge] = None
            rule_votes[edge] = {}
            continue
        distance = abs(x - y)
        if distance < NEAR_TIE_POINTS:
            gaps[edge] = distance
            verdict = "TIE"
        else:
            verdict = left if x > y else right
        rule_votes[edge] = {1: {"result": verdict, "slot": 1}}
    return rule_votes, gaps


def selective_edges(rules_final, gaps, archive, top):
    ranks = [row["listing"] for row in rules_final if row["final"] is not None]
    around_cutoff = set(ranks[max(0, top - CUTOFF_RADIUS):top + CUTOFF_RADIUS])
    candidates = sorted(
        (edge for edge in gaps if around_cutoff.intersection(edge)),
        key=lambda edge: (gaps[edge] is not None, gaps[edge] or 0, edge),
    )
    return candidates[:len(archive) // 3]


def stage4_top(rows, top=TOP):
    # calculate_final has already applied the complete-first Stage 4 sort order.
    return [row["listing"] for row in rows if row["final"] is not None][:top]


def stage4_impact(baseline, candidate, top=TOP):
    before, after = (set(stage4_top(rows, top)) for rows in (baseline, candidate))
    previous = {row["listing"]: row for row in baseline}
    return {
        "top5_overlap": len(before & after),
        "top5_reference_count": len(before),
        "top5_candidate_count": len(after),
        "top5_agreement_pct": 100 * len(before & after) / len(before) if before else None,
        "entered_top5": sorted(after - before),
        "left_top5": sorted(before - after),
        "action_changes": sorted(row["listing"] for row in candidate if row["action"] != previous[row["listing"]]["action"]),
        "quantity_changes": sorted(row["listing"] for row in candidate
                                   if row["suggested_units"] != previous[row["listing"]]["suggested_units"]),
        "scored": sum(row["final"] is not None for row in candidate),
        "reference_scored": sum(row["final"] is not None for row in baseline),
        "reference_scored_lost": sum(
            row["final"] is None and previous[row["listing"]]["final"] is not None for row in candidate
        ),
        "listing_count": len(candidate),
        "listing_rows_matched": len(previous.keys() & {row["listing"] for row in candidate}),
        "pairwise_scored": sum(
            row.get("score_details", {}).get("pairwise", {}).get("used", row["scores"].get("pairwise")) is not None
            for row in candidate
        ),
    }


def strength_final(manifest, outputs, policy, fit, sampled):
    rows, replay = [], {}
    for row in sampled["rows"]:
        ranking = fit["rows"][row["listing"]]
        score = ranking["score"]
        rows.append({**row, "score": score, "terms": {"pairwise": score}})
        replay[row["listing"]] = (score, ranking["evidence_fraction"], f"Bradley–Terry replay · {ranking['support']}")
    return calculate_final(
        manifest, {**outputs, "pairwise": {**sampled, "rows": rows}}, policy, pairwise_replay=replay,
    )


def ranking_replay(manifest, outputs, policy, *, packets=None, saved_rows=None, include_rows=False):
    """Produce labeled shadow candidates. Never changes saved Stage 4 outputs."""
    reference = outputs["pairwise"]
    raw_mode = (reference.get("pair_counts") or {}).get("mode", "full")
    keys = [stock["listing"] for stock in manifest["stocks"]]
    if len(keys) < 2 or raw_mode not in ("balanced", "full") or not policy.get("weights", {}).get("pairwise"):
        return None
    archived = saved_votes(reference.get("rows"), keys, raw_mode)
    if archived is None:
        return None
    mode = "balanced"
    archive = {edge: archived[edge] for edge in pair_schedule(keys, mode)}
    features = features_for(keys, packets or {})
    fit = fit_rankings(keys, archive, features)
    baseline = saved_rows if saved_rows is not None else calculate_final(manifest, outputs, policy)
    candidates = []

    def add(method, candidate, simulated_paid_pairs, judged_pairs):
        summary = {"method": method, **stage4_impact(baseline, candidate),
                   "simulated_paid_pairs": simulated_paid_pairs, "judged_pairs": judged_pairs}
        if include_rows:
            summary["preview_rows"] = candidate
        summary["top_listings"] = stage4_top(candidate)
        candidates.append(summary)

    sampled = trial_attempt(reference, archive, keys, mode)
    strength = strength_final(manifest, outputs, policy, fit, sampled)
    add("bradley_terry", strength, len(archive), fit["judged_pairs"])
    if any(score is not None for score in features.values()):
        rule_votes, gaps = feature_votes(archive, features)
        rules = trial_attempt(reference, rule_votes, keys, mode)
        rule_final = calculate_final(manifest, {**outputs, "pairwise": rules}, policy)
        add("deterministic", rule_final, 0, rules["pair_counts"]["judged"])
        selected = selective_edges(rule_final, gaps, archive, TOP)
        hybrid = trial_attempt(reference, {**rule_votes, **{edge: archive[edge] for edge in selected if archive[edge]}}, keys, mode)
        hybrid_final = calculate_final(manifest, {**outputs, "pairwise": hybrid}, policy)
        add("selective", hybrid_final, len(selected), hybrid["pair_counts"]["judged"])
    # Use the exact production redistribution for a deliberately absent card.
    no_pairs = {card: output for card, output in outputs.items() if card != "pairwise"}
    no_pair_final = calculate_final(manifest, no_pairs, {**policy, "redistribute_unavailable": True})
    add("without_pairwise", no_pair_final, 0, 0)
    return {
        "methodology": VERSION,
        "plan_mode": raw_mode,
        "judged_pairs": sum(bool(row) for row in archived.values()),
        "expected_pairs": len(archived),
        "components": fit["components"],
        "unranked": fit["unranked"],
        "ties": fit["ties"],
        "fit_converged": fit["converged"],
        "baseline_top_listings": stage4_top(baseline),
        "variants": candidates,
        **({"strength_rows": fit["rows"]} if include_rows else {}),
    }
