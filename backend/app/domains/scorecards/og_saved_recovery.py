"""Recheck a saved rule-only result while keeping its original receipts."""

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import select

from app.domains.auth.models import ActivityLog
from app.domains.runs.workflow_events import record
from . import csv_scorecard, run_parameter_work, storage
from .csv_scorecard_runs import save_attempt
from .csv_scorecard_themes import THEMES
from .run_parameter_coverage import assess
from .universe import digest
from .us_merge_identity import corrected_manifest

RESOURCE = "og-saved-input-recovery"
RULES = {csv_scorecard.CARD, *THEMES}
TERMINAL = {"completed", "partial"}
log = logging.getLogger(__name__)


async def previous_job(db, parent):
    return await db.scalar(select(ActivityLog).where(ActivityLog.user_id == parent.user_id,
        ActivityLog.resource_type == RESOURCE, ActivityLog.resource_id == parent.id).order_by(ActivityLog.id.desc()).limit(1))


async def eligible_final(db, parent, source):
    if parent.status not in TERMINAL or not run_parameter_work.managed(source.manifest):
        return None
    params = source.manifest.get("run_parameters") or {}
    if not params.get("csv") or not assess(source.manifest, params["rows"])["unavailable"]:
        return None
    final = await storage.latest_final(db, parent.user_id, parent.portfolio, parent.sequence)
    if not final or final.data["revision_id"] != source.id or final.result_json.get("pending_cards"):
        return None
    attempts = set(final.result_json.get("attempts", ()))
    return final if attempts and attempts <= RULES else None


async def eligible_corrected(db, parent, source):
    if parent.status not in TERMINAL or source.manifest.get("market") != "us":
        return None
    final = await storage.latest_final(db, parent.user_id, parent.portfolio, parent.sequence)
    if not final or final.data["revision_id"] == source.id or final.result_json.get("pending_cards"):
        return None
    if set(final.result_json.get("attempts", ())) != RULES:
        return None
    original = await storage.lookup(db, parent.user_id, parent.portfolio, "revision",
                                    final.data["revision_id"], sequence=parent.sequence)
    manifest = corrected_manifest(original.manifest, source.manifest) if original else None
    return (final, original, manifest) if manifest else None


def public(job):
    data = json.loads(job.details)
    return {"id": job.id, **{key: data[key] for key in ("status", "final_id", "revision_id", "missing", "retry_at", "error") if key in data}}


async def status(db, base, source):
    parent = await db.get(storage.Workflow, base.row.workflow_id)
    if parent.status not in TERMINAL:
        return None
    job = await previous_job(db, parent)
    available = bool(await eligible_final(db, parent, source) or await eligible_corrected(db, parent, source))
    return {"available": available, **(public(job) if job else {})} if available or job else None


async def queue(db, parent, base, source):
    from .screener_runs import FINISHED, PENDING

    previous = await previous_job(db, parent)
    if previous and previous.action != FINISHED:
        return public(previous)
    final = await eligible_final(db, parent, source)
    replay = await eligible_corrected(db, parent, source) if not final else None
    if replay:
        final, original, _ = replay
    if not final:
        raise HTTPException(409, "This run has no partially assessed, saved rule-only final or verified corrected revision to recover.")
    job = ActivityLog(user_id=parent.user_id, resource_id=parent.id, resource_type=RESOURCE, action=PENDING,
                      details=json.dumps(dict(status="queued", saved_rule_repair=True, base_id=base.id,
                                              source_id=source.id, previous_final_id=final.id,
                                              **({"corrected_from": original.id} if replay else {}))))
    db.add(job)
    await db.flush()
    record(db, parent.id, "parameters.saved_recheck_requested", "parameters", revision_id=source.id, final_id=final.id)
    return public(job)


async def save_result(db, parent, base, source, final, rows, coverage, cutoff, *, original=None, replay_manifest=None):
    from .router import Finalize, build_final
    from .screener_parameters_routes import save_capture

    previous = final.result_json
    old_source = original or source
    csv = old_source.manifest["run_parameters"]["csv"]
    if replay_manifest is not None:
        replay_manifest = {**replay_manifest, "identity_replay_from": old_source.id}
    revision = await save_capture(db, base, csv["filename"], None, cutoff.isoformat(), rows,
                                  source="Verified saved run and historical recovery" if original else csv["source"], content_hash=digest([source.id, rows, coverage]),
                                  input_coverage=coverage, repair_revision=source.id, manifest_base=replay_manifest)
    attempts = {}
    for card, attempt_id in previous["attempts"].items():
        attempt = await storage.lookup(db, parent.user_id, parent.portfolio, "attempt", attempt_id, sequence=parent.sequence)
        if not attempt or attempt.data["revision_id"] != old_source.id or attempt.data["card"] != card:
            raise ValueError("The original rule scorecard receipt could not be verified.")
        result = await save_attempt(db, parent, storage.Document(revision.row, card), card, attempt.data["settings"],
                                    recovered_from=attempt.id)
        attempts[card] = result["id"]
    policy = previous["policy"]
    request = Finalize(sequence=parent.sequence, attempts=attempts, weights=policy["weights"],
                       actions=policy.get("actions"), factors=policy.get("factors", {}),
                       investor_profile=policy.get("investor_profile"), formula_version=policy.get("formula_version"),
                       redistribute_unavailable=policy.get("redistribute_unavailable", False),
                       selected_cards=previous.get("selected_cards"))
    recalculated = await build_final(parent.portfolio, revision.id, request, db, SimpleNamespace(id=parent.user_id))
    stage = await db.scalar(select(storage.Stage).where(storage.Stage.workflow_id == parent.id, storage.Stage.stage == "actionables"))
    summary = (stage.summary_json or {}) if stage else {}
    frozen = summary.get("frozen_final") or {}
    if stage and frozen.get("final_id") == final.id:
        partial = any(row["status"] != "Complete" for row in recalculated["rows"])
        stage.status = "partial" if partial else "completed"
        stage.summary_json = {**summary, "prior_frozen_final": summary.get("prior_frozen_final", frozen),
                              "frozen_final": {**frozen, "final_id": recalculated["id"]},
                              "run_status": f"Final saved with {coverage['ready']}/{coverage['expected']} required inputs."}
    return revision.id, recalculated["id"]


async def execute_job(sessions, record_id, owner, data):
    from .router import workflow
    from .screener_parameters_routes import base_revision, latest_for_source
    from .screener_runs import FINISHED, PENDING, RUNNING

    async with sessions() as db:
        row = await db.get(ActivityLog, record_id)
        parent = await db.get(storage.Workflow, row.resource_id) if row else None
        if not parent or parent.user_id != owner:
            return
        portfolio, sequence = parent.portfolio, parent.sequence
        source = await storage.lookup(db, owner, portfolio, "revision", data["source_id"], sequence=sequence)
        current = source is not None and parent.status in TERMINAL
        replay = await eligible_corrected(db, parent, source) if current and data.get("corrected_from") else None
        if data.get("corrected_from") and (not replay or replay[1].id != data["corrected_from"]):
            current = False
    rows, coverage, error = {}, {"unavailable": []}, None
    if current:
        original = replay[1] if replay else source
        manifest = replay[2] if replay else source.manifest
        params = original.manifest["run_parameters"]
        capture = {**params["csv"], "rows": params["rows"]}
        cutoff = datetime.fromisoformat(capture["data_as_of"])
        initial = assess(manifest, params["rows"])
        coverage = initial
        try:
            async with asyncio.timeout(135):
                rows, reasons = await run_parameter_work.prepare(sessions, owner, manifest, capture,
                                                                 data.get("collected", {}), cutoff)
                coverage = assess(manifest, rows, reasons)
        except Exception as exc:
            log.warning("Could not refresh saved rule inputs for run %s", sequence, exc_info=True)
            error = f"The verified history check was incomplete ({type(exc).__name__})."
            if replay:
                rows = run_parameter_work.initial_rows(manifest, capture, data.get("collected", {}), cutoff)
                coverage = assess(manifest, rows)
    missing = len(coverage["unavailable"])
    async with sessions.begin() as db:
        parent = await workflow(db, owner, portfolio, sequence)
        job = await db.get(ActivityLog, record_id, with_for_update=True)
        if not job or job.action != RUNNING or json.loads(job.details).get("token") != data["token"]:
            return
        base = await base_revision(db, owner, portfolio, sequence)
        latest = await latest_for_source(db, base)
        corrected = await eligible_corrected(db, parent, latest) if data.get("corrected_from") else None
        final = corrected[0] if corrected else await eligible_final(db, parent, latest)
        if not current or latest.id != source.id or not final or final.id != data["previous_final_id"]:
            job.action, job.details = FINISHED, json.dumps({**data, "status": "cancelled"})
            return
        attempt = data["attempts"]
        if missing and attempt <= len(run_parameter_work.RETRY_DELAYS):
            due = datetime.now(timezone.utc) + timedelta(seconds=run_parameter_work.RETRY_DELAYS[attempt - 1])
            job.action, job.details = PENDING, json.dumps({**data, "status": "queued", "retry_at": due.isoformat(),
                                                          "missing": missing, "collected": rows or data.get("collected", {})})
            record(db, parent.id, "parameters.recovery_retry", "parameters", revision_id=source.id,
                   attempt=attempt, missing=missing, retry_at=due.isoformat())
            return
        outcome = {"status": "unchanged", "missing": len(initial["unavailable"]), "error": error}
        if rows:
            old_missing = {item["listing"] for item in initial["unavailable"]}
            new_missing = {item["listing"] for item in coverage["unavailable"]}
            if new_missing < old_missing or (corrected and rows):
                try:
                    async with db.begin_nested():
                        revision_id, final_id = await save_result(db, parent, base, latest, final, rows, coverage, cutoff,
                            original=corrected[1] if corrected else None, replay_manifest=corrected[2] if corrected else None)
                except (ValueError, HTTPException) as exc:
                    outcome["error"] = str(exc.detail if isinstance(exc, HTTPException) else exc)
                else:
                    outcome = dict(status="completed", missing=missing, revision_id=revision_id, final_id=final_id)
        job.action, job.details = FINISHED, json.dumps({**outcome, "previous_final_id": final.id})
        record(db, parent.id, "parameters.saved_recheck_finished", "parameters", prior_final_id=final.id, **outcome)
