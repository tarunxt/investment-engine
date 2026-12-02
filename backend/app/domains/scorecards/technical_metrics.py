"""Owner-scoped runtime and cost observations from persisted Technical outputs."""
from collections import defaultdict

from sqlalchemy import select

from . import storage
from .bottom_metrics import counters, number, quantiles


def measured(records):
    groups = defaultdict(list)
    rows = []
    for record in records:
        counts = record["counts"] if isinstance(record["counts"], dict) else {}
        archive = counts.get("market_archive")
        archive = archive if isinstance(archive, dict) else {}
        hits = number(archive.get("bar_hits"))
        requested = number(archive.get("bars_requested"))
        state = "Unmetered"
        if requested is not None and requested > 0 and hits is not None and hits <= requested:
            state = "Warm" if hits == requested else "Mixed" if hits else "Cold"
        timing = counts.get("timing")
        timing = timing if isinstance(timing, dict) else {}
        evidence = number(timing.get("evidence_seconds"))
        scoring = number(timing.get("score_seconds"))
        ready = evidence + scoring if evidence is not None and scoring is not None else None
        cost = record["cost"] if isinstance(record["cost"], dict) else {}
        row = {
            "output_id": record["id"], "sequence": record["sequence"], "status": record["status"],
            "cache": state, "expected": number(counts.get("expected")),
            "complete": number(counts.get("complete")), "provisional": number(counts.get("provisional")),
            "stage4_scored": number(counts.get("stage4_scored")),
            "evidence_seconds": evidence, "calculation_seconds": scoring, "processing_seconds": ready,
            "jobs": number(record["jobs"]),
            "work": cost.get("work") or ("Evidence" if record["jobs"] == 0 else "Unclassified model work"),
            "estimated_model_usd": number(cost.get("estimated_usd")),
            "reused_grades": number(counts.get("legacy_reused")) or 0,
            "bar_hits": hits, "bars_requested": requested,
            "public_requests": sum(counters({key: value for key, value in archive.items()
                                           if key in ("public_archive_http_requests", "public_action_http_requests",
                                                      "supplemental_history_requests")}).values()) if archive else None,
        }
        if row["jobs"] == 0:
            row["estimated_model_usd"] = 0
        rows.append(row)
        groups[state].append(row)
    summary = []
    for name, observations in sorted(groups.items()):
        def total(field):
            values = [row[field] for row in observations if row[field] is not None]
            return sum(values) if values else None
        summary.append({
            "cache": name, "outputs": len(observations),
            "processing_seconds": quantiles([row["processing_seconds"] for row in observations]),
            "evidence_seconds": quantiles([row["evidence_seconds"] for row in observations]),
            "expected": total("expected"), "complete": total("complete"), "provisional": total("provisional"),
            "jobs": total("jobs"), "estimated_model_usd": total("estimated_model_usd"),
            "outputs_without_cost_estimate": sum(row["estimated_model_usd"] is None for row in observations),
            "reused_grades": total("reused_grades"), "public_requests": total("public_requests"),
        })
    return {"samples": len(rows), "summary": summary, "rows": rows}


async def report(db, owner, portfolio, limit):
    stage = storage.Stage
    result = stage.summary_json["result"]
    query = select(
        stage.id.label("id"), storage.Workflow.sequence, stage.status,
        result["technical_counts"].label("counts"), result["jobs"].label("jobs"),
        result["technical_model_cost"].label("cost"),
    ).select_from(stage).join(storage.Workflow).where(
        storage.Workflow.user_id == owner, storage.Workflow.portfolio == portfolio,
        storage.of_kind("attempt"), stage.summary_json["card"].as_string() == "technical",
        stage.status.in_(("completed", "partial", "unassessed")),
    ).order_by(stage.id.desc()).limit(limit)
    records = (await db.execute(query)).mappings().all()
    return {"portfolio": portfolio, "sample_limit": limit, **measured(records)}
