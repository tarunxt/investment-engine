"""Export one matched Rebalance pair from existing records using a read-only database session."""
import argparse
import asyncio
import json
from math import isfinite
from pathlib import Path
import sys

from sqlalchemy import select, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.domains.scorecards import storage
from app.domains.scorecards.rebalance_evaluation import METHOD
from app.domains.scorecards.universe import digest


PORTFOLIOS = {"india": "india", "indmoney_us": "us"}


def original_settings(doc):
    if (not doc or doc.data.get("card") != "rebalance" or doc.row.status not in {"completed", "partial", "unassessed"}
            or doc.data.get("data_recovery") or doc.data.get("recovered_from")):
        raise ValueError("Select a terminal original Rebalance attempt.")
    settings = doc.data["settings"]
    result = doc.result_json or {}
    if (settings.get("parent") or result.get("recovered_from") or result.get("rebalance_version") != 2
            or not result.get("rows")):
        raise ValueError("Select an unmodified shared Rebalance result.")
    return settings


async def usage_snapshot(db, owner, job_ids, *, verified_no_calls=False, artifact=None):
    from app.domains.api_usage.models import ApiUsageAttemptEvent

    if not job_ids:
        return None, []
    usage = ApiUsageAttemptEvent
    rows = (await db.scalars(select(usage).where(usage.user_id == owner, usage.job_id.in_(job_ids))
                             .order_by(usage.started_at, usage.event_id))).all()
    starts = {row.attempt_id for row in rows if row.event_kind == "started"}
    finished = [row for row in rows if row.event_kind == "finished"]
    telemetry = [{"event": row.event_id, "job": row.job_id, "provider": row.actual_provider, "model": row.actual_model,
                  "phase": row.phase, "status": row.status, "reported_usage": row.reported_usage,
                  "estimated_cost_usd": row.tariff_estimated_cost_usd,
                  "provider_billed_cost_usd": row.provider_billed_cost_usd} for row in finished]
    amounts = [row.provider_billed_cost_usd for row in finished]
    if verified_no_calls and not rows and artifact:
        return {"receipt": "no-provider-calls:" + digest({"artifact": artifact, "jobs": sorted(job_ids)}),
                "cost_usd": 0.0}, telemetry
    if (not finished or starts != {row.attempt_id for row in finished} or set(job_ids) != {row.job_id for row in finished}
            or not all(value is not None and isfinite(value) and value >= 0 for value in amounts)
            or any(row.duplicate_of_attempt_id or row.tool_tariff_estimated_cost_usd or row.tool_provider_billed_cost_usd
                   for row in finished)):
        return None, telemetry
    return {"receipt": "provider-events:" + digest(sorted(row.event_id for row in finished)),
            "cost_usd": sum(amounts)}, telemetry


async def export_pair(db, owner, portfolio, baseline_id, candidate_id):
    from app.domains.scorecards.rebalance_readiness import supported_listings

    if baseline_id == candidate_id:
        raise ValueError("Select two distinct attempts.")
    baseline = await storage.lookup(db, owner, portfolio, "attempt", baseline_id)
    candidate = await storage.lookup(db, owner, portfolio, "rebalance_observation", candidate_id)
    old_settings = original_settings(baseline)
    isolated = candidate is not None
    if isolated:
        if candidate.data.get("baseline_id") != baseline_id or not candidate.result_json:
            raise ValueError("Select a terminal research observation for this baseline.")
        new_settings = candidate.data["settings"]
    else:
        candidate = await storage.lookup(db, owner, portfolio, "attempt", candidate_id)
        new_settings = original_settings(candidate)
    old_policy = old_settings.get("rebalance_policy") or {}
    new_policy = new_settings.get("rebalance_policy") or {}
    market = PORTFOLIOS[portfolio]
    if (old_policy.get("mode") not in {None, "shadow"} or new_policy.get("mode") not in {"candidate", "observe"}
            or new_policy.get("version") != METHOD or new_policy.get("route") != "lean-v1"
            or new_policy.get("market") != market
            or new_policy.get("challenger_model") not in {None, "deepseek-v4-pro"}):
        raise ValueError("Select an incumbent and an observed lean candidate.")
    revision_id = baseline.data["revision_id"]
    packet_id = old_settings.get("packet_id")
    workflow_id = baseline.row.workflow_id
    if (candidate.data["revision_id"] != revision_id or candidate.row.workflow_id != workflow_id
            or not packet_id or packet_id != new_settings.get("packet_id")):
        raise ValueError("The attempts must share a revision, workflow and frozen research packet.")
    revision = await storage.lookup(db, owner, portfolio, "revision", revision_id, card="rebalance")
    packet = await storage.lookup(db, owner, portfolio, "packet", packet_id)
    if (not revision or not packet or revision.row.workflow_id != workflow_id or packet.row.workflow_id != workflow_id
            or packet.data.get("revision_id") != revision_id):
        raise ValueError("The matched evidence is unavailable.")
    manifest, research = revision.manifest, packet.data["research"]
    strategy = manifest.get("strategy")
    if strategy not in {"og", "bfs"} or strategy != new_policy.get("strategy") or manifest.get("market") != market:
        raise ValueError("The candidate configuration differs from the frozen market or strategy.")
    supported = supported_listings(research)
    evidence = {"manifest": manifest, "research": research, "scoreability": {
        stock["listing"]: None if stock["listing"] in supported else "no_eligible_factor_evidence"
        for stock in manifest["stocks"]}}
    evidence_digest = digest(evidence)
    pair = {"id": f"{market}-revision-{revision_id}", "market": market, "strategy": strategy,
            "evidence": evidence, "telemetry": {}}
    for name, doc in (("baseline", baseline), ("candidate", candidate)):
        result = doc.result_json
        prefix = "rebalance-observation" if name == "candidate" and isolated else "rebalance-attempt"
        variant = {"source": "observed", "artifact": f"{prefix}:{doc.id}",
                   "evidence_digest": evidence_digest, "rows": result["rows"]}
        if name == "candidate":
            variant.update(version=new_policy["version"], route=new_policy["route"],
                           challenger=new_policy.get("challenger_model"))
        billing, usage = await usage_snapshot(
            db, owner, set(result.get("job_ids", [])),
            verified_no_calls=isolated and name == "candidate" and doc.data.get("no_provider_calls") is True,
            artifact=variant["artifact"],
        )
        if billing:
            variant["billing"] = billing
        pair[name] = variant
        pair["telemetry"][name] = usage
    return pair


async def _read(args):
    from app.infrastructure.database.session import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        return await export_pair(db, args.owner, args.portfolio, args.baseline, args.candidate)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True, type=int)
    parser.add_argument("--portfolio", required=True, choices=PORTFOLIOS)
    parser.add_argument("--baseline", required=True, type=int)
    parser.add_argument("--candidate", required=True, type=int)
    args = parser.parse_args(argv)
    if min(args.owner, args.baseline, args.candidate) < 1:
        parser.error("Owner and attempt IDs must be positive.")
    try:
        print(json.dumps(asyncio.run(_read(args)), indent=2, allow_nan=False, sort_keys=True))
    except (KeyError, TypeError, ValueError) as exc:
        parser.exit(2, f"Rebalance export rejected this pair ({type(exc).__name__}).\n")


if __name__ == "__main__":
    main()
