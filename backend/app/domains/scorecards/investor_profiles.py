"""OGS investor presets and evidence-adjusted listing scores."""
from .scoring import R_WEIGHTS
from .rebalance_rules import RULES_VERSION
from .csv_scorecard import CARD as CSV_CARD

VERSION = "coverage-adjusted-v1"
CORE = ("rebalance", "technical", "threats")
CARDS = (*CORE, "pairwise", "bottom")
HORIZONS = ("<1 week", "1 week–1 month", "1–3 months", "3–6 months", "6–12 months", ">1 year")
MIXES = {
    "Very aggressive": [
        (20,55,10,10,5), (25,45,10,10,10), (35,35,10,10,10),
        (45,25,15,5,10), (50,20,15,5,10), (55,15,20,5,5)],
    "Moderately aggressive": [
        (25,45,20,5,5), (30,35,15,10,10), (35,30,15,10,10),
        (45,20,20,5,10), (50,15,25,5,5), (55,10,25,5,5)],
    "Lower aggression": [
        (25,35,30,5,5), (30,30,25,5,10), (35,25,25,5,10),
        (45,15,30,5,5), (45,10,35,5,5), (50,5,35,5,5)],
}
PRESETS = {f"{risk} / {horizon}": dict(zip(CARDS, mix, strict=True))
           for risk, mixes in MIXES.items() for horizon, mix in zip(HORIZONS, mixes, strict=True)}


# The reversal signal has the most influence at short holding horizons.
CSV_ALLOCATIONS = {
    "Very aggressive": (15, 15, 10, 5, 3, 2),
    "Moderately aggressive": (12, 10, 7, 4, 2, 1),
    "Lower aggression": (8, 6, 4, 2, 1, 1),
}
CSV_PRESETS = {}
for risk, shares in CSV_ALLOCATIONS.items():
    for horizon, share in zip(HORIZONS, shares, strict=True):
        name = f"{risk} / {horizon}"
        base = PRESETS[name]
        bottom_share = min(share // 3, base["bottom"] - 1)
        CSV_PRESETS[name] = {
            **base, "technical": base["technical"] - share + bottom_share,
            "bottom": base["bottom"] - bottom_share, CSV_CARD: share,
        }

CUSTOM_PREFIX = "Custom / "


def remaining_weights(weights, removed):
    """Redistribute whole basis points, assigning the last points by fractional remainder."""
    from decimal import Decimal
    values = {k: Decimal(str(v)) for k, v in weights.items() if k not in removed}
    if not values:
        return {}
    total = sum(values.values())
    exact = {k: (v / total if total else Decimal(1) / len(values)) * 10000 for k, v in values.items()}
    points = {k: int(v) for k, v in exact.items()}
    for k in sorted(values, key=lambda k: (-(exact[k]-points[k]), k))[:10000-sum(points.values())]:
        points[k] += 1
    return {k: v / 100 for k, v in points.items()}


def presets_for(enabled):
    return CSV_PRESETS if CSV_CARD in enabled else PRESETS


def profile_weights(name, enabled, packages=None, removed=()):
    expected = presets_for(enabled).get(name) or (packages or {}).get(name)
    return remaining_weights(expected, removed) if expected and removed else expected


def check_profile(name, weights, packages=None, removed=(), *, enabled=CARDS, allow_legacy=False):
    expected = profile_weights(name, enabled, packages, removed)

    def matches(profile):
        return profile and all(float(weights.get(k, 0)) == v for k, v in profile.items()) and all(
            not weight or key in profile for key, weight in weights.items()
        )

    if matches(expected):
        return
    if allow_legacy and CSV_CARD in enabled and name in PRESETS and matches(profile_weights(name, CARDS, removed=removed)):
        return
    raise ValueError("The selected investor profile must match its scorecard weights.")


def pair_evidence(row):
    counts = [row.get(k) for k in ("wins", "ties", "valid", "expected")]
    if not all(type(n) is int and n >= 0 for n in counts):
        return None, 0, "Comparison counts unavailable"
    wins, ties, judged, scheduled = counts
    detail = f"{wins} wins, {ties} ties · {judged}/{scheduled} judged"
    if judged < 6 or judged > scheduled or wins + ties > judged:
        return None, 0, detail
    return 100 * (wins + ties / 2 + 2) / (judged + 4), judged / scheduled, detail


def assess(card, score, row, status, factors, rebalance_rubric=None):
    reason = row.get("output", {}).get("Reason") if card == "bottom" else None
    if card == "pairwise" and score is not None:
        return pair_evidence(row)
    if score is None:
        return None, 0, reason or "Evidence missing"
    if status == "Complete":
        return score, 1, reason or "Complete"
    if card == "rebalance" and rebalance_rubric == RULES_VERSION and row.get("rubric_version") == RULES_VERSION:
        observed, expected = row.get("available_weight"), row.get("expected_weight")
        if type(observed) is int and type(expected) is int and 0 < observed <= expected:
            fraction = observed / expected
            # Report effective evidence weight while keeping the contribution equal
            # to the rubric's single neutral adjustment.
            return max(0, min(100, 50 + (score - 50) / fraction)), fraction, "Dated rubric factor evidence"
        return score, 0, "Usable rubric factor weight unavailable"
    if card == "technical" and status == "Provisional":
        factors_v3 = row.get("technical_v3", {}).get("factors", {})
        observed = [f for f in factors_v3.values() if f.get("value") is not None and f.get("weight", 0) > 0]
        fraction = sum(f["weight"] for f in observed)
        if 0 < fraction <= 1:
            # v3 already fills missing factors with 50. Use their observed mean before shrinking once.
            return sum(f["weight"] * f["value"] for f in observed) / fraction, fraction, "Partial technical factors"
    if card == "rebalance":
        weights = factors.get(card) or R_WEIGHTS
        terms = row.get("terms", {})
        covered = sum(w for k, w in weights.items() if terms.get(k) is not None)
        return score, covered / sum(weights.values()), "Partial factor evidence"
    if card == "threats" and type(row.get("assessed")) is int and 0 < row["assessed"] <= 8:
        return score, row["assessed"] / 8, f'{row["assessed"]}/8 risk categories'
    return score, 0, "Usable evidence fraction unavailable"


def adjusted_score(weights, scores, coverage, data, factors, *, redistribute_missing=False, rebalance_rubric=None,
                   pairwise_replay=None):
    assigned = dict(weights)
    core_weight = sum(weights.get(k, 0) for k in CORE)
    no_setup = data.get("bottom", {}).get("setup_state") == "no_setup" and scores.get("bottom") is None
    if no_setup and core_weight:
        for k in CORE:
            assigned[k] += weights.get("bottom", 0) * weights[k] / core_weight
        assigned["bottom"] = 0
    if assigned.get(CSV_CARD, 0) and scores.get(CSV_CARD) is None:
        usable = sum(weight for card, weight in assigned.items() if scores.get(card) is not None)
        if usable:
            for card, weight in assigned.items():
                if scores.get(card) is not None:
                    assigned[card] += assigned[CSV_CARD] * weight / usable
            assigned[CSV_CARD] = 0
    if redistribute_missing:
        usable = {k for k, weight in assigned.items() if weight > 0 and scores.get(k) is not None}
        total = sum(assigned[k] for k in usable)
        if total:
            assigned = {k: (weight * 100 / total if k in usable else 0) for k, weight in assigned.items()}
    details = {}
    for k, weight in assigned.items():
        if k == "pairwise" and pairwise_replay is not None:
            used, fraction, reason = pairwise_replay
        else:
            used, fraction, reason = assess(k, scores[k], data[k], coverage[k], factors, rebalance_rubric)
        if k == "bottom" and no_setup:
            reason = "Not applicable · no reversal setup"
        effective = weight * fraction
        details[k] = dict(raw=scores[k], used=used if effective else None, assigned=weights[k],
                          effective=effective, evidence=fraction, reason=reason,
                          points=effective * (used - 50) / 100 if used is not None else 0)
    available = sum(d["effective"] for d in details.values())
    score = 50 + sum(d["points"] for d in details.values()) if available else None
    return score, available, details
