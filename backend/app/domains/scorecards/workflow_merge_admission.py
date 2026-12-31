"""Strict same-run OG merge admission; no providers or order operations."""
import json

from fastapi import HTTPException
from sqlalchemy import select

from app.domains.auth.models import ActivityLog
from app.domains.runs.router import AUTO_REBALANCE_ACTIVE_STATUSES
from . import storage
from .degraded_stage2 import exact_sync_receipt, swing_receipt
from .universe import utc
from .workflow_screeners import BATCH, outputs


async def verify_inputs(db, owner, parent, body):
    """Only a completed frozen sync and all selected receipts qualify as full.

    The terminal degraded path admits individually verified incomplete inputs;
    never fall back to the latest unrelated portfolio or earlier Swing output.
    """
    from .screener_parameters_routes import latest_workflow

    if parent.status not in AUTO_REBALANCE_ACTIVE_STATUSES or not await latest_workflow(db, parent):
        raise HTTPException(409, "Workflow cancelled, terminal or superseded.")
    captured, count, _ = await exact_sync_receipt(db, parent)
    if captured is None or type(count) is not int or count < 0:
        raise HTTPException(409, "Exact completed same-run Stage 1 receipt unavailable.")
    marker = await db.scalar(select(ActivityLog).where(
        ActivityLog.user_id == owner, ActivityLog.resource_id == parent.id, ActivityLog.action == BATCH))
    if not marker:
        raise HTTPException(409, "Same-run screener selection was not durably frozen.")
    selected = json.loads(marker.details)["screen_ids"]
    if len(set(selected)) != len(selected):
        raise HTTPException(409, "Duplicate frozen screener selection.")
    states = await outputs(db, owner, parent.id)
    if parent.portfolio == "india":
        from .tight_base_refresh import repin_completed_workflow_charts

        frozen_sources = {key: states[key] for key in selected if key in states}
        states.update(await repin_completed_workflow_charts(db, owner, parent.id, frozen_sources))
    incomplete = []
    for key in selected:
        receipt = states.get(key) or {}
        if (receipt.get("status") != "completed" or type(receipt.get("id")) is not int
                or receipt["id"] <= 0 or type(receipt.get("count")) is not int or receipt["count"] < 0):
            incomplete.append(f"{key}: {receipt.get('error') or receipt.get('status') or 'missing receipt'}")
    if incomplete:
        raise HTTPException(409, "Incomplete same-run sources: " + "; ".join(incomplete))
    run, jobs, swing = await swing_receipt(db, owner, parent)
    stage = await db.scalar(select(storage.Stage).where(
        storage.Stage.workflow_id == parent.id, storage.Stage.stage == "swing"))
    if body.workflow_swing_id is not None or (stage and stage.status != "skipped"):
        if (not run or not swing or swing["status"] != "completed" or run.id != body.workflow_swing_id
                or sorted(set(body.swing_job_ids)) != sorted(jobs)):
            raise HTTPException(409, "Incomplete or different same-run Swing receipt.")
    elif body.swing_job_ids or run or not stage:
        raise HTTPException(409, "Missing explicit same-run Swing receipt or skipped stage.")
    if body.captured_at is not None and utc(body.captured_at) != captured:
        raise HTTPException(409, "Requested portfolio differs from the exact same-run sync.")
    return captured, count, states


def validate_manifest(manifest, captured, count):
    from datetime import datetime

    stocks = manifest.get("stocks", [])
    listings = [row.get("listing") for row in stocks]
    held = [row for row in stocks if row.get("origin") in {"holding", "both"}]
    timestamp = manifest.get("snapshot_at")
    if (not timestamp or utc(datetime.fromisoformat(timestamp)) != captured or len(held) != count
            or manifest.get("holdings_reconciliation") == "valuation_only_partial"
            or any(row.get("origin") in {"holding", "both"} for row in manifest.get("unresolved", []))
            or any(row.get("units") is None or row.get("settled") is None for row in held)):
        raise HTTPException(409, "Merged holdings do not reconcile to the exact same-run snapshot.")
    if (not listings or not all(isinstance(key, str) and ":" in key for key in listings)
            or len(set(listings)) != len(listings)
            or manifest.get("run_parameters", {}).get("eligible") != len(listings)):
        raise HTTPException(409, "No valid unique merged roster or incomplete parameter listing scope.")
