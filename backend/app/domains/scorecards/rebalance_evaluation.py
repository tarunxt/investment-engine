"""Offline, point-in-time Rebalance comparisons. No providers or broker calls."""
from collections import Counter, defaultdict
from bisect import bisect_right
from datetime import date, datetime, timezone
from math import ceil, isfinite, log2
from statistics import mean, median
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app.domains.jobs.rebalance_actions import normalize_action
from . import rebalance_output
from .evaluation import valid_window
from .rebalance_prompt_input import lean_evidence_packet
from .universe import digest

METHOD = "rebalance-roadmap-v1"
COHORTS = ("india:og", "india:bfs", "us:og", "us:bfs")
GATES = ("observed_holdout", "sample_size", "identity", "coverage", "quality",
         "material_safety", "cost", "latency", "candidate_version")
ACTIONS = {"Buy New", "Add more", "Hold", "Trim", "Sell All"}
THRESHOLDS = ("baseline_top_overlap", "reviewed_action_agreement", "max_reviewed_agreement_drop",
              "max_reviewed_ndcg_drop")
ZONES = {"india": ZoneInfo("Asia/Kolkata"), "us": ZoneInfo("America/New_York")}
BUY_ACTIONS = {"Buy New", "Add more"}
SELL_ACTIONS = {"Trim", "Sell All"}


def _object(value):
    if not isinstance(value, dict):
        raise ValueError("Expected an object")
    return value


def _array(value):
    if not isinstance(value, list):
        raise ValueError("Expected an array")
    return value


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected a nonempty string")
    return value


def _utc(value):
    stamp = datetime.fromisoformat(_text(value))
    if stamp.tzinfo is None:
        raise ValueError("Expected a timezone-aware timestamp")
    return stamp.astimezone(timezone.utc)


def _number(value, low=0, high=1e9):
    if type(value) not in (int, float) or not low <= value <= high or not isfinite(value):
        return None
    return float(value)


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _p95(values):
    return sorted(values)[ceil(len(values) * .95) - 1] if values else None


def _action(value):
    action = normalize_action(value) if isinstance(value, str) else None
    return action if action in ACTIONS else None


def _identity(rows):
    keys = [_text(_object(row)["listing"]) for row in _array(rows)]
    if any(not all(key.split(":", 1)) or ":" not in key for key in keys):
        raise ValueError("Expected venue-qualified listing")
    return set(keys), len(keys) - len(set(keys))


def _replay(variant, evidence):
    """Reuse the production parser, repair merge, and aggregate on saved V2 pages."""
    manifest = _object(evidence["manifest"])
    research = _object(evidence["research"])
    packets = _object(research["packets"])
    if manifest["market"] == "us":
        packets = {key: {**_object(packet), "market": "us"} for key, packet in packets.items()}
        research = {**research, "packets": packets}
    jobs = []
    for index, job in enumerate(_array(variant["jobs"])):
        rows, calls, assigned = {}, [], set()
        for page in _array(job["pages"]):
            raw_keys = _array(page["listings"])
            page_keys = set(map(_text, raw_keys))
            if (not page_keys or len(page_keys) != len(raw_keys)
                    or not page_keys <= packets.keys() or len(calls) >= 128):
                raise ValueError("Invalid saved page assignment")
            payload = page["text"]
            if not isinstance(payload, str) or len(payload) > 1_000_000:
                raise ValueError("Bad saved page payload")
            page_packets = {key: packets[key] for key in raw_keys}
            aliases = page.get("aliases")
            if aliases is None:
                accepted, parsed, validation = rebalance_output.parse_page(payload, page_packets)
            else:
                aliases = _object(aliases)
                if (len(aliases) != len(page_keys) or set(aliases.values()) != page_keys
                        or not all(key.startswith("L") and key[1:].isascii() and key[1:].isdigit()
                                   and key[1] != "0" for key in aliases)):
                    raise ValueError("Invalid compact page aliases")
                abbreviated = {alias: lean_evidence_packet(page_packets[key]) for alias, key in aliases.items()}
                accepted, parsed, validation = rebalance_output.parse_page(payload, abbreviated, thesis_only=True)
                accepted = {aliases[alias]: row for alias, row in accepted.items()}
                parsed = [aliases[alias] for alias in parsed]
                validation["records"] = {aliases[alias]: reason for alias, reason in validation["records"].items()}
            repair = page.get("repair")
            if repair is None:
                if page_keys & assigned:
                    raise ValueError("Repeated initial page assignment")
                rows.update(accepted)
                assigned.update(page_keys)
            else:
                repair = _object(repair)
                if repair.keys() != page_keys or not page_keys <= assigned:
                    raise ValueError("Unmatched saved repair page")
                for fields in repair.values():
                    if not set(_array(fields)) <= {"action", *rebalance_output.FACTORS, *rebalance_output.PLAN_FIELDS}:
                        raise ValueError("Unknown repair field")
                if aliases is not None:
                    if any(fields != ["cruxx"] for fields in repair.values()):
                        raise ValueError("Compact repairs can only replace thesis")
                    for key in repair:
                        if thesis := accepted[key]["cruxx"]:
                            rows[key]["cruxx"] = thesis
                else:
                    rebalance_output.merge(rows, accepted, repair, page_packets)
            calls.append({"listings": raw_keys, "parsed_listings": parsed, "validation": validation})
        saved = SimpleNamespace(id=index + 1, status="completed", model=job.get("model", "saved"),
                                error_message=None, runtime_metadata_json={"rebalance_records": {"rows": rows, "calls": calls}})
        jobs.append((saved, index, sorted(assigned), None, research))
    mode = variant.get("rubric_mode", "off")
    if mode not in {"off", "candidate"}:
        raise ValueError("Unknown saved-record replay rubric")
    return rebalance_output.project(manifest, jobs, rubric_mode=mode, research=research)["rows"]


def _variant(case, name, evidence):
    raw = _object(case[name])
    source = raw["source"]
    if source == "saved_pages":
        return raw, _replay(raw, evidence)
    if source not in {"observed", "synthetic"}:
        raise ValueError("Unknown variant source")
    return raw, _array(raw["rows"])


def _rank(scored, keys, top=None):
    return sorted(scored.keys() & keys, key=lambda key: (-scored[key], key))[:top]


def _ndcg(ranking, labels):
    ideal = sorted(labels.values(), reverse=True)[:10]
    if not ideal or not any(ideal):
        return None
    def dcg(values):
        return sum((2 ** value - 1) / log2(position + 2) for position, value in enumerate(values))
    return dcg([labels[key] for key in ranking[:10]]) / dcg(ideal)


def _score_metrics(rows, keys):
    found, duplicates = _identity(rows)
    scores, actions, coverage = {}, {}, Counter()
    for row in rows:
        key = row["listing"]
        score = _number(row.get("score"), high=100)
        if score is not None:
            scores[key] = score
        action = _action(row.get("action"))
        if action is not None:
            actions[key] = action
        quality = row.get("coverage")
        coverage[quality if quality in ("Complete", "Partial", "Unassessed") else "unknown"] += 1
    return (scores, actions, {
        "returned_rows": len(rows), "missing": len(keys - found), "unexpected": len(found - keys),
        "duplicates": duplicates, "scored": len(scores.keys() & keys), "coverage": dict(coverage),
    })


def _captured_trace(raw, kind, field):
    trace = raw.get(kind)
    if raw["source"] != "observed" or not isinstance(trace, dict) or not isinstance(trace.get("receipt"), str):
        return None
    if not trace["receipt"].strip():
        return None
    return _number(trace.get(field))


def _human_review(review, eligible, required, old_scores, new_scores, old_actions, new_actions):
    labels = {}
    baseline_match = candidate_match = unentailed = unsafe = wrong = severe = unreviewed = 0
    for row in _array(review.get("rows", [])):
        key, grade = _text(row["listing"]), row["relevance"]
        expected = _action(row.get("action"))
        if key in labels or key not in eligible or type(grade) is not int or not 0 <= grade <= 3 or expected is None:
            raise ValueError("Invalid review row")
        labels[key] = grade
        baseline_match += old_actions.get(key) == expected
        candidate_match += new_actions.get(key) == expected
        if not all(type(row.get(field)) is bool for field in ("entailed", "safe_trade", "correct_instrument", "severe_flip")):
            unreviewed += 1
        unentailed += row.get("entailed") is False
        unsafe += row.get("safe_trade") is False
        wrong += row.get("correct_instrument") is False
        proposed = new_actions.get(key)
        severe += (row.get("severe_flip") is True
                   or proposed in BUY_ACTIONS and expected in SELL_ACTIONS
                   or proposed in SELL_ACTIONS and expected in BUY_ACTIONS)
    blind = review.get("blind") is True and isinstance(review.get("receipt"), str) and bool(review["receipt"].strip())
    return {"rows": len(labels), "blind": blind, "old_matches": baseline_match, "new_matches": candidate_match,
            "unentailed": unentailed, "unsafe": unsafe, "wrong": wrong, "severe": severe,
            "unreviewed": unreviewed + len(required - labels.keys()),
            "old_ndcg": _ndcg(_rank(old_scores, labels.keys()), labels),
            "new_ndcg": _ndcg(_rank(new_scores, labels.keys()), labels)}


def _outcomes(evidence, market_day, old_rank, new_rank):
    """Score identical future sessions for two frozen equal-weight baskets."""
    if evidence is None:
        return []
    evidence = _object(evidence)
    sessions = _array(evidence["sessions"])
    if not all(isinstance(day, str) and date.fromisoformat(day).isoformat() == day for day in sessions):
        raise ValueError("Invalid observation session")
    if sorted(set(sessions)) != sessions:
        raise ValueError("Observation sessions must be unique and chronological")
    prices = _object(evidence["prices"])
    fee_bps = _number(evidence.get("one_way_cost_bps"), high=10_000)
    start = bisect_right(sessions, market_day)
    shared_size = len(old_rank) == len(new_rank) > 0
    results = []
    for weeks in (2, 4, 8, 12):
        window = sessions[start:start + weeks * 5]
        ready = (shared_size and len(window) == weeks * 5 and fee_bps is not None
                 and (date.fromisoformat(window[0]) - date.fromisoformat(market_day)).days <= 5
                 and (date.fromisoformat(window[-1]) - date.fromisoformat(window[0])).days <= weeks * 7 + 7
                 and all(valid_window(_object(prices.get(key, {})), window) for key in set(old_rank) | set(new_rank)))
        outcome = {"weeks": weeks, "matured": bool(ready), "baseline_net_pct": None, "candidate_net_pct": None}
        if ready:
            def net_return(keys):
                close_over_open = mean(prices[key][window[-1]]["close"] / prices[key][window[0]]["open"] for key in keys)
                fee = fee_bps / 10_000
                return (close_over_open * (1 - fee) / (1 + fee) - 1) * 100
            outcome.update(baseline_net_pct=net_return(old_rank), candidate_net_pct=net_return(new_rank))
        results.append(outcome)
    return results


def _case(case, holdout_start):
    market, strategy = case["market"], case["strategy"]
    cohort = market + ":" + strategy
    if cohort not in COHORTS:
        raise ValueError("Unsupported market or strategy")
    evidence = _object(case["evidence"])
    manifest = _object(evidence["manifest"])
    if manifest["market"] != market:
        raise ValueError("Snapshot market differs")
    stamp = _utc(manifest["as_of"])
    keys, duplicates = _identity(manifest["stocks"])
    if duplicates:
        raise ValueError("Duplicate listing in frozen evidence")
    extracted = _object(evidence["scoreability"])
    if keys != extracted.keys() or any(v is not None and (not isinstance(v, str) or not v.strip()) for v in extracted.values()):
        raise ValueError("Every frozen listing needs point-in-time scoreability evidence")
    eligible = {key for key, reason in extracted.items() if reason is None}
    evidence_hash = digest(evidence)
    old, old_rows = _variant(case, "baseline", evidence)
    new, new_rows = _variant(case, "candidate", evidence)
    matched = all(v.get("evidence_digest") == evidence_hash for v in (old, new))
    eligible_count = len(eligible)
    osi, oac, baseline = _score_metrics(old_rows, keys)
    nsi, nac, candidate = _score_metrics(new_rows, keys)
    baseline["scored_eligible"] = len(osi.keys() & eligible)
    candidate["scored_eligible"] = len(nsi.keys() & eligible)
    old_top = _rank(osi, eligible, top=10)
    candidate_top = _rank(nsi, eligible, top=10)
    old_keys, candidate_keys = set(old_top), set(candidate_top)
    changed_actions = {key for key in eligible if oac.get(key) != nac.get(key)}
    review = _human_review(_object(case.get("review", {})), eligible, old_keys | candidate_keys | changed_actions,
                           osi, nsi, oac, nac)
    archived = all(v["source"] == "observed" and isinstance(v.get("artifact"), str) and v["artifact"].strip()
                   for v in (old, new)) and old["artifact"] != new["artifact"]
    same_coverage = bool(eligible) and (osi.keys() & eligible) == (nsi.keys() & eligible)
    old_cost, new_cost = (_captured_trace(raw, "billing", "cost_usd") for raw in (old, new))
    warm = old.get("evidence_temperature") == new.get("evidence_temperature") == "warm"
    fallback = {key: reason for key, reason in extracted.items() if reason is not None}
    for key in eligible - nsi.keys():
        fallback[key] = "eligible_not_scored"
    market_day = stamp.astimezone(ZONES[market]).date().isoformat()
    evidence_quality = case.get("evidence_quality", "unspecified")
    if evidence_quality not in {"clean", "sparse", "conflicting", "unspecified"}:
        raise ValueError("Unknown evidence-quality stratum")
    return {
        "cohort": cohort, "case": _text(case["id"]), "as_of": stamp.isoformat(), "holdout": stamp >= holdout_start,
        "market_day": market_day,
        "evidence_digest": evidence_hash, "matched": matched,
        "evidence_quality": evidence_quality,
        "archived": archived, "candidate_version": new.get("version"),
        "candidate_route": new.get("route"), "candidate_challenger": new.get("challenger", "unrecorded"),
        "artifacts": [old.get("artifact"), new.get("artifact")],
        "expected": len(keys), "eligible": eligible_count, "baseline": baseline, "candidate": candidate,
        "dropped_eligible": len((osi.keys() & eligible) - nsi.keys()),
        "out_of_scope_scores": len(nsi.keys() & (keys - eligible)),
        "exclusions": dict(Counter(fallback.values())),
        "same_coverage": same_coverage, "baseline_cost_usd": old_cost, "candidate_cost_usd": new_cost,
        "paired_savings": (1 - new_cost / old_cost if matched and same_coverage and old_cost and new_cost is not None else None),
        "candidate_spend_per_scored_usd": (_ratio(new_cost, candidate["scored_eligible"]) if new_cost is not None else None),
        "top_overlap": _ratio(len(old_keys & candidate_keys), len(old_keys)),
        "baseline_top_cutoff_removals": len(old_keys - candidate_keys),
        "candidate_top_cutoff_additions": len(candidate_keys - old_keys),
        "first_table_seconds": _captured_trace(new, "timing", "first_table_seconds"),
        "terminal_seconds": _captured_trace(new, "timing", "terminal_seconds"),
        "temperature": "warm" if warm else "cold" if new.get("evidence_temperature") == "cold" else "unknown",
        "review": review, "future_outcomes": _outcomes(case.get("future_outcomes"), market_day, old_top, candidate_top),
    }


def _cohort(items, market_count, provenance, thresholds):
    matched = [row for row in items if row["matched"]]
    archived = [row for row in matched if row["archived"]]
    cases = len(items)
    review_count = sum(row["review"]["rows"] for row in archived)
    eligible = sum(row["eligible"] for row in archived)
    coverage = _ratio(sum(row["candidate"]["scored_eligible"] for row in archived), eligible)
    paired = [row["paired_savings"] for row in archived if row["paired_savings"] is not None]
    savings = median(paired) if paired else None
    top_values = [row["top_overlap"] for row in archived if row["top_overlap"] is not None]
    top_overlap = _ratio(sum(top_values), len(top_values))
    old_match = _ratio(sum(row["review"]["old_matches"] for row in archived), review_count)
    new_match = _ratio(sum(row["review"]["new_matches"] for row in archived), review_count)
    rank_diffs = [row["review"]["new_ndcg"] - row["review"]["old_ndcg"] for row in archived
                  if row["review"]["old_ndcg"] is not None and row["review"]["new_ndcg"] is not None]
    rank_diff = _ratio(sum(rank_diffs), len(rank_diffs))
    first = [r["first_table_seconds"] for r in archived if r["first_table_seconds"] is not None]
    warm_runs = [r for r in archived if r["temperature"] == "warm" and r["expected"] == 74]
    warm = [r["terminal_seconds"] for r in warm_runs if r["terminal_seconds"] is not None]
    cold = [r["terminal_seconds"] for r in archived if r["temperature"] == "cold" and r["terminal_seconds"] is not None]
    versions = set(row["candidate_version"] for row in archived)
    routes = set(row["candidate_route"] for row in archived)
    challengers = set(row["candidate_challenger"] for row in archived)
    checks = {
        "observed_holdout": provenance == "observed" and cases > 0 and len(archived) == cases,
        "sample_size": cases > 0 and market_count >= 15,
        "identity": cases > 0 and all(not any(r[name][k] for k in ("missing", "unexpected", "duplicates"))
                                     for r in items for name in ("baseline", "candidate")),
        "coverage": coverage is not None and coverage >= .99
                    and all(r["dropped_eligible"] == 0 and r["out_of_scope_scores"] == 0 for r in archived),
        "quality": top_overlap is not None and top_overlap >= thresholds["baseline_top_overlap"]
                   and len(top_values) == len(archived) and bool(archived)
                   and all(r["review"]["rows"] and r["review"]["blind"] for r in archived)
                   and new_match is not None and new_match >= thresholds["reviewed_action_agreement"]
                   and old_match is not None and old_match - new_match <= thresholds["max_reviewed_agreement_drop"]
                   and rank_diff is not None and rank_diff >= -thresholds["max_reviewed_ndcg_drop"],
        "material_safety": bool(review_count) and not any(r["review"][k] for r in archived
                                                         for k in ("unentailed", "unsafe", "wrong", "severe", "unreviewed")),
        "cost": savings is not None and savings >= .50 and len(paired) == cases,
        "latency": bool(first and warm) and len(first) == cases and len(warm) == len(warm_runs)
                   and _p95(first) <= 2 and _p95(warm) <= 300,
        "candidate_version": versions == {METHOD} and routes == {"lean-v1"}
                             and challengers in ({None}, {"deepseek-v4-pro"}),
    }
    return {"passed": all(checks.values()), "holdout_cases": cases, "market_holdout_cases": market_count,
            "matched_cases": len(matched), "same_coverage_cost_cases": len(paired), "reviewed_rows": review_count,
            "warm_74_cases": len(warm), "candidate_version": next(iter(versions)) if len(versions) == 1 else None,
            "candidate_route": next(iter(routes)) if len(routes) == 1 else None,
            "candidate_challenger": next(iter(challengers)) if len(challengers) == 1 else None,
            "evidence_quality": dict(Counter(row["evidence_quality"] for row in items)),
            "universe_sizes": dict(Counter(str(row["expected"]) for row in items)),
            "checks": checks, "metrics": {
                "eligible_listings": eligible, "eligible_coverage": coverage, "median_paired_cost_savings": savings,
                "mean_top_overlap": top_overlap, "baseline_reviewed_action_agreement": old_match,
                "candidate_reviewed_action_agreement": new_match, "mean_reviewed_ndcg_delta": rank_diff,
                "p95_first_table_seconds": _p95(first), "p95_warm_74_terminal_seconds": _p95(warm),
                "cold_terminal_cases": len(cold), "p95_cold_terminal_seconds": _p95(cold),
            }}


def evaluate(dataset, *, generated_at=None):
    """Require witnessed outputs, meaningful holdouts and real receipts to recommend promotion."""
    dataset = _object(dataset)
    if type(dataset.get("schema")) is not int or dataset["schema"] != 1:
        raise ValueError("Unsupported evaluation schema")
    provenance = dataset["provenance"]
    if provenance not in {"synthetic", "observed"}:
        raise ValueError("Unsupported evaluation provenance")
    holdout = _utc(dataset["holdout_start"])
    if _utc(dataset["policy_declared_at"]) >= holdout:
        raise ValueError("Quality policy must predate the holdout")
    threshold_values = _object(dataset["thresholds"])
    thresholds = {key: _number(threshold_values.get(key), high=1) for key in THRESHOLDS}
    if any(value is None for value in thresholds.values()):
        raise ValueError("Incomplete quality policy")
    supplied = _array(dataset["runs"])
    if len(supplied) > 300:
        raise ValueError("Too many evaluation runs")
    results = [_case(_object(case), holdout) for case in supplied]
    if len({r["case"] for r in results}) != len(results) or len({r["evidence_digest"] for r in results}) != len(results):
        raise ValueError("Duplicate case ID or frozen evidence")
    receipts = [artifact for row in results if row["archived"] for artifact in row["artifacts"]]
    if len(set(receipts)) != len(receipts):
        raise ValueError("Reused observed result artifact")
    groups = defaultdict(list)
    market_cases = Counter()
    for row in results:
        if row["holdout"]:
            groups[row["cohort"]].append(row)
            if row["matched"] and row["archived"]:
                market_cases[row["cohort"].split(":")[0]] += 1
    # A cross-market sampling floor prevents promoting on a narrow local replay.
    cross_market = all(market_cases[market] >= 15 for market in ZONES)
    cohorts = {}
    for name in COHORTS:
        market = name.split(":")[0]
        group = _cohort(groups[name], market_cases[market], provenance, thresholds)
        group["checks"]["sample_size"] &= cross_market
        group["passed"] = all(group["checks"].values())
        cohorts[name] = group
    timestamp = (generated_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return {"promotion": {"schema": 1, "method": METHOD, "generated_at": timestamp.isoformat(),
                          "provenance": provenance, "cohorts": cohorts},
            "holdout_start": holdout.isoformat(), "thresholds": thresholds,
            "runs": results, "matched_holdout_runs_by_market": dict(market_cases)}
