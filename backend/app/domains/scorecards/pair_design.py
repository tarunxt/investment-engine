"""Bounded, read-only design experiments with frozen Pairwise archives."""
import asyncio
from collections import Counter, defaultdict
from types import SimpleNamespace

from sqlalchemy import select

from . import storage
from .pair_plan import BATCH_SIZE, assigned_batches, pair_schedule, ready
from .pair_policy import context, is_saved_policy
from .pair_records import COMPACT_PROTOCOL, displayed_sides, stamped, validation_packets
from .prompts import build_prompt

MAX_ARCHIVES = 8
MAX_LISTINGS = 100
MAX_SIMULATED_PAIRS = 2_500
MIN_GRAPH_DEGREE = 6
MAX_REPAIR_EDGES = BATCH_SIZE


def _components(keys, edges):
    neighbors = {key: set() for key in keys}
    for a, b in edges:
        neighbors[a].add(b)
        neighbors[b].add(a)
    groups = {}
    for key in sorted(neighbors):
        if key in groups:
            continue
        groups[key] = key
        stack = [key]
        while stack:
            for other in neighbors[stack.pop()]:
                if other not in groups:
                    groups[other] = key
                    stack.append(other)
    return groups, {key: len(others) for key, others in neighbors.items()}


def _graph(keys, expected, eligible, judged):
    groups, degrees = _components(keys, judged)
    return {
        "expected_pairs": len(expected), "eligible_pairs": len(eligible), "judged_pairs": len(judged),
        "components": len(set(groups.values())), "isolated_listings": sum(value == 0 for value in degrees.values()),
        "minimum_judged_degree": min(degrees.values(), default=None),
        "listings_below_target_degree": sum(value < min(MIN_GRAPH_DEGREE, len(degrees) - 1) for value in degrees.values()),
    }


def _graph_repair(keys, expected, eligible, judged, observed):
    """Replay only already judged extra edges, favoring bridges and isolated listings."""
    added = []
    candidates = observed - expected
    repaired = set(judged)
    target = min(MIN_GRAPH_DEGREE, len(keys) - 1)
    while candidates and len(added) < MAX_REPAIR_EDGES:
        groups, degree = _components(keys, repaired)
        useful = [(groups[a] == groups[b], -sum(degree[k] < target for k in (a, b)),
                   degree[a] + degree[b], (a, b)) for a, b in candidates
                  if groups[a] != groups[b] or min(degree[a], degree[b]) < target]
        if not useful:
            break
        pair = min(useful)[-1]
        candidates.remove(pair)
        repaired.add(pair)
        added.append(pair)
    return {
        "status": "replayed" if added else "no_archived_repair_edges",
        "source": "judged_edges_outside_balanced_schedule",
        "added_pairs": added,
        "after": _graph(keys, expected | set(added), eligible | set(added), repaired),
    }


def graph_diagnostics(rows, keys, mode, available):
    from .pair_shadow import saved_votes

    votes = saved_votes(rows, keys, mode)
    if votes is None:
        return {"status": "unaligned_archive"}
    observed = {pair for pair, record in votes.items() if record}
    scheduled = set(votes)
    eligible = {pair for pair in scheduled if set(pair) <= available}
    report = {"status": "evaluated", "target_degree": MIN_GRAPH_DEGREE,
              "saved_schedule": _graph(keys, scheduled, eligible, observed)}
    if mode == "full":
        balanced = set(pair_schedule(keys, "balanced"))
        balanced_eligible = {pair for pair in balanced if set(pair) <= available}
        balanced_judged = observed & balanced
        report["balanced_replay"] = _graph(keys, balanced, balanced_eligible, balanced_judged)
        report["bridge_replay"] = _graph_repair(keys, balanced, balanced_eligible, balanced_judged,
                                                 {pair for pair in observed if set(pair) <= available})
    return report


def _reuse_first(pairs, size):
    """Experiment with selecting comparisons whose listing packets are already in the batch."""
    incident = defaultdict(set)
    for pair in pairs:
        for listing in pair:
            incident[listing].add(pair)
    remaining, frontier, listings = set(pairs), set(), set()
    for index in range(len(remaining)):
        if index % size == 0:
            frontier.clear()
            listings.clear()
        pair = min(frontier, key=lambda edge: (sum(key not in listings for key in edge), edge)) if frontier else min(remaining)
        remaining.remove(pair)
        for listing in pair:
            if listing not in listings:
                frontier.update(incident[listing] & remaining)
        listings.update(pair)
        frontier.discard(pair)
        yield pair


def _balanced_orientations(pairs):
    """Orient closed trails after pairing all odd-degree vertices through a temporary vertex."""
    neighbors = defaultdict(set)
    for a, b in pairs:
        neighbors[a].add(b)
        neighbors[b].add(a)
    temporary = ""
    odd = {key for key, other in neighbors.items() if len(other) % 2}
    neighbors[temporary] = odd
    for key in odd:
        neighbors[key].add(temporary)
    for start in sorted(neighbors):
        current = start
        while neighbors[current]:
            opponent = min(neighbors[current])
            neighbors[current].remove(opponent)
            neighbors[opponent].remove(current)
            if current != temporary and opponent != temporary:
                yield current, opponent
            current = opponent


def _orientation_counts(oriented, degrees):
    first = Counter(left for left, _ in oriented)
    return {"listings_in_only_one_position": sum(first[key] in (0, degree) for key, degree in degrees.items()),
            "max_position_count_gap": max(abs(2 * first[key] - degree) for key, degree in degrees.items())}


def batch_diagnostics(revision, research, keys, mode, available):
    cutoff = revision.manifest["as_of"]
    pairs = [pair for pair in pair_schedule(keys, mode) if set(pair) <= available]
    if not pairs:
        return {"status": "no_eligible_pairs"}
    if len(pairs) > MAX_SIMULATED_PAIRS:
        return {"status": "scope_limit", "eligible_pairs": len(pairs)}
    packets = research["packets"]
    policy = {**context(revision.manifest, research, COMPACT_PROTOCOL), "protocol": COMPACT_PROTOCOL}
    scenario = {**research, "pair_policy": policy}
    variants = []
    grouping = "ring_locality" if mode == "balanced" and len(keys) > 9 else "lexical"
    candidates = [(size, grouping, pairs) for size in (8, 16, BATCH_SIZE)]
    if mode == "balanced" and len(keys) > 9:
        candidates.append((BATCH_SIZE, "lexical", pairs))
    candidates.append((BATCH_SIZE, "listing_reuse", _reuse_first(pairs, BATCH_SIZE)))
    for size, grouping, sequence in candidates:
        ordering = "balanced" if grouping == "ring_locality" else "full"
        batches = list(assigned_batches(sequence, keys=keys, mode=ordering, packets=packets, cutoff=cutoff, max_pairs=size))
        lengths = [len(build_prompt(revision, "pairwise", listings, batch, scenario).encode("utf-8"))
                   for listings, batch in batches]
        variants.append({
            "max_pairs": size, "grouping": grouping,
            "batches": len(batches), "pairs": sum(len(batch) for _, batch in batches),
            "listing_packet_instances": sum(len(listings) for listings, _ in batches),
            "total_prompt_bytes": sum(lengths), "max_prompt_bytes": max(lengths),
        })
    degrees = Counter(key for pair in pairs for key in pair)
    return {"status": "simulated", "protocol": COMPACT_PROTOCOL, "schedule": mode,
            "eligible_pairs": len(pairs), "horizon": policy["horizon"], "benchmark": policy["benchmark"],
            "variants": variants,
            "planned_orientation": _orientation_counts((displayed_sides(pair, cutoff) for pair in pairs), degrees),
            "balanced_orientation_candidate": _orientation_counts(_balanced_orientations(pairs), degrees)}


def order_diagnostics(result, keys, mode):
    allowed = set(pair_schedule(keys, mode))
    counts = Counter()
    outcomes, ambiguous = {}, set()
    for check in result.get("order_checks") or []:
        if not isinstance(check, dict):
            continue
        pair = check.get("pair")
        if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not all(isinstance(k, str) for k in pair):
            continue
        pair = tuple(sorted(pair))
        if pair not in allowed:
            continue
        original, reversed_ = check.get("original"), check.get("reversed")
        outcome = (original, reversed_)
        if pair in outcomes and outcomes[pair] != outcome:
            ambiguous.add(pair)
        outcomes[pair] = outcome
    for pair, outcome in outcomes.items():
        if pair not in ambiguous and all(verdict in (*pair, "TIE") for verdict in outcome):
            counts["agreed" if outcome[0] == outcome[1] else "changed"] += 1
    comparable = counts["agreed"] + counts["changed"]
    return {"status": "measured" if comparable else "no_comparable_reversals", "pairs": len(outcomes),
            "comparable": comparable, "agreed": counts["agreed"], "changed": counts["changed"],
            "ambiguous": len(ambiguous), "agreement_pct": 100 * counts["agreed"] / comparable if comparable else None}


async def _archive_packet(db, owner, portfolio, attempt, settings, revision):
    packet_id = settings.get("packet_id")
    if type(packet_id) is not int or packet_id < 1:
        return None, "inline_or_missing"
    packet = await storage.lookup(db, owner, portfolio, "packet", packet_id)
    if not packet or packet.data.get("revision_id") != attempt.data.get("revision_id"):
        return None, "packet_unavailable"
    research = packet.data.get("research") or {}
    if (research.get("version") != 2 or not isinstance(research.get("packets"), dict)
            or research.get("as_of") != revision.manifest.get("as_of")
            or not stamped(research.get("as_of"), revision.manifest.get("as_of"))):
        return None, "packet_metadata_mismatch"
    return research, "frozen"


def _replay_sample(revision, research, result, keys, mode):
    order = order_diagnostics(result, keys, mode)
    if research is None:
        return {"ready_listings": None, "compact_ready_listings": None, "order_checks": order,
                "graph": {"status": "frozen_packet_required"}, "batching": {"status": "frozen_packet_required"}}
    raw = {key for key in keys if ready(research["packets"].get(key, {}))}
    normalized = validation_packets(research["packets"], sorted(raw), research["as_of"])
    available = {key for key, packet in normalized.items() if packet["sources"].get("1", {}).get("kind") == "daily_bar"
                 and "M" in packet["features"]}
    batching = batch_diagnostics(revision, research, keys, mode, available)
    if mode == "full" and len(keys) > 9:
        batching["balanced_candidate"] = batch_diagnostics(revision, research, keys, "balanced", available)
    return {
        "ready_listings": len(raw), "compact_ready_listings": len(available), "order_checks": order,
        "graph": graph_diagnostics(result.get("rows") or [], keys, mode, available), "batching": batching,
    }


async def saved_design(db, owner, portfolio):
    """Read only this owner's saved attempts. No job or live provider is called."""
    stage, workflow = storage.Stage, storage.Workflow
    records = (await db.scalars(select(stage).join(workflow).where(
        storage.of_kind("attempt"), workflow.user_id == owner, workflow.portfolio == portfolio,
        stage.summary_json["card"].as_string() == "pairwise",
        stage.summary_json["result"]["pair_protocol"].as_integer() == 3,
        stage.status.in_(("completed", "partial", "unassessed")),
    ).order_by(stage.id.desc()).limit(MAX_ARCHIVES))).all()
    samples, seen = [], set()
    excludes = Counter()
    for row in records:
        attempt = storage.Document(row)
        settings = attempt.data.get("settings") or {}
        result = attempt.result_json or {}
        revision_id = attempt.data.get("revision_id")
        if type(revision_id) is not int or revision_id < 1:
            excludes["revision_unavailable"] += 1
            continue
        mode = (result.get("pair_counts") or {}).get("mode")
        if mode not in ("balanced", "full") or mode != settings.get("pair_mode"):
            excludes["schedule_unknown"] += 1
            continue
        identity = (revision_id, settings.get("packet_id"), mode)
        if identity in seen:
            excludes["superseded_sample"] += 1
            continue
        seen.add(identity)
        revision = await storage.lookup(db, owner, portfolio, "revision", revision_id, card="pairwise")
        if revision is None:
            excludes["revision_unavailable"] += 1
            continue
        manifest = revision.manifest
        if manifest.get("market") != ("india" if portfolio == "india" else "us"):
            excludes["market_mismatch"] += 1
            continue
        keys = [stock["listing"] for stock in manifest["stocks"]]
        if len(keys) > MAX_LISTINGS or len(set(keys)) != len(keys):
            excludes["universe_limit_or_duplicate"] += 1
            continue
        research, packet_status = await _archive_packet(db, owner, portfolio, attempt, settings, revision)
        policy = settings.get("pair_policy")
        policy_valid = is_saved_policy(policy, manifest, mode) and policy == result.get("pair_policy")
        if not policy_valid or policy.get("lineage") != "verified":
            policy_status = "unknown_historical"
        else:
            policy_status = "verified"
        frozen = SimpleNamespace(id=revision_id, manifest=manifest)
        replay = await asyncio.to_thread(_replay_sample, frozen, research, result, keys, mode)
        samples.append({
            "attempt_id": attempt.id, "revision_id": revision_id, "schedule": mode,
            "packet_immutable": research is not None, "packet_status": packet_status,
            "policy_status": policy_status, "policy": policy if policy_valid else None,
            **replay,
        })
    return {"portfolio": portfolio, "mode": "archive_only", "experimental_only": True,
            "sample_size": len(samples), "samples": samples, "exclusions": dict(excludes), "paid_jobs": 0}
