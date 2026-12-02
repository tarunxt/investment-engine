"""Reuse fully validated Threats decisions from an identical frozen packet."""

from dataclasses import asdict

from sqlalchemy import select

from app.domains.jobs.models import Job
from app.domains.runs.models import RunJob

from . import storage, threat_protocol
from .market_policy import threat_stage4
from .threat_output import project
from .universe import digest

REUSABLE = frozenset(("verified", "inconclusive", "reviewed_no_material_event"))
VERSION = 1


def scope(revision, workflow, target):
    return digest([VERSION, revision.manifest["market"], revision.manifest["as_of"], target,
                  asdict(threat_stage4(workflow.portfolio, workflow.user_id)), threat_protocol.response_schema()])


def fingerprints(revision, packet, batches):
    instruments = {row["listing"]: (row.get("isin"), row.get("identity")) for row in revision.manifest["stocks"]}
    hashes = []
    for targets, prompt in batches:
        references = set()
        for key, codes in targets.items():
            for code in codes:
                references.update(packet["matrix"][key][code])
                references.update(threat_protocol.issuer_anchors(packet, key, code))
        # The first prompt line is solely the local revision ID. Every decision
        # instruction and the complete referenced source metadata remains keyed.
        hashes.append(digest([prompt.partition("\n")[2], {key: instruments[key] for key in targets},
                              packet.get("exposure_required"),
                              {sid: packet["sources"][sid] for sid in sorted(references) if sid in packet["sources"]}]))
    return hashes


async def find(db, workflow, revision, packet, cache_scope, candidates):
    if not candidates:
        return {}
    data = storage.Stage.summary_json
    attempts = (await db.scalars(select(storage.Stage).join(storage.Workflow).where(
        storage.of_kind("attempt"), storage.Stage.workflow_id != workflow.id,
        storage.Workflow.user_id == workflow.user_id, storage.Workflow.portfolio == workflow.portfolio,
        data["settings"]["threat_reuse_scope"].as_string() == cache_scope,
        storage.Stage.run_id.is_not(None), storage.Stage.status.in_(("completed", "partial", "unassessed")),
    ).order_by(storage.Stage.id.desc()).limit(30))).all()
    if not attempts:
        return {}
    jobs = await db.execute(select(RunJob.run_id, Job).join(Job, Job.id == RunJob.job_id).where(
        RunJob.run_id.in_([attempt.run_id for attempt in attempts]), RunJob.stage == 1,
        Job.user_id == workflow.user_id, Job.auto_rebalance_portfolio == workflow.portfolio,
        Job.status == "completed",
    ).order_by(Job.id.desc()))
    originals = {attempt.run_id: attempt.summary_json["settings"] for attempt in attempts}
    result = {}
    for run_id, job in jobs:
        stored = originals[run_id]
        index = (job.request_context_json or {}).get("scorecard_batch", {}).get("threat_batch")
        batch_hashes = stored.get("threat_batch_fingerprints", ())
        if type(index) is not int or not 0 <= index < len(batch_hashes):
            continue
        fingerprint = batch_hashes[index]
        targets = candidates.get(fingerprint)
        if (not targets or fingerprint in result or stored["threat_batches"][index] != targets
                or stored["targets"] != [{"provider": job.provider, "model": job.model}]
                or fingerprints(revision, packet, [(targets, job.prompt)])[0] != fingerprint):
            continue
        base = {**packet, "targets": targets}
        replay = project(revision.manifest, [(job, 0, sorted(targets), [], base)])
        states = {row["listing"]: row.get("category_assessments", {}) for row in replay["rows"]}
        if all(states.get(key, {}).get(code, {}).get("status") in REUSABLE
               for key, codes in targets.items() for code in codes):
            result[fingerprint] = {"job_id": job.id, "response_sha256": digest(job.response or ""),
                                   "targets": targets}
        if len(result) == len(candidates):
            break
    return result


async def observations(db, records, packet, owner, portfolio):
    if not records:
        return []
    jobs = {job.id: job for job in (await db.scalars(select(Job).where(
        Job.id.in_([record["job_id"] for record in records]), Job.user_id == owner,
        Job.auto_rebalance_portfolio == portfolio, Job.status == "completed",
    ))).all()}
    return [(job, 0, sorted(record["targets"]), [], {**packet, "targets": record["targets"], "threat_protocol": 1})
            for record in records if (job := jobs.get(record["job_id"]))
            and digest(job.response or "") == record["response_sha256"]]
