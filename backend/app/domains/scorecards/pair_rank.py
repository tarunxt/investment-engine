"""Regularized Bradley–Terry estimates from frozen, symmetric Pairwise verdicts."""
from collections import defaultdict
from math import exp, isfinite, log

VERSION = "bradley-terry-ridge-v1"
PRIOR_WEIGHT = 1.0
PRIOR_SCALE = 0.6
MAX_ITERATIONS = 180
TOLERANCE = 0.00001
MIN_COMPARISONS = 6


def _sigmoid(value):
    return 1 / (1 + exp(-value)) if value >= 0 else exp(value) / (1 + exp(value))


def _prior(score):
    if type(score) not in (int, float) or not isfinite(score):
        return 0.0
    probability = min(0.9, max(0.1, score / 100))
    return PRIOR_SCALE * log(probability / (1 - probability))


def _components(keys, neighbors):
    remaining = set(keys)
    groups = []
    while remaining:
        stack = [min(remaining)]
        group = []
        while stack:
            key = stack.pop()
            if key in remaining:
                remaining.remove(key)
                group.append(key)
                stack.extend(sorted(neighbors[key] & remaining, reverse=True))
        groups.append(sorted(group))
    return groups


def fit_rankings(keys, votes, features):
    """Fit fractional ties as half-wins. Missing edges carry no likelihood."""
    keys = sorted(keys)
    prior = {key: _prior(features.get(key)) for key in keys}
    rating = dict(prior)
    neighbors = defaultdict(set)
    scheduled = defaultdict(int)
    tied = defaultdict(int)
    observations = []
    ties = 0
    for (left, right), records in sorted(votes.items()):
        if left == right or left not in rating or right not in rating:
            continue
        scheduled[left] += 1
        scheduled[right] += 1
        if not records:
            continue
        # Replay supplies one normalized archive verdict rather than provider slots.
        verdict = records.get(1, {}).get("result")
        if verdict not in (left, right, "TIE"):
            continue
        left_result = 0.5 if verdict == "TIE" else float(verdict == left)
        if verdict == "TIE":
            ties += 1
            tied[left] += 1
            tied[right] += 1
        observations.append((left, right, left_result))
        neighbors[left].add(right)
        neighbors[right].add(left)

    groups = _components(keys, neighbors)
    observed_groups = [group for group in groups if len(group) > 1]
    connected = len(observed_groups) == 1 and len(observed_groups[0]) == len(keys)
    max_degree = max(map(len, neighbors.values()), default=0)
    # The likelihood Hessian is a weighted graph Laplacian, with each edge
    # weight <= .25. Ridge adds PRIOR_WEIGHT to its spectral bound.
    step = 1 / (PRIOR_WEIGHT + 0.5 * max_degree)
    converged = False
    for _ in range(MAX_ITERATIONS):
        gradient = {key: PRIOR_WEIGHT * (prior[key] - rating[key]) for key in keys}
        for left, right, outcome in observations:
            residual = outcome - _sigmoid(rating[left] - rating[right])
            gradient[left] += residual
            gradient[right] -= residual
        if max((abs(value) for value in gradient.values()), default=0) < TOLERANCE:
            converged = True
            break
        for key, value in gradient.items():
            rating[key] += step * value

    rows = {}
    for component, group in enumerate(groups, 1):
        center = sum(rating[key] for key in group) / len(group)
        order = sorted(group, key=lambda key: (-rating[key], key))
        for position, key in enumerate(order, 1):
            count, expected = len(neighbors[key]), scheduled[key]
            score = 100 * _sigmoid(rating[key] - center) if count else None
            if not count:
                support = "isolated"
            elif not connected:
                support = "disconnected"
            elif not converged:
                support = "unconverged"
            elif count < MIN_COMPARISONS:
                support = "thin"
            else:
                support = "supported"
            rows[key] = {
                "component": component,
                "component_size": len(group),
                "rank_within_component": position if count else None,
                "support": support,
                "judged": count,
                "scheduled": expected,
                "tied": tied[key],
                "decisive": count - tied[key],
                "component_score": round(score, 4) if score is not None else None,
                "score": score if support == "supported" else None,
                "evidence_fraction": count / expected if support == "supported" else 0,
            }
    return {
        "methodology": VERSION, "rows": rows,
        "components": len(observed_groups),
        "unranked": sum(row["score"] is None for row in rows.values()),
        "judged_pairs": len(observations),
        "expected_pairs": sum(scheduled.values()) // 2,
        "ties": ties, "converged": converged,
    }
