"""Durable, owner-scoped continuation of a single frozen Pairwise schedule."""
import logging
import time
from datetime import datetime
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from app.domains.auth.models import User
from . import pair_evidence, storage
from .universe import digest

log = logging.getLogger(__name__)
MAX_PASSES = 12
HISTORY_BATCH = 6
LEASE_SECONDS = 180
MAX_MODEL_ATTEMPTS_PER_PAIR = 3


def missing_items(rows):
    gaps = {}
    for r in rows:
        if r["ready"]:
            continue
        reason = r.get("reason") or "Missing verified observations"
        needs = []
        if "instrument" in reason.lower():
            needs.append("venue instrument")
        if not r["sessions"] or "candle" in reason.lower():
            needs.append("price sessions")
        if "corporate-action" in reason.lower():
            needs.append("corporate actions")
        gaps[r["listing"]] = {"needs": needs or ["verified observations"], "reason": reason}
    return gaps


async def register(db, attempt, owner, sequence, budget=None, *, judge_ready=False, admission_error=None, portfolio="india"):
    """Called under the revision lock, in the same transaction as the first attempt."""
    identity = f"pairwise/work/{attempt.id}"
    revision = attempt.data["revision_id"]
    found = await storage.by_key(db, "pair_work", identity, revision_id=revision)
    if found:
        if found.row.status=="failed" and not budget and not found.data["budget"]:
            now = int(time.time())
            found.row.status="queued"
            found.row.summary_json={**found.data,"gaps":{},"failures":0,"phase":"queued","next_at":now}
        return found
    now = int(time.time())
    record = await storage.append(db, attempt.row.workflow_id, "pair_work", identity, {
        **({"portfolio": portfolio} if portfolio != "india" else {}),
        "owner": owner, "sequence": sequence, "root": attempt.id, "current": attempt.id,
        "budget": budget, "judge_ready": judge_ready, "target": digest(attempt.data["settings"]["targets"]),
        "mode":attempt.data["settings"].get("pair_mode","full"), "spent_estimate": 0, "pair_attempts": {}, "abstentions": {},
        "gaps": {}, "next_at": now, "phase": "queued", "started": now,
    }, revision_id=revision)
    initial = attempt.result_json
    if initial:
        state = dict(record.data)
        refresh_gaps(state, initial.get("evidence_readiness",[]), now)
        observed = initial.get("observed_at")
        if observed and initial.get("retry_after"):
            reset = int(datetime.fromisoformat(observed).timestamp()) + initial["retry_after"]
            for gap in state["gaps"].values():
                if "quota" in gap["reason"].lower() or "429" in gap["reason"]:
                    gap["next_retry"] = max(now,reset)
        if state["gaps"]:
            state["phase"] = "waiting for market evidence"
        record.row.summary_json = state
    if admission_error:
        record.row.summary_json = {**record.data, "phase":"judging blocked", "admission_error":admission_error}
    record.row.status = "queued"
    return record


def due(now):
    return (storage.of_kind("pair_work"), storage.Stage.status.in_(("queued", "processing")),
            storage.Stage.summary_json["next_at"].as_integer() <= now)


async def advance(db, work_id):
    """Lease fencing and deterministic attempt IDs make worker redelivery safe."""
    now = int(time.time())
    row = await db.scalar(select(storage.Stage).where(storage.Stage.id == work_id, *due(now)).with_for_update())
    if not row:
        return
    work = dict(row.summary_json)
    token = uuid4().hex
    row.status = "processing"
    row.summary_json = {**work, "lease": token, "next_at": now + LEASE_SECONDS}
    await db.commit()
    status, delay = "queued", 60
    try:
        status, delay = await step(db, work, now, work_id, token)
        work.pop("error", None)
        work["failures"] = 0
    except Exception as exc:
        await db.rollback()
        log.exception("Pairwise continuation %s failed", work_id)
        work["failures"] = work.get("failures", 0) + 1
        work["error"] = str(exc.detail)[:240] if isinstance(exc,HTTPException) else type(exc).__name__
        if (isinstance(exc,HTTPException) and exc.status_code in (400,401,403,404,422)) or work["failures"] >= 5:
            status, delay = "failed", 0
            work["phase"] = "needs attention"
        else:
            delay = min(900, 60 * 2 ** work["failures"])
    row = await db.scalar(select(storage.Stage).where(storage.Stage.id==work_id).with_for_update()
                          .execution_options(populate_existing=True))
    if row.summary_json.get("lease") == token:
        row.status = status
        row.summary_json = {**work, "published_at":None,"next_at": int(time.time())+delay if delay else 0}
    await db.commit()


def refresh_gaps(work, rows, now, visited=(), wait=0):
    prior = work["gaps"]
    gaps = missing_items(rows)
    for key, gap in gaps.items():
        old = prior.get(key, {})
        touched = key in visited
        attempts = old.get("attempts", 0) + int(touched)
        gap.update(attempts=attempts, last_attempt=now if touched else old.get("last_attempt"),
                   next_retry=(now+max(wait, min(3600,60*2**min(attempts,6))) if touched else old.get("next_retry",now)))
        gap["last_success"] = now if old.get("needs") and set(old["needs"])-set(gap["needs"]) else old.get("last_success")
    work["gaps"] = gaps


def comparison_key(pair):
    return digest(sorted(pair))


def comparison_fingerprint(pair, research):
    from .pair_records import fingerprint
    packets = research["packets"]
    return digest([fingerprint(packets[listing], research.get("as_of")) for listing in sorted(pair)])


def unresolved_pairs(out, research):
    from .pair_plan import ready
    eligible = {listing for listing, packet in research["packets"].items() if ready(packet)}
    return {
        comparison_key((right, left)): (right, left)
        for row in out["rows"] if (right := row["listing"]) in eligible
        for item in row.get("comparisons", ())
        if (left := item["opponent"]) in eligible and right < left and item["verdict"] == "UNKNOWN"
    }


def blocked_comparisons(work, pending_pairs, research):
    retries = work.get("pair_attempts", {})
    abstentions = work.get("abstentions", {})
    return {
        key for key, pair in pending_pairs.items()
        if retries.get(key, 0) >= MAX_MODEL_ATTEMPTS_PER_PAIR
        or key in abstentions and abstentions[key] == comparison_fingerprint(pair, research)
    }


def account_wave(work, current, out, settings, research):
    if not current.row.run_id or work.get("accounted") == current.id:
        return
    work["spent_estimate"] += max(settings.get("wave_estimate", 0), out.get("attempt_cost_inr") or 0)
    work["accounted"] = current.id
    remaining = unresolved_pairs(out, research)
    attempted = out.get("attempted_pairs")
    if attempted is None:  # Archived output persisted before per-pair receipts.
        attempted = [pair for _, pairs in settings.get("assignments", ()) for pair in pairs]
    counts = work.setdefault("pair_attempts", {})
    for pair in attempted:
        key = comparison_key(pair)
        if key in remaining:
            counts[key] = counts.get(key, 0) + 1
    abstentions = work.setdefault("abstentions", {})
    for batch in out.get("pair_diagnostics", ()):
        for issue in batch.get("pairs", ()):
            if issue.get("reason") == "explicit_abstention" and (key := comparison_key(issue["pair"])) in remaining:
                abstentions[key] = comparison_fingerprint(remaining[key], research)


async def step(db, work, now, work_id, token):
    from .router import attempt_result
    owner, revision = work["owner"], work["revision_id"]
    portfolio = work.get("portfolio", "india")
    current = await storage.lookup(db, owner, portfolio, "attempt", work["current"], sequence=work["sequence"])
    if not current or current.data["card"] != "pairwise" or current.data["revision_id"] != revision:
        raise HTTPException(422,"Pairwise output does not belong to this workflow and revision")
    user = await db.get(User, owner)
    if not user:
        raise HTTPException(404, "Pairwise workflow owner unavailable")
    workflow_status = await db.scalar(select(storage.Workflow.status).where(storage.Workflow.id == current.row.workflow_id))
    if workflow_status == "cancelled":
        work["phase"] = "cancelled"
        work.pop("launch", None)
        return "failed", 0
    if workflow_status == "paused":
        work["phase"] = "paused"
        return "queued", 60
    if work.get("launch"):
        return await dispatch_wave(db, work, user)
    settings = current.data["settings"]
    out = current.result_json or await attempt_result(portfolio, current.id, db, user)
    if out["status"] == "processing":
        work["phase"] = "judging"
        # Warm only the missing frozen components while the current wave is running.
        packet = await pair_evidence.attempt_packet(db,current)
        from .pair_plan import evidence_detail
        rows = evidence_detail(packet["packets"])
        if not work["gaps"] and not work.get("warmed"):
            refresh_gaps(work,rows,now)
        wanted = pending(work,now)
        if wanted and work.get("warmed") != current.id:
            from .technical_sources import collect
            rev = await storage.lookup(db,owner,portfolio,"revision",revision,card="pairwise")
            history = await pair_evidence.latest_history(db,revision)
            await db.commit()
            updated = await collect(rev.manifest,user.username,history,set(wanted),pair_repair=True)
            await storage.lookup(db,owner,portfolio,"revision",revision,lock=True)
            await pair_evidence.save_history(db,rev,rev.row.workflow_id,updated)
            await db.commit()
            work["warmed"] = current.id
        return "queued", 45
    research = await pair_evidence.attempt_packet(db, current)
    account_wave(work, current, out, settings, research)
    if out["pair_counts"]["judged"]:
        from .final_recovery import refresh_pair_final
        rev = await storage.lookup(db, owner, portfolio, "revision", revision, card="pairwise")
        try:
            await refresh_pair_final(db, user, current, rev, portfolio=portfolio)
        except HTTPException as exc:
            # A newer board policy may refuse the previous Final configuration.
            # Keep saved Pairwise output and remaining pair recovery available.
            await db.rollback()
            log.warning("Pairwise final refresh rejected for work %s (%s)", work_id, exc.status_code)
            work["final_error"] = str(exc.detail)[:240]
            current = await storage.lookup(db, owner, portfolio, "attempt", work["current"], sequence=work["sequence"])
            user = await db.get(User, owner)
        else:
            work.pop("final_error", None)
    if out["status"] == "completed":
        work["phase"], work["gaps"] = "complete", {}
        return "completed", 0
    refresh_gaps(work,out.get("evidence_readiness",[]),now)
    wanted = pending(work,now)
    pending_pairs = unresolved_pairs(out, research)
    blocked = blocked_comparisons(work, pending_pairs, research)
    can_judge = not work.get("admission_error") and bool(work["budget"] or work.get("judge_ready"))
    if wanted and not (can_judge and pending_pairs.keys() - blocked):
        out = await pair_evidence.repair(db,current,owner,user.username,requested=set(wanted),**({"portfolio": portfolio} if portfolio != "india" else {}))
        work["current"] = out["id"]
        refresh_gaps(work,out["evidence_readiness"],now,wanted,out.get("retry_after",0))
        repaired = await storage.lookup(db, owner, portfolio, "attempt", out["id"], sequence=work["sequence"])
        research = await pair_evidence.attempt_packet(db, repaired)
        pending_pairs = unresolved_pairs(out, research)
        blocked = blocked_comparisons(work, pending_pairs, research)
    counts = out["pair_counts"]
    if can_judge and pending_pairs.keys() - blocked:
        # Reserve the larger of estimated and recorded cost for each finished wave.
        remaining = work["budget"] - work["spent_estimate"] if work["budget"] is not None else None
        if remaining is not None and remaining <= 0:
            raise HTTPException(422,"Pairwise planning budget exhausted")
        work["blocked_pairs"] = sorted(blocked)
        work["launch"] = {"sequence":work["sequence"], "request_key":f'continue-{work["current"]}',
                          "retry_attempt_id":work["current"], "targets":settings["targets"],
                          "pair_mode":settings["pair_mode"], "estimated_budget_inr":remaining}
        # Commit the exact parent and reservation before any broker or paid side effect.
        row = await db.scalar(select(storage.Stage).where(storage.Stage.id==work_id).with_for_update()
                              .execution_options(populate_existing=True))
        if row.summary_json.get("lease") != token:
            return "queued", 30
        row.summary_json = {**work,"lease":token,"next_at":int(time.time())+LEASE_SECONDS}
        await db.commit()
        return await dispatch_wave(db,work,user)
    if work["gaps"]:
        remaining = [v["next_retry"] for v in work["gaps"].values() if v["attempts"] < MAX_PASSES]
        if remaining:
            work["phase"] = "judging blocked" if work.get("admission_error") else "waiting for market evidence"
            return "queued", max(15, min(remaining)-now)
        work["phase"] = "evidence recovery exhausted"
        return "failed", 0
    if work.get("admission_error"):
        work["phase"] = "judging blocked"
        return "failed", 0
    if can_judge and blocked:
        work["phase"] = "judgment recovery exhausted"
        work["blocked_pairs"] = sorted(blocked)
        return "failed", 0
    work["phase"] = "awaiting judgments" if counts["judged"]<counts["expected"] else "complete"
    return "completed", 0


async def dispatch_wave(db,work,user):
    from .router import Start, start_scorecard
    child = await start_scorecard(
        work.get("portfolio", "india"), work["revision_id"], "pairwise", Start(**work["launch"]), db, user,
        managed=True, blocked_pairs=set(work.get("blocked_pairs", ())), retry_counts=work.get("pair_attempts", {}),
    )
    work["current"], work["phase"] = child["id"], "judging"
    del work["launch"]
    return "queued", 45


def pending(work, now):
    eligible = [(v["attempts"],v["next_retry"],k) for k,v in work["gaps"].items()
                if v["attempts"] < MAX_PASSES and v["next_retry"]<=now]
    return [key for _,_,key in sorted(eligible)[:HISTORY_BATCH]]


async def progress(db, revision, workflow_id):
    row = await db.scalar(select(storage.Stage).where(storage.of_kind("pair_work",revision),
                          storage.Stage.workflow_id==workflow_id).order_by(storage.Stage.id.desc()).limit(1))
    if not row:
        return None
    w = row.summary_json
    return {"output":w["current"],"root":w["root"],"status":row.status,"phase":w["phase"],"next_at":w["next_at"],
            "error":w.get("error") or w.get("admission_error"),"final_error":w.get("final_error"),"listings":{
                k:{**v,"next_retry":v["next_retry"] if v["attempts"]<MAX_PASSES and row.status!="failed" else None}
                for k,v in w["gaps"].items()}}
