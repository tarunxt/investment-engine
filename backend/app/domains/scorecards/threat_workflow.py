"""Durable, market-scoped execution of the frozen Threats scorecard."""
import asyncio
import logging
import os
import time
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import settings as app_settings
from app.core.recovery import require_equity_analysis
from app.domains.auth.models import User
from app.domains.jobs.models import Job
from app.domains.jobs.output_sources import SOURCE_CONTEXT_KIND
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, RunJob
from app.domains.runs.spend_guard import SpendLimitError, request_capacity
from app.domains.runs.use_cases.create_run import CreateRunCommand, CreateRunUseCase, RunModelTarget
from app.infrastructure.locks.redis_lock import RedisLock
from app.shared.exceptions import AppException
from app.shared.types import UserId

from . import pair_evidence, storage, threat_coverage, threat_job_cache, threat_protocol, threat_recovery, threat_spend
from .prompts import build_prompt
from .threat_output import project
from .universe import digest

log = logging.getLogger(__name__)
TERMINAL = frozenset(("completed", "partial", "failed", "cancelled"))
RETRYABLE = frozenset(("response_missing", "response_invalid", "provider_unavailable", "deadline", "pending"))
BATCH_CELLS = 16
BATCH_CHARS = 38000
MAX_BATCHES = 16
DEADLINE_SECONDS = 300
COLLECTION_SECONDS = 68
LEASE_SECONDS = 95


def enabled(portfolio):
    markets = os.getenv("CREDX_THREATS_PROTOCOL_V1", "india,indmoney_us")
    return portfolio in {value.strip() for value in markets.split(",")}


def _empty_packet(manifest, message):
    return {"threat_version": 2, "exposure_required": True, "sources": {},
            "targets": {s["listing"]: list(threat_coverage.CODES) for s in manifest["stocks"]},
            "matrix": {}, "issuer_sources": {}, "history_gaps": {}, "notices": [message]}


def _base(attempt, manifest, projection, status, *, jobs=(), planned=0, usage=None):
    rows = projection["rows"]
    work = attempt.data["threat_work"]
    done = [job for job in jobs if job.status in TERMINAL]
    measured_cost = [job.estimated_cost for job in done if job.estimated_cost is not None]
    prior_metrics = (attempt.result_json or {}).get("threat_metrics", {})
    counts = projection["threat_counts"]
    now = int(time.time())
    metrics = {"jobs_planned": planned, "jobs_terminal": len(done),
               "input_tokens": sum(job.tokens_in or 0 for job in done),
               "output_tokens": sum(job.tokens_out or 0 for job in done),
               "estimated_usd": round(sum(measured_cost), 6) if measured_cost or not planned else None,
               "cost_receipts": len(measured_cost),
               "started_at": work["started"], "deadline_at": work["deadline"],
               "collection_started_at": work.get("collection_started_at"),
               "dispatch_prepared_at": work.get("dispatch_prepared_at"),
               "first_verified_at": prior_metrics.get("first_verified_at") or (now if counts["verified_cells"] else None),
               "first_score_at": prior_metrics.get("first_score_at") or (now if counts["scored"] else None),
               "terminal_at": now if status != "processing" else None,
               "budget_paise": attempt.data["settings"].get("budget_paise"),
               "request_limit": app_settings.threats_workflow_request_limit,
               "requests_reused": len(attempt.data["settings"].get("threat_reused_batches", ())),
               **(usage or {})}
    return {**projection, "id": attempt.id, "revision_id": attempt.data["revision_id"],
            "card": "threats", "run_id": attempt.row.run_id, "status": status,
            "shared_method_version": 1, "assessment_version": 3, "threat_protocol": 1,
            "as_of": manifest["as_of"], "scored": sum(row["score"] is not None for row in rows),
            "jobs": planned, "completed": len(done), "threat_metrics": metrics,
            "source_hashes": {str(j.id): digest(j.response or "") for j in done},
            "threat_target": attempt.data["settings"]["targets"][0]}


def _set(attempt, result, phase, next_at=0):
    attempt.row.status = result["status"]
    attempt.row.summary_json = {**attempt.data, "result": result,
                                "threat_work": {**attempt.data["threat_work"], "phase": phase, "next_at": next_at}}


def _placeholder(attempt, manifest):
    projection = project(manifest, [])
    for row in projection["rows"]:
        row["reason"] = "Collecting verified Threats evidence"
        row["category_assessments"] = {code: {"status": "pending", "reason": row["reason"]}
                                       for code in threat_coverage.CODES}
    return _base(attempt, manifest, projection, "processing")


async def admit(db, user, portfolio, revision, body, *, risk_only=False):
    """Persist all rows before publishing work. The relay recovers a lost broker message."""
    if revision.manifest.get("analysis_only"):
        raise HTTPException(409, "PARTIAL / ANALYSIS-ONLY: model Threats admission is blocked")
    from .router import owned, workflow

    if len(body.targets) != 1 or body.check_pair_order:
        raise HTTPException(422, "Choose exactly one Threats model.")
    parent = None
    if body.retry_attempt_id:
        parent = await owned(db, user.id, portfolio, "attempt", body.retry_attempt_id)
        if (bool(parent.data["settings"].get("risk_only")) != risk_only or
                parent.data["card"] != "threats" or parent.data["revision_id"] != revision.id or
                not parent.result_json or parent.row.status not in ("completed", "partial", "unassessed")):
            raise HTTPException(422, "Select a finished Threats output from this Stage 2 revision.")
        if parent.data["settings"]["targets"] != [body.targets[0].model_dump()]:
            raise HTTPException(422, "Select the original Threats model for recovery.")
    wf = await workflow(db, user.id, portfolio, body.sequence)
    if wf.status == "cancelled":
        raise HTTPException(409, "This workflow was cancelled.")
    if parent is not None and parent.row.workflow_id != wf.id:
        raise HTTPException(422, "Select a Threats output from this workflow.")
    settings = {"targets": [body.targets[0].model_dump()], "parent": body.retry_attempt_id,
                "threat_protocol": 1, "evidence_only": body.evidence_only, "shared_scorecard": True,
                "estimated_budget_inr": body.estimated_budget_inr, "assignments": [], "threat_targets": {}, "risk_only": risk_only}
    if parent and parent.data["settings"].get("estimated_budget_inr") is not None:
        original_budget = parent.data["settings"]["estimated_budget_inr"]
        if body.estimated_budget_inr not in (None, original_budget):
            raise HTTPException(422, "Keep the original Threats budget when retrying its remaining assignments.")
        settings["estimated_budget_inr"] = original_budget
    try:
        budget_paise = await threat_spend.authorize(db, wf, settings["estimated_budget_inr"], evidence_only=body.evidence_only)
    except SpendLimitError as exc:
        raise HTTPException(422, str(exc)) from exc
    settings["budget_paise"] = budget_paise
    settings["estimated_budget_inr"] = budget_paise / 100 if budget_paise is not None else None
    identity = "threats/" + body.request_key
    existing = await storage.by_key(db, "attempt", identity, workflow_id=wf.id, revision_id=revision.id)
    if existing:
        if bool(existing.data["settings"].get("risk_only")) != risk_only or any(existing.data["settings"].get(key) != settings[key]
               for key in ("targets", "parent", "evidence_only", "estimated_budget_inr")):
            raise HTTPException(409, "Attempt key already names different inputs.")
        return {"id": existing.id, "run_id": existing.row.run_id}
    execution_key = digest([settings["targets"], settings["estimated_budget_inr"]])
    if parent:
        execution_key = digest([execution_key, parent.id])
    if not body.evidence_only:
        data = storage.Stage.summary_json
        matching = await db.scalar(select(storage.Stage).where(
            storage.of_kind("attempt", revision.id), storage.Stage.workflow_id == wf.id,
            data["settings"]["threat_protocol"].as_integer() == 1,
            data["settings"]["evidence_only"].as_boolean().is_(False),
            (data["settings"]["risk_only"].as_boolean().is_(True) if risk_only else data["settings"]["risk_only"].as_boolean().is_not(True)),
            data["settings"]["execution_key"].as_string() == execution_key,
        ).order_by(storage.Stage.id.desc()).limit(1))
        if matching and (matching.status == "processing" or matching.run_id is not None
                         or matching.summary_json["settings"].get("threat_reused_batches")):
            return {"id": matching.id, "run_id": matching.run_id}
    settings["execution_key"] = execution_key
    now = int(time.time())
    attempt = await storage.append(db, wf.id, "attempt", identity, {"card": "threats", "settings": settings,
                                   "threat_work": {"owner": user.id, "portfolio": portfolio, "sequence": body.sequence,
                                                   "started": now, "deadline": now + DEADLINE_SECONDS,
                                                   "phase": "queued", "next_at": now}}, revision_id=revision.id)
    _set(attempt, _placeholder(attempt, revision.manifest), "queued", now)
    attempt_id = attempt.id
    await db.commit()
    try:
        from .tasks import process_threat_work
        process_threat_work.apply_async(args=(attempt_id,), retry=False)
    except Exception:
        log.warning("Threats attempt %s will be relayed after broker publication failed", attempt_id, exc_info=True)
    return {"id": attempt_id, "run_id": None}


def due(now):
    return (storage.of_kind("attempt"), storage.Stage.status == "processing",
            storage.Stage.summary_json["card"].as_string() == "threats",
            storage.Stage.summary_json["threat_work"]["next_at"].as_integer() <= now)


async def _parents(db, attempt, owner, portfolio):
    parents = []
    seen = {attempt.id}
    while (parent := attempt.data["settings"].get("parent")) and parent not in seen:
        seen.add(parent)
        found = await storage.lookup(db, owner, portfolio, "attempt", parent)
        if (not found or found.data["card"] != "threats" or found.row.workflow_id != attempt.row.workflow_id
                or found.data["revision_id"] != attempt.data["revision_id"]):
            break
        parents.append(found)
        attempt = found
    return list(reversed(parents))


def _fingerprint(packet, key, code):
    ids = sorted(sid for sid in packet["matrix"].get(key, {}).get(code, ()) if sid in packet["sources"])
    anchors = sorted(threat_protocol.issuer_anchors(packet, key, code))
    return digest([ids, anchors, {sid: packet["sources"][sid] for sid in set(ids) | set(anchors)}])


def _targets(packet, parents, prior):
    offered = {}
    for parent in parents:
        for key, categories in parent.data["settings"].get("threat_fingerprints", {}).items():
            for code, value in categories.items():
                offered.setdefault((key, code), []).append(value)
    states = {r["listing"]: r.get("category_assessments", {}) for r in (prior or {}).get("rows", ())}
    verified = {r["listing"]: threat_coverage.verified(r) for r in (prior or {}).get("rows", ())}
    ready, keys = {}, {}
    for key, categories in packet["targets"].items():
        available = threat_coverage.available_categories(packet, key)
        for code in categories:
            if code not in available:
                continue
            value = _fingerprint(packet, key, code)
            previous = offered.get((key, code), [])
            state = states.get(key, {}).get(code, {}).get("status")
            if value in previous and (previous.count(value) != 1 or state not in RETRYABLE):
                continue
            if not previous and code in verified.get(key, ()) and not states.get(key):
                continue  # Historical scores have no comparable per-cell receipt.
            keys.setdefault(key, {})[code] = value
            ready.setdefault(key, []).append(code)
    return ready, keys


def _batches(revision, packet, ready):
    """Limit work by both cells and real rendered bytes, sending each cell once."""
    results = []
    bucket = {}

    def flush():
        keys = sorted(bucket)
        prompt = build_prompt(revision, "threats", keys, [], {**packet, "targets": bucket})
        results.append((dict(bucket), prompt))

    count = 0
    # First pass prioritises held stocks and direct company/liquidity risk.
    held = {row["listing"] for row in revision.manifest["stocks"] if row.get("origin") in ("holding", "both")}
    ordered = sorted(((key, code) for key,codes in ready.items() for code in codes),
                     key=lambda pair: (pair[0] not in held, pair[1] not in ("C6", "C8"), pair))
    for key, code in ordered:
        candidate = {**bucket, key: [*bucket.get(key, ()), code]}
        keys = sorted(candidate)
        prompt = build_prompt(revision, "threats", keys, [], {**packet, "targets": candidate})
        if bucket and (count >= BATCH_CELLS or len(prompt.encode("utf-8")) > BATCH_CHARS):
            flush()
            bucket, count = {key: [code]}, 1
        else:
            bucket, count = candidate, count + 1
    if bucket:
        flush()
    return results


async def _collect(db, revision, portfolio, username, previous):
    history = await threat_recovery.saved_inputs(db, revision.id)
    manifest = revision.manifest
    await db.commit()
    if portfolio == "india":
        from .threat_sources import collect
        coroutine = collect(manifest, username, previous=previous, venue_history=history)
    else:
        from .threat_us import collect
        coroutine = collect(manifest, previous=previous, venue_history=history)
    try:
        return await asyncio.wait_for(coroutine, COLLECTION_SECONDS)
    except (TimeoutError, OSError):
        log.warning("Threats source collection was unavailable for revision %s", revision.id, exc_info=True)
        return previous or _empty_packet(manifest, "Source collection timed out or was unavailable.")


async def _admit_batches(db, workflow, settings, batches):
    if not batches:
        return [], None
    model = settings["targets"][0]
    capacity, reason = await request_capacity(db, workflow, model["provider"], model["model"])
    card_capacity, card_reason = await threat_spend.preview(db, workflow, settings)
    if capacity is None or card_capacity < capacity:
        capacity, reason = card_capacity, card_reason
    limit = min(MAX_BATCHES, capacity)
    limited = batches[:limit]
    return limited, (reason or "Some ready assignments reached the Threats request limit.") if len(limited) < len(batches) else None


async def _observations(db, attempt, owner, portfolio):
    output, current_jobs = [], []
    for current in [*await _parents(db, attempt, owner, portfolio), attempt]:
        if current.data.get("data_recovery"):
            continue
        settings = current.data["settings"]
        packet = await pair_evidence.attempt_packet(db, current)
        output.extend(await threat_job_cache.observations(db, settings.get("threat_reused_batches", ()), packet, owner, portfolio))
        if not current.row.run_id:
            continue
        jobs = (await db.scalars(select(Job).join(RunJob, RunJob.job_id == Job.id).where(
            RunJob.run_id == current.row.run_id, RunJob.stage == 1
        ).order_by(Job.id).execution_options(populate_existing=True))).all()
        if current.id == attempt.id:
            current_jobs = jobs
        batches = settings.get("threat_batches")
        for index, job in enumerate(jobs):
            if batches is None:
                if index >= len(settings.get("assignments", ())):
                    continue
                keys, _ = settings["assignments"][index]
                base = {**packet, "targets": settings.get("threat_targets", packet.get("targets", {}))}
            else:
                context = (job.request_context_json or {}).get("scorecard_batch", {})
                index = context.get("threat_batch")
                if type(index) is not int or not 0 <= index < len(batches):
                    continue
                targets = batches[index]
                keys, base = sorted(targets), {**packet, "targets": targets, "threat_protocol": 1}
            if job.status in TERMINAL:
                output.append((job, 0, keys, [], base))
    return output, current_jobs


async def reconcile(db, attempt, revision, *, force=False, notice=None):
    work, settings = attempt.data["threat_work"], attempt.data["settings"]
    if work["phase"] == "done":
        return attempt.result_json
    if work["phase"] in ("collecting", "queued") and not force and int(time.time()) < work["deadline"]:
        return attempt.result_json
    obs, jobs = await _observations(db, attempt, work["owner"], work["portfolio"])
    packet = await pair_evidence.attempt_packet(db, attempt) if settings.get("packet_id") else {}
    expected = len(settings.get("threat_batches", ()))
    pending = not force and time.time() < work["deadline"] and (len(jobs) < expected or any(j.status not in TERMINAL for j in jobs))
    result = threat_coverage.annotate(project(revision.manifest, obs, fact_packet=packet), packet)
    counts = result["threat_counts"]
    offered = settings.get("threat_targets", {})
    for row in result["rows"]:
        states = row.setdefault("category_assessments", {})
        for code in threat_coverage.CODES:
            if code in states and states[code].get("status") not in ("source_unavailable", "pending", "not_dispatched"):
                continue
            available = code in threat_coverage.available_categories(packet, row["listing"]) if packet else False
            assigned = code in offered.get(row["listing"], ())
            state, reason = (("pending", "Model assessment pending") if pending else
                             ("response_missing", "Model assessment missing or expired")) if assigned else (
                             ("not_dispatched", "No model request for this category") if available else
                             ("source_unavailable", "No usable dated source for this category"))
            states[code] = {"status": state, "reason": reason}
        if pending and row["score"] is None:
            row["reason"] = "Waiting for remaining Threats assessments"
    counts["assigned"] = max(counts.get("assigned", 0), len(offered))
    counts["assigned_cells"] = max(counts.get("assigned_cells", 0), sum(map(len, offered.values())))
    status = ("processing" if pending else "completed" if counts["expected"] and counts["complete"] == counts["expected"]
              and not result["errors"] else "partial" if counts["scored"] else "unassessed")
    result = _base(attempt, revision.manifest, result, status, jobs=jobs, planned=expected,
                   usage=await threat_spend.usage(db, jobs))
    notes = {*attempt.result_json.get("research_notices", ()), *packet.get("notices", ())}
    if notice:
        notes.add(notice)
    result["research_notices"] = sorted(notes)
    if status != "processing" and len(jobs) < expected:
        result["research_notices"].append("Some model work was unavailable before the Threats deadline.")
    _set(attempt, result, "dispatched" if pending else "done", int(time.time()) + 15 if pending else 0)
    await db.commit()
    return result


async def advance(db, attempt_id):
    """Claim a durable attempt, collect evidence and enqueue disjoint model batches."""
    from .router import _get_redis
    now = int(time.time())
    row = await db.scalar(select(storage.Stage).where(storage.Stage.id == attempt_id, *due(now)).with_for_update())
    if row is None:
        return
    attempt = storage.Document(row)
    work = attempt.data["threat_work"]
    owner, portfolio = work["owner"], work["portfolio"]
    require_equity_analysis(portfolio)
    revision = await storage.lookup(db, owner, portfolio, "revision", attempt.data["revision_id"], card="threats")
    if not revision:
        raise RuntimeError("Threats revision is unavailable")
    if work["phase"] == "dispatched" or now >= work["deadline"]:
        return await reconcile(db, attempt, revision, force=now >= work["deadline"])
    revision_id, workflow_id, manifest = revision.id, row.workflow_id, revision.manifest
    token = uuid4().hex
    attempt.row.summary_json = {**attempt.data, "threat_work": {**work, "phase": "collecting",
                                                                "lease": token, "next_at": now + LEASE_SECONDS,
                                                                "collection_started_at": now}}
    settings = dict(attempt.data["settings"])
    wf = await db.get(Workflow, workflow_id)
    user = await db.get(User, owner)
    parents = await _parents(db, attempt, owner, portfolio)
    parent = parents[-1] if parents else None
    previous = await pair_evidence.attempt_packet(db, parent) if parent else {}
    packet = await storage.by_key(db, "packet", "threats-v4", revision_id=revision.id) if not parent else None
    prior = parent.result_json if parent else None
    try:
        if not user or not wf or wf.status == "cancelled":
            return await reconcile(db, attempt, revision, force=True, notice="Workflow cancelled.")
        research = packet.data["research"] if packet else await _collect(db, revision, portfolio, user.username, previous)
    except Exception:
        log.exception("Threats evidence collection failed for attempt %s", attempt_id)
        await db.rollback()
        research = previous or _empty_packet(manifest, "Threats evidence collection was unavailable.")
        revision = await storage.lookup(db, owner, portfolio, "revision", revision_id, card="threats")
        wf = await db.get(Workflow, workflow_id)
    attempt = await storage.lookup(db, owner, portfolio, "attempt", attempt_id, lock=True)
    await db.refresh(attempt.row)
    if attempt.data["threat_work"].get("lease") != token or attempt.data["threat_work"]["phase"] != "collecting":
        return
    if not packet:
        identity = f"threats-v4/{attempt_id}" if parent or not research["sources"] else "threats-v4"
        # Serialize publication of the reusable same-revision source packet.
        await storage.lookup(db, owner, portfolio, "revision", revision.id, lock=True)
        packet = await storage.by_key(db, "packet", identity, revision_id=revision.id)
        if not packet:
            packet = await storage.append(db, wf.id, "packet", identity, {"research": research}, revision_id=revision.id)
    research = {**packet.data["research"], "threat_protocol": 1}
    ready, fingerprints = _targets(research, parents, prior)
    reused, cache_scope, hashes = {}, None, {}
    if settings["evidence_only"] or time.time() >= work["deadline"]:
        admitted, note = [], ("Evidence only. No model calls." if settings["evidence_only"] else "Collection reached the Threats deadline.")
    else:
        batches = _batches(revision, research, ready)
        cache_scope = threat_job_cache.scope(revision, wf, settings["targets"][0])
        hashes = dict(zip((prompt for _, prompt in batches), threat_job_cache.fingerprints(revision, research, batches)))
        reused = await threat_job_cache.find(db, wf, revision, research, cache_scope,
                                             {hashes[prompt]: targets for targets, prompt in batches})
        fresh = [(targets, prompt) for targets, prompt in batches if hashes[prompt] not in reused]
        admitted, note = await _admit_batches(db, wf, settings, fresh)
        if reused:
            note = " ".join(filter(None, (f"Reused {len(reused)} validated model responses at no new model cost.", note)))
    offered = {}
    assigned_batches = [targets for targets, _ in admitted] + [record["targets"] for record in reused.values()]
    for batch in assigned_batches:
        for key, codes in batch.items():
            offered.setdefault(key, []).extend(codes)
    settings.update(packet_id=packet.id, threat_targets=offered, threat_batches=[targets for targets, _ in admitted],
                    threat_fingerprints={key: {c: fingerprints[key][c] for c in codes} for key, codes in offered.items()},
                    threat_reuse_scope=cache_scope, threat_batch_fingerprints=[hashes[prompt] for _, prompt in admitted],
                    threat_reused_batches=list(reused.values()),
                    assignments=[(sorted(targets), []) for targets, _ in admitted])
    attempt.row.summary_json = {**attempt.data, "settings": settings,
                                "threat_work": {**attempt.data["threat_work"], "dispatch_prepared_at": int(time.time())}}
    if not admitted:
        return await reconcile(db, attempt, revision, force=True, notice=note)
    contexts = tuple({"kind": SOURCE_CONTEXT_KIND, "market": revision.manifest["market"], "scorecard_batch": {
        "kind": "equity_scorecard_batch_v1", "card": "threats", "listings": sorted(targets),
        "threat_protocol": 1, "threat_batch": index, "threat_targets": targets, "threat_deadline": work["deadline"],
    }} for index, (targets, _) in enumerate(admitted))
    prompts = tuple(prompt for _, prompt in admitted)
    # Persist the selected work along with the run's durable provider dispatch outbox.
    _set(attempt, {**attempt.result_json, "jobs": len(prompts), "research_notices": [note] if note else []},
         "dispatched", int(time.time()) + 10)
    redis = _get_redis()
    try:
        await CreateRunUseCase(db, RedisLock(redis)).execute(CreateRunCommand(
            prompt=prompts[0], batch_prompts=prompts, scorecard_batches=contexts,
            scorecard_attempt_id=attempt.id, targets=[RunModelTarget(**settings["targets"][0])],
            user_id=UserId(owner), allow_parallel=True, auto_rebalance_portfolio=portfolio,
            auto_rebalance_sequence=work["sequence"], auto_rebalance_label=f"{wf.label} (Threats Scan)",
            stagger_gemini=False))
    except Exception as exc:
        await db.rollback()
        attempt = await storage.lookup(db, owner, portfolio, "attempt", attempt_id, lock=True)
        revision = await storage.lookup(db, owner, portfolio, "revision", revision_id, card="threats")
        if not attempt.row.run_id:
            log.warning("Threats model admission failed for attempt %s", attempt_id, exc_info=True)
            # Restore the frozen packet/assignment metadata only if the failed
            # transaction preserved it. The earlier durable placeholders remain.
            return await reconcile(db, attempt, revision, force=True,
                                   notice=exc.message if isinstance(exc, AppException) else "Model dispatch unavailable.")
        log.warning("Threats dispatch outbox will recover attempt %s", attempt_id, exc_info=True)
    finally:
        await redis.aclose()
    return await reconcile(db, attempt, revision, notice=note)
