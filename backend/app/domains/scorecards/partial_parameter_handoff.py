"""Owner-scoped CSV handoff and archive-only rechecks for terminal partial merges."""
import asyncio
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


async def current(db, parent, base, *, latest_workflow_only=True):
    if (not parent or parent.status not in TERMINAL or parent.completed_at is None
            or base.row.workflow_id != parent.id or not qualified(base.manifest)
            or digest(base.manifest) != base.digest
            or base.manifest.get("owner_id") != parent.user_id
            or base.manifest.get("sequence") != parent.sequence
            or base.manifest.get("market") != ("india" if parent.portfolio == "india" else "us")):
        return False
    from .screener_parameters_routes import base_revision, latest_workflow

    if latest_workflow_only and not await latest_workflow(db, parent):
        return False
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

    Preserve former revisions and use only archived evidence for missing indicators.
    """
    from .degraded_stage2 import ensure_terminal_replay_drained
    from .held_parameter_recovery import recover as recover_held
    from .india_run_technicals import recover_partial_indicators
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
    latest_parameters = latest.manifest.get("run_parameters", {})
    csv = latest_parameters.get("csv") or {}
    archive_only = (parent.portfolio == "indmoney_us" and not csv and latest_parameters.get("archive_recovery"))
    if latest.id != base.id and not archive_only:
        if csv.get("content_sha256") == content_hash:
            final = await storage.latest_final(db, parent.user_id, parent.portfolio, parent.sequence)
            if final and final.data.get("revision_id") == latest.id and final.result_json.get("analysis_only"):
                return latest
        raise HTTPException(409, "This partial merge already has an immutable Stage 3 revision.")
    validate_capture_time(base, as_of)
    now = datetime.now(timezone.utc)
    held_evidence = await recover_held(db, parent.user_id, base.manifest, rows)
    rows, reasons = await recover_partial_indicators(db, base.manifest, {**rows, **held_evidence}, as_of)
    coverage = assess(base.manifest, rows, reasons)
    manifest = {**base.manifest, "as_of": as_of,
        "run_parameters": {"sources": selected_sources(base.manifest), "eligible": len(rows),
            "rows": rows, "input_coverage": coverage, "csv": {
                "filename": filename, "source": "Run parameters CSV", "records": len(rows),
                "data_as_of": as_of, "uploaded_at": now.isoformat(), "content_sha256": content_hash,
            }}}
    revision, _ = await save_scores(db, parent, base, request, manifest, f"parameters-{base.id}-{content_hash}")
    return revision


def fenced(rows, expected):
    return (isinstance(rows, list) and len(rows) == len(expected)
            and all(isinstance(row, dict) and row.get("analysis_only") is True
                    and row.get("trade_eligible") is False and row.get("action") is None
                    and row.get("suggested_units") is None for row in rows)
            and {row.get("listing") for row in rows} == expected)


async def saved_final(db, parent, base, source, request):
    market = base.manifest["market"]
    params = source.manifest.get("run_parameters", {})
    initial_us = market == "us" and source.id == base.id
    saved_source = (source.data.get("parameters_base_revision_id") == base.id
                    and (params.get("csv") or (market == "us" and params.get("archive_recovery"))))
    # An immutable analysis-only baseline may be scored without a new capture.
    if (not (initial_us or saved_source)
            or source.manifest.get("analysis_only") is not True
            or source.manifest.get("stage2_coverage") != base.manifest.get("stage2_coverage")
            or source.digest != digest(source.manifest)
            or not request or request.data.get("qualified_partial") is not True
            or request.data.get("manifest_sha256") != base.digest
            or not await current(db, parent, base, latest_workflow_only=False)):
        return None
    final = await storage.latest_final(db, parent.user_id, parent.portfolio, parent.sequence)
    result = (final.result_json or {}) if final else {}
    expected = {stock["listing"] for stock in base.manifest["stocks"]}
    if (final and final.row.status == "partial" and result.get("revision_id") == source.id
            and result.get("manifest_hash") == source.digest and result.get("analysis_only") is True
            and result.get("stage2_coverage") == base.manifest["stage2_coverage"]
            and set(result.get("attempts", {})) == set(RULES)
            and final.digest == digest([source.digest, result["attempts"], result.get("policy")])
            and fenced(result.get("rows"), expected)
            and (initial_us or set(params["rows"]) == expected)):
        return final
    return None


async def verify_recovered_scores(db, parent):
    """Validate an analysis-only replay against its frozen inputs and four saved scorecards."""
    if parent.portfolio != "india" or parent.status not in TERMINAL or parent.completed_at is None:
        return None

    from .screener_parameters_routes import base_revision, find_request, latest_for_source

    try:
        base = await base_revision(db, parent.user_id, parent.portfolio, parent.sequence)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        return None
    if not qualified(base.manifest):
        return None
    source = await latest_for_source(db, base)
    previous_id = (source.manifest.get("run_parameters", {}).get("csv") or {}).get("recovered_from")
    if type(previous_id) is not int or not 0 < previous_id < source.id:
        return None
    previous = await storage.lookup(db, parent.user_id, parent.portfolio, "revision", previous_id,
                                    sequence=parent.sequence)
    if (not previous or previous.data.get("parameters_base_revision_id") != base.id
            or previous.digest != digest(previous.manifest)):
        return None
    request = await find_request(db, base)
    final = await saved_final(db, parent, base, source, request)
    if not final or request.data.get("final_id") != final.id:
        return None

    published = final.result_json
    if request.data.get("rule_receipts") != published["attempts"]:
        return None
    outputs = {}
    for card, attempt_id in published["attempts"].items():
        identity = f"{card}/workflow-{parent.sequence}"
        attempt = await storage.by_key(db, "attempt", identity, workflow_id=parent.id, revision_id=source.id)
        result = attempt.result_json if attempt else None
        if (not result or attempt.id != attempt_id or attempt.row.status != "partial"
                or attempt.row.completed_at is None or result.get("card") != card
                or result.get("revision_id") != source.id or result.get("analysis_only") is not True
                or result.get("jobs") != 0 or result.get("method") != csv_scorecard.method_version(source.manifest, card)):
            return None
        weights = (request.data.get("rule_preferences") or {}).get(card, {}).get("weights")
        if not weights or result.get("weights") != weights:
            return None
        try:
            recalculated = await asyncio.to_thread(csv_scorecard.calculate, source.manifest, weights, card)
        except ValueError:
            return None
        saved_rows = result.get("rows") or []
        if (len(recalculated) != len(saved_rows) or not any(row["score"] is not None for row in recalculated)
                or [(row.get("listing"), row.get("score")) for row in saved_rows] !=
                [(row["listing"], row["score"]) for row in recalculated]):
            return None
        outputs[card] = result
    rows = await asyncio.to_thread(calculate_final, source.manifest, outputs, published["policy"])
    if rows != published["rows"]:
        return None
    return {"final_id": final.id, "revision_id": source.id, "prior_revision_id": previous.id,
            "attempts": published["attempts"], "listings": len(rows)}


async def previous_us_captures(db, parent, source):
    stages = await db.scalars(select(storage.Stage).where(
        storage.Stage.workflow_id == parent.id,
        storage.Stage.id < source.id, storage.of_kind("revision"),
        storage.Stage.summary_json["manifest"]["run_parameters"]["csv"]["data_as_of"].as_string().is_not(None),
    ).order_by(storage.Stage.id.desc()).limit(12))
    for stage in stages:
        record = storage.Document(stage)
        manifest = record.manifest
        if (manifest.get("owner_id") == parent.user_id and manifest.get("sequence") == parent.sequence
                and manifest.get("market") == "us" and manifest.get("analysis_only") is True
                and record.digest == digest(manifest)):
            yield record


async def recover_saved(db, parent, base, source, request):
    from .degraded_stage2 import ensure_terminal_replay_drained
    from .india_run_technicals import partial_indicator_stocks, recover_partial_indicators

    final = await saved_final(db, parent, base, source, request)
    if not final:
        raise HTTPException(409, "The latest analysis-only input revision and its four saved scorecards are required.")
    await ensure_terminal_replay_drained(db, parent)
    await validate_initial_final(db, parent, base)
    parameters = source.manifest["run_parameters"]
    market = source.manifest["market"]
    if market == "india":
        rows, reasons = await recover_partial_indicators(
            db, source.manifest, parameters["rows"], parameters["csv"]["data_as_of"],
        )
        changed = rows != parameters["rows"]
        provenance = {"csv": {**parameters["csv"], "recovered_from": source.id}}
    else:
        from .market_archive import utc_stamp
        from .us_run_parameters import recover_archived

        replay_at = datetime.now(timezone.utc)
        prior = [record async for record in previous_us_captures(db, parent, source)]
        rows = await recover_archived(db, source.manifest, parameters["rows"],
                                      utc_stamp(parent.created_at), replay_at, prior)
        reasons = {}
        changed = any(row["values"] != parameters["rows"].get(listing, {}).get("values", [None] * len(row["values"]))
                      for listing, row in rows.items())
        provenance = {"archive_recovery": {"recovered_from": source.id, "replayed_at": replay_at.isoformat()}}
    coverage = assess(source.manifest, rows, reasons)
    status = {"available": (bool(partial_indicator_stocks(source.manifest, rows)) if market == "india"
                            else bool(coverage["unavailable"])),
              "missing": len(coverage["unavailable"])}
    if not changed and (not reasons or coverage == parameters.get("input_coverage")):
        return source, {**status, "status": "unchanged",
                        "error": "No additional verified indicators were available."}
    manifest = {**source.manifest, "run_parameters": {**parameters, "rows": rows, "input_coverage": coverage,
                **provenance}}
    revised, recalculated = await save_scores(
        db, parent, base, request, manifest, f"parameters-recovery-{source.id}-{digest(manifest)}", previous=final,
    )
    record(db, parent.id, "parameters.saved_recheck_finished", "parameters", prior_final_id=final.id,
           revision_id=revised.id, final_id=recalculated.id, missing=status["missing"], analysis_only=True)
    return revised, {**status, "status": "completed", "revision_id": revised.id, "final_id": recalculated.id}


async def save_scores(db, parent, base, request, manifest, identity, *, previous=None):
    preferences = request.data.get("rule_preferences") or {}
    if set(preferences) != set(RULES):
        raise HTTPException(409, "Four frozen deterministic rule configurations are required.")
    revision = await storage.append(db, parent.id, "revision", identity,
        {"manifest": manifest, "digest": digest(manifest), "parameters_base_revision_id": base.id})
    previous_attempts = previous.result_json["attempts"] if previous else {}
    attempts, results = {}, {}
    for card in RULES:
        result = await csv_scorecard_runs.save_attempt(
            db, parent, revision, card, preferences[card], recovered_from=previous_attempts.get(card),
        )
        attempts[card], results[card] = result["id"], result
    if previous:
        config = previous.result_json["policy"]
    else:
        weights = {**dict.fromkeys(board.CARDS, 0), **dict.fromkeys(RULES, 100 / len(RULES))}
        config = {**policy(weights, {}, custom_cards=list(RULES)), "aggregation": SCORECARD_MEAN}
    final_rows = calculate_final(manifest, results, config)
    if not fenced(final_rows, {stock["listing"] for stock in base.manifest["stocks"]}):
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
    return revision, final
