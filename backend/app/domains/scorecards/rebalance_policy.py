"""Admission for the frozen Rebalance scoring and routing policy."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from .investor_profiles import HORIZONS

VERSION = "rebalance-roadmap-v1"
STRATEGIES = ("og", "bfs")
MARKETS = ("india", "us")
FLASH = {"provider": "deepseek", "model": "deepseek-v4-flash"}
GATES = {
    "observed_holdout", "sample_size", "identity", "coverage", "quality",
    "material_safety", "cost", "latency", "candidate_version",
}
DEFAULT_SHADOW = ",".join(f"{market}:{strategy}" for market in MARKETS for strategy in STRATEGIES)
PROFILE_WEEKS = dict(zip(HORIZONS, ((0, 1), (1, 4), (4, 13), (13, 26), (26, 52), (52, None)), strict=True))


def _members(name, default=""):
    return {part.strip() for part in os.getenv(name, default).split(",") if part.strip()}


def _count(report, key, minimum):
    count = report.get(key)
    return type(count) is int and count >= minimum


def verified_promotion(cohort, *, challenger=None):
    """Trust only a server-managed current-method evaluation report."""
    location = os.getenv("CREDX_REBALANCE_PROMOTION_REPORT")
    if not location:
        return False
    try:
        with Path(location).open("rb") as source:
            blob = source.read(2_000_001)
        if len(blob) > 2_000_000:
            return False
        payload = json.loads(blob)
        report = payload.get("promotion", payload)
        if report.get("schema") != 1 or report.get("method") != VERSION or report.get("provenance") != "observed":
            return False
        issued = datetime.fromisoformat(report["generated_at"])
        if issued.tzinfo is None or issued > datetime.now(timezone.utc):
            return False
        result = report["cohorts"][cohort]
        checks = result["checks"]
        return (
            result.get("passed") is True and result.get("candidate_version") == VERSION
            and result.get("candidate_route") == "lean-v1" and "candidate_challenger" in result
            and result["candidate_challenger"] == challenger
            and all(checks.get(gate) is True for gate in GATES)
            and _count(result, "holdout_cases", 1)
            and _count(result, "market_holdout_cases", 15)
            and _count(result, "same_coverage_cost_cases", 1)
            and _count(result, "reviewed_rows", 1)
            and _count(result, "warm_74_cases", 1)
        )
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return False


def resolve(market, strategy, owner, *, requested=None, profile=None):
    """Resolve a new attempt's rollout state before jobs are admitted."""
    if market not in MARKETS or strategy not in STRATEGIES:
        if requested:
            raise ValueError("A frozen Stage 2 strategy is required for this Rebalance mode.")
        return None
    cohort = f"{market}:{strategy}"
    challenger = "deepseek-v4-pro" if cohort in _members("CREDX_REBALANCE_CHALLENGER_COHORTS") else None
    canary_requested = requested == "candidate" or (
        requested is None and cohort in _members("CREDX_REBALANCE_CANARY_COHORTS")
        and str(owner) in _members("CREDX_REBALANCE_CANARY_OWNERS")
    )
    allowed = canary_requested and cohort in _members("CREDX_REBALANCE_CANARY_COHORTS") and (
        str(owner) in _members("CREDX_REBALANCE_CANARY_OWNERS") and verified_promotion(cohort, challenger=challenger)
    )
    if requested == "candidate" and not allowed:
        raise ValueError("This cohort has not passed the observed Rebalance promotion gates.")
    mode = "candidate" if allowed else "shadow" if (
        requested == "shadow" or cohort in _members("CREDX_REBALANCE_SHADOW_COHORTS", DEFAULT_SHADOW)
    ) else None
    if not mode:
        return None
    result = {"version": VERSION, "mode": mode, "market": market, "strategy": strategy}
    if profile:
        result["profile"] = profile
        horizon = PROFILE_WEEKS.get(profile.rsplit(" / ", 1)[-1])
        if horizon:
            result["horizon_weeks"] = list(horizon)
    if mode == "candidate":
        result["route"] = "lean-v1"
        result["request_limit"] = 12
        if challenger:
            result["challenger_model"] = challenger
    return result


def batch_options(policy):
    if not policy or policy.get("mode") != "candidate":
        return {}
    return {
        "rebalance_route": policy["route"],
        "rebalance_request_limit": policy["request_limit"],
        **({"rebalance_profile": policy["profile"]} if policy.get("profile") else {}),
        **({"rebalance_horizon_weeks": policy["horizon_weeks"]} if policy.get("horizon_weeks") else {}),
        **({"rebalance_challenger_model": policy["challenger_model"]} if policy.get("challenger_model") else {}),
    }
