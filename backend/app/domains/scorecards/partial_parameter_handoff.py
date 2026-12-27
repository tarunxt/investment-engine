"""Owner-scoped CSV handoff for the latest drained terminal partial merge."""
import json
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import select

from app.domains.runs.workflow_events import record
from . import board, csv_scorecard, csv_scorecard_runs, storage
from .csv_scorecard_themes import THEMES
from .final import SCORECARD_MEAN, calculate_final, policy
from .run_parameter_coverage import assess
from .universe import digest

TERMINAL = {"failed", "interrupted"}
RULES = (csv_scorecard.CARD, *THEMES)


def qualified(manifest):
    coverage = manifest.get("stage2_coverage") or {}
    listings = [row.get("listing") for row in manifest.get("stocks", [])]
    return (manifest.get("analysis_only") is True and coverage.get("analysis_only") is True
            and coverage.get("status") == "partial" and bool(listings)
            and all(isinstance(key, str) and ":" in key for key in listings)
            and len(set(listings)) == len(listings) == coverage.get("admitted")
            and (manifest.get("run_parameters") or {}).get("eligible") == len(listings))


def validate_capture_time(base, as_of):
    capture = datetime.fromisoformat(as_of)
    now = datetime.now(timezone.utc)
    if capture < datetime.fromisoformat(base.manifest["as_of"]) or not timedelta(0) <= now - capture <= timedelta(hours=24):
        raise HTTPException(422, "Capture a current CSV after this merge revision was frozen.")


async def current(db, parent, base):
    if (not parent or parent.status not in TERMINAL or parent.completed_at is None
            or base.row.workflow_id != parent.id or not qualified(base.manifest)
            or digest(base.manifest) != base.digest
            or base.manifest.get("owner_id") != parent.user_id
            or base.manifest.get("sequence") != parent.sequence
            or base.manifest.get("market") != ("india" if parent.portfolio == "india" else "us")):
        return False
    newest = await db.scalar(select(storage.Workflow.id).where(
        storage.Workflow.user_id == parent.user_id, storage.Workflow.portfolio == parent.portfolio
    ).order_by(storage.Workflow.sequence.desc()).limit(1))
    if newest != parent.id:
        return False
    from .screener_parameters_routes import base_revision
    return (await base_revision(db, parent.user_id, parent.portfolio, parent.sequence)).id == base.id


async def validate_initial_final(db, parent, base):
    final = await storage.by_key(db, "final", base.data["identity"],
                                 workflow_id=parent.id, revision_id=base.id)
    result = final.result_json if final else None
    rows = result.get("rows") if isinstance(result, dict) else None
    if (not final or final.row.status != "partial" or not isinstance(rows, list)
            or result.get("manifest_hash") != base.digest or result.get("revision_id") != base.id
            or result.get("stage2_coverage") != base.manifest["stage2_coverage"]
            or result.get("analysis_only") is not True
            or any(not isinstance(row, dict) for row in rows)
            or len(rows) != len(base.manifest["stocks"])
            or {row.get("listing") for row in rows} != {stock["listing"] for stock in base.manifest["stocks"]}
            or any(row.get("analysis_only") is not True or row.get("trade_eligible") is not False
                   or row.get("action") is not None or row.get("suggested_units") is not None for row in rows)):
        raise HTTPException(409, "Exact immutable partial final or analysis-only order fence unavailable.")


async def queue_wakeup(db, user, parent, base, receipt):
    """One exact outbox event; retry only a still-pending delivery receipt.

    The existing mail worker locks and uses the original idempotency key.
    Never create a second event or reset a processed/ambiguous failed delivery.
    """
    from app.domains.auth.models import ActivityLog
    from app.domains.mails import scorecard_wakeup
    from app.domains.mails.completion_events import add_completion_event, PENDING_ACTION, RESOURCE, SESSION_KEY
    from app.domains.mails.service import get_mail_preferences_from_session
    from .screener_parameters_routes import latest_for_source

    if ((await latest_for_source(db, base)).id != base.id or not scorecard_wakeup.recipient(user)
            or not await db.run_sync(lambda session: get_mail_preferences_from_session(
                session, user.id)[scorecard_wakeup.PREFERENCE])):
        return
    events = await db.scalars(select(ActivityLog).where(ActivityLog.user_id == user.id,
        ActivityLog.resource_type == RESOURCE, ActivityLog.resource_id == parent.id))
    matches = []
    for event in events:
        try:
            data = json.loads(event.details or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and data.get("kind") == scorecard_wakeup.KIND and data.get("base_revision_id") == base.id:
            matches.append(event)
    if len(matches) > 1:
        raise HTTPException(409, "Duplicate delivery receipts require review; no additional wakeup queued.")
    if matches:
        event = matches[0]
        if event.action == PENDING_ACTION:
            rows = db.sync_session.info.setdefault(SESSION_KEY, [])
            if event not in rows:
                rows.append(event)
                record(db, parent.id, "parameters.wakeup_retry", "parameters",
                       request_id=receipt.id, revision_id=base.id, analysis_only=True)
        return
    add_completion_event(db.sync_session, user_id=user.id, resource_id=parent.id,
                         payload={"kind": scorecard_wakeup.KIND, "base_revision_id": base.id})
    record(db, parent.id, "parameters.wakeup_queued", "parameters",
           request_id=receipt.id, revision_id=base.id, analysis_only=True)


async def request(db, user, parent, base):
    """Persist request under the parent lock; no native normal-worker enqueue."""
    if not await current(db, parent, base):
        return None
    from .degraded_stage2 import ensure_terminal_replay_drained
    from .screener_parameters_routes import find_request

    await ensure_terminal_replay_drained(db, parent)
    await validate_initial_final(db, parent, base)
    existing = await find_request(db, base)
    if existing:
        if existing.data.get("qualified_partial") is not True or existing.data.get("manifest_sha256") != base.digest:
            raise HTTPException(409, "Existing request does not qualify for this immutable partial merge.")
        await queue_wakeup(db, user, parent, base, existing)
        return existing
    preferences = {card: await csv_scorecard_runs.settings(db, user.id, parent.portfolio, card)
                   for card in RULES}
    receipt = await storage.append(db, parent.id, "parameters_request", str(base.id),
        {"qualified_partial": True, "manifest_sha256": base.digest, "rule_preferences": preferences},
        revision_id=base.id)
    record(db, parent.id, "parameters.inputs_ready", "parameters", status="ready",
           base_revision_id=base.id, request_id=receipt.id, manifest_sha256=base.digest,
           listings=len(base.manifest["stocks"]), analysis_only=True)
    await queue_wakeup(db, user, parent, base, receipt)
    return receipt


async def publish(db, parent, base, request, filename, raw, as_of, rows):
    """Append CSV, four deterministic attempts and fenced final atomically.

    Preserve all former revisions; do not enrich, refresh prices, schedule risk,
    submit orders, call providers or create AI jobs.
    """
    from .degraded_stage2 import ensure_terminal_replay_drained
    from .screener_parameters import selected_sources
    from .screener_parameters_routes import latest_for_source

    if (not await current(db, parent, base) or not request or
            request.data.get("qualified_partial") is not True or
            request.data.get("manifest_sha256") != base.digest):
        raise HTTPException(409, "No current qualified partial CSV request for this merge.")
    await ensure_terminal_replay_drained(db, parent)
    await validate_initial_final(db, parent, base)
    expected = {stock["listing"] for stock in base.manifest["stocks"]}
    if set(rows) != expected:
        raise HTTPException(422, "CSV must include every exact merged listing.")
    content_hash = sha256(raw).hexdigest()
    latest = await latest_for_source(db, base)
    if latest.id != base.id:
        csv = latest.manifest.get("run_parameters", {}).get("csv") or {}
        if csv.get("content_sha256") == content_hash:
            final = await storage.latest_final(db, parent.user_id, parent.portfolio, parent.sequence)
            if final and final.data.get("revision_id") == latest.id and final.result_json.get("analysis_only"):
                return latest
        raise HTTPException(409, "This partial merge already has an immutable Stage 3 revision.")
    validate_capture_time(base, as_of)
    now = datetime.now(timezone.utc)
    preferences = request.data.get("rule_preferences") or {}
    if set(preferences) != set(RULES):
        raise HTTPException(409, "Four frozen deterministic rule configurations are required.")
    # A blank CSV row is not proof that same-run saved evidence disappeared.
    # Keep the original row observation and its own receipt, not a fabricated
    # current value. Only analysis-only held listings are eligible.
    from .held_parameter_recovery import recover as recover_held
    held_evidence = await recover_held(db, parent.user_id, base.manifest, rows)
    rows = {**rows, **held_evidence}
    coverage = assess(base.manifest, rows)
    manifest = {**base.manifest, "as_of": as_of,
        "run_parameters": {"sources": selected_sources(base.manifest), "eligible": len(rows),
            "rows": rows, "input_coverage": coverage, "csv": {
                "filename": filename, "source": "Run parameters CSV", "records": len(rows),
                "data_as_of": as_of, "uploaded_at": now.isoformat(), "content_sha256": content_hash,
            }}}
    revision = await storage.append(db, parent.id, "revision", f"parameters-{base.id}-{content_hash}",
        {"manifest": manifest, "digest": digest(manifest), "parameters_base_revision_id": base.id})
    attempts, results = {}, {}
    for card in RULES:
        result = await csv_scorecard_runs.save_attempt(db, parent, revision, card, preferences[card])
        attempts[card], results[card] = result["id"], result
    weights = {**dict.fromkeys(board.CARDS, 0), **dict.fromkeys(RULES, 100 / len(RULES))}
    config = {**policy(weights, {}, custom_cards=list(RULES)), "aggregation": SCORECARD_MEAN}
    final_rows = calculate_final(manifest, results, config)
    if ({row["listing"] for row in final_rows} != expected or len(final_rows) != len(expected)
            or any(row.get("trade_eligible") or row.get("suggested_units") is not None or row.get("action") is not None
                   for row in final_rows)):
        raise HTTPException(409, "Partial scoring safety fence or listing reconciliation failed.")
    final = await storage.append(db, parent.id, "final", f"partial-csv-{revision.id}",
        {"digest": digest([revision.digest, attempts, config]),
         "result": {"schema": "independent-scorecards-v1", "portfolio": parent.portfolio,
                    "sequence": parent.sequence, "revision_id": revision.id,
                    "manifest_hash": revision.digest, "attempts": attempts,
                    "source_runs": dict.fromkeys(attempts), "policy": config,
                    "selected_cards": list(RULES), "analysis_only": True,
                    "stage2_coverage": manifest["stage2_coverage"], "rows": final_rows}},
        revision_id=revision.id)
    final.row.status = "partial"
    request.row.summary_json = {**request.data, "rule_receipts": attempts, "final_id": final.id}
    return revision
