"""Evaluate Threats variants on reviewed, frozen evidence with zero provider calls.

Run from backend with `python -m scripts.replay_threats corpus.json`. Each case
has a frozen manifest, a production-shaped packet, independently reviewed labels,
and named variants with archived jobs (or an empty list for deterministic only).
Case `split` is either `development` or `holdout`.
"""

import argparse
import json
import math
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

from app.domains.scorecards.threat_coverage import CODES
from app.domains.scorecards.threat_output import project


def _rate(numerator, denominator):
    return round(numerator / denominator, 6) if denominator else None


def _labels(case, keys):
    labels = {}
    for label in case["labels"]:
        cell = label["listing"], label["category"]
        status = label["status"]
        if (cell[0] not in keys or cell[1] not in CODES or cell in labels
                or status not in {"material", "clear", "unknown"}
                or label.get("critical") and status != "material"):
            raise ValueError(f"Invalid independently reviewed label for {cell!r}")
        labels[cell] = label
    return labels


def _decisions(result):
    adverse, clear = set(), set()
    for row in result["rows"]:
        for item in row["evidence"]:
            if item["Disposition"] != "Accepted":
                continue
            cell = row["listing"], "C" + str(item["Category ID"])
            (clear if item["Scenario"].strip().lower() == "clear" else adverse).add(cell)
    return adverse, clear


def _run_variant(case, variant):
    manifest, packet = case["manifest"], case["packet"]
    jobs, costs = [], []
    for job in variant["jobs"]:
        arch = job.get("packet", packet)
        assigned = job.get("listings", list(arch["targets"]))
        archived = SimpleNamespace(id=job["id"], response=job.get("response"),
                                   status=job["status"], error_message=job.get("error_message"),
                                   prompt=job.get("prompt"))
        jobs.append((archived, job.get("slot", 0), assigned, [], arch))
        cost = job.get("model_cost_usd")
        if cost is not None and (type(cost) not in (int, float) or not math.isfinite(cost) or cost < 0):
            raise ValueError("Model cost must be a non-negative, finite USD amount or null")
        costs.append(cost)
    started = perf_counter()
    result = project(manifest, jobs, fact_packet=packet)
    projection_ms = (perf_counter() - started) * 1000
    adverse, clear = _decisions(result)
    return result, adverse, clear, costs, projection_ms


def evaluate(cases):
    """Return reproducible coverage/accuracy and recorded costs by market and split."""
    totals = {}
    for case in cases:
        manifest = case["manifest"]
        market, split = manifest["market"], case["split"]
        if market not in {"india", "us"} or split not in {"development", "holdout"}:
            raise ValueError("Each case needs a supported market and an explicit development or holdout split")
        keys = [row["listing"] for row in manifest["stocks"]]
        if len(keys) != len(set(keys)):
            raise ValueError("Evaluation requires a canonical, deduplicated frozen manifest")
        labels = _labels(case, set(keys))
        material = {cell for cell, label in labels.items() if label["status"] == "material"}
        critical = {cell for cell in material if labels[cell].get("critical")}
        for name, variant in case["variants"].items():
            result, adverse, clear, costs, projection_ms = _run_variant(case, variant)
            row_keys = [row["listing"] for row in result["rows"]]
            metrics = totals.setdefault((market, split, name), {
                "cases": 0, "manifest_rows": 0, "displayed_rows": 0, "row_order_mismatches": 0,
                "returned_cells": 0, "assigned_cells": 0, "verified_cells": 0, "scored_rows": 0,
                "material_labels": 0, "critical_labels": 0, "material_hits": 0, "labelled_adverse": 0,
                "false_clear": 0, "unlabelled_adverse": 0, "unlabelled_clear": 0, "critical_misses": [],
                "historical_model_jobs": 0, "cost_receipts": 0, "recorded_cost_usd": 0,
                "projection_ms": [], "placeholder_ms": [], "first_usable_ms": [], "terminal_ms": [],
            })
            counts = result["threat_counts"]
            metrics["cases"] += 1
            metrics["manifest_rows"] += len(keys)
            metrics["displayed_rows"] += len(row_keys)
            metrics["row_order_mismatches"] += row_keys != keys
            for field in ("returned_cells", "assigned_cells", "verified_cells"):
                metrics[field] += counts.get(field, 0)
            metrics["scored_rows"] += counts["scored"]
            metrics["material_labels"] += len(material)
            metrics["critical_labels"] += len(critical)
            metrics["material_hits"] += len(adverse & material)
            metrics["labelled_adverse"] += len(adverse & labels.keys())
            metrics["unlabelled_adverse"] += len(adverse - labels.keys())
            metrics["unlabelled_clear"] += len(clear - labels.keys())
            metrics["false_clear"] += sum(labels[cell]["status"] != "clear" for cell in clear & labels.keys())
            metrics["critical_misses"].extend([case["name"], *cell] for cell in sorted(critical - adverse))
            metrics["historical_model_jobs"] += len(costs)
            metrics["cost_receipts"] += sum(cost is not None for cost in costs)
            metrics["recorded_cost_usd"] += sum(cost for cost in costs if cost is not None)
            metrics["projection_ms"].append(projection_ms)
            for field in ("placeholder_ms", "first_usable_ms", "terminal_ms"):
                elapsed = variant.get(field)
                if elapsed is not None:
                    if type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0:
                        raise ValueError(f"Invalid archived timing {field}")
                    metrics[field].append(elapsed)

    report = []
    for (market, split, name), data in sorted(totals.items()):
        timings = {}
        for field in ("projection_ms", "placeholder_ms", "first_usable_ms", "terminal_ms"):
            times = sorted(data.pop(field))
            timings[field.removesuffix("_ms") + "_p95_ms"] = (
                round(times[math.ceil(len(times) * .95) - 1], 3) if times else None
            )
            if field != "projection_ms":
                timings[field.removesuffix("_ms") + "_timing_receipts"] = len(times)
        cost_complete = data["historical_model_jobs"] == data["cost_receipts"]
        report.append({
            "market": market, "split": split, "variant": name, **data,
            "cost_complete": cost_complete,
            "full_recorded_cost_usd": round(data["recorded_cost_usd"], 6) if cost_complete else None,
            "material_recall": _rate(data["material_hits"], data["material_labels"]),
            "material_precision": _rate(data["material_hits"], data["labelled_adverse"]),
            **timings,
            "provider_calls_during_replay": 0,
        })
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    args = parser.parse_args()
    with args.corpus.open(encoding="utf-8") as source:
        cases = json.load(source)["cases"]
    print(json.dumps(evaluate(cases), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
