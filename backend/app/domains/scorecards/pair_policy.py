"""Describe and preserve the Pairwise method used to start a run."""
import re

from .pair_plan import BATCH_SIZE, PACKET_BUDGET_BYTES
from .pair_records import COMPACT_PROTOCOL, LEGACY_PROTOCOL, compact_enabled

VERSION = 1
FIXED_HORIZON = (2, 12)
BENCHMARKS = {"india": "NSE:NIFTYBEES", "us": "NYSEARCA:SPY"}
HORIZON_BASES = {"strategy", "fixed_pairwise_swing_weeks", "configured_pairwise_weeks"}
BENCHMARK_IDENTIFIER = re.compile(r"[A-Z][A-Z0-9]{1,11}:[A-Z0-9][A-Z0-9.\-&]{0,19}")


def _weeks(value):
    if (isinstance(value, (list, tuple)) and len(value) == 2
            and all(type(week) is int for week in value) and 0 < value[0] <= value[1] <= 520):
        return list(value)
    return None


def _strategy_horizon(value):
    if isinstance(value, str):
        value = value.strip()
        return value if 0 < len(value) <= 80 and value.isprintable() else None
    return _weeks(value)


def _benchmark(value):
    return value if isinstance(value, str) and BENCHMARK_IDENTIFIER.fullmatch(value) else None


def context(manifest, research, protocol):
    strategy = _strategy_horizon(research.get("strategy_horizon"))
    weeks = _weeks(manifest.get("research_horizon_weeks")) or list(FIXED_HORIZON)
    if protocol == LEGACY_PROTOCOL:
        horizon, basis = list(FIXED_HORIZON), "fixed_pairwise_swing_weeks"
    elif strategy:
        horizon, basis = strategy, "strategy"
    else:
        horizon = weeks
        basis = "fixed_pairwise_swing_weeks" if weeks == list(FIXED_HORIZON) else "configured_pairwise_weeks"
    return {
        "horizon": horizon,
        "horizon_basis": basis,
        "benchmark": _benchmark(research.get("benchmark_listing")) or BENCHMARKS.get(manifest.get("market")),
    }


def is_saved_policy(policy, manifest, schedule):
    return (isinstance(policy, dict) and policy.get("version") == VERSION
            and policy.get("market") == manifest.get("market")
            and policy.get("as_of") == manifest.get("as_of") and policy.get("schedule") == schedule
            and policy.get("schedule_version") == "listing-hash-ring-v1"
            and policy.get("protocol") in (COMPACT_PROTOCOL, LEGACY_PROTOCOL)
            and policy.get("lineage") in ("verified", "unknown_archive")
            and policy.get("horizon_basis") in HORIZON_BASES
            and _benchmark(policy.get("benchmark")) is not None and _strategy_horizon(policy.get("horizon")) is not None)


def freeze_policy(manifest, research, mode, *, inherited=None, historic_parent=False):
    if is_saved_policy(inherited, manifest, mode):
        return dict(inherited)
    protocol = COMPACT_PROTOCOL if compact_enabled() else LEGACY_PROTOCOL
    return {
        "version": VERSION,
        "market": manifest.get("market"),
        "as_of": manifest.get("as_of"),
        "schedule": mode,
        "schedule_version": "listing-hash-ring-v1",
        "protocol": protocol,
        "lineage": "unknown_archive" if historic_parent else "verified",
        "max_pairs_per_first_batch": BATCH_SIZE,
        "listing_packet_budget_bytes": PACKET_BUDGET_BYTES,
        **context(manifest, research, protocol),
    }
