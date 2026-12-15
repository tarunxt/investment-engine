"""Pin the exact Zerodha sync used by an auto-rebalance until its audit expires."""

from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import select

from app.domains.runs.models import AutoRebalanceWorkflowStage
from app.domains.runs.workflow_events import record
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot

from . import storage

KIND = "portfolio_snapshot"
IDENTITY = "sync"


def utc(stamp):
    return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp.astimezone(timezone.utc)


async def frozen_snapshot(db, workflow):
    artifact = await storage.by_key(db, KIND, IDENTITY, workflow_id=workflow.id)
    if artifact:
        data = artifact.data["snapshot"]
        return SimpleNamespace(**{**data, "captured_at": datetime.fromisoformat(data["captured_at"])})
    return None


def sync_capture_at(summary):
    receipt = (summary or {}).get("final_inputs")
    if not isinstance(receipt, dict) or not receipt.get("snapshot_at"):
        return None
    try:
        return utc(datetime.fromisoformat(receipt["snapshot_at"]))
    except (TypeError, ValueError):
        return None


async def workflow_sync_capture_at(db, workflow):
    summary = await db.scalar(select(AutoRebalanceWorkflowStage.summary_json).where(
        AutoRebalanceWorkflowStage.workflow_id == workflow.id,
        AutoRebalanceWorkflowStage.stage == "sync",
        AutoRebalanceWorkflowStage.status == "completed",
    ))
    return sync_capture_at(summary)


async def pin_synced_holdings(db, workflow, stage):
    if workflow.portfolio != "india":
        return
    captured_at = sync_capture_at(stage.summary_json)
    if captured_at is None or await frozen_snapshot(db, workflow):
        return
    snapshot = await db.scalar(select(ZerodhaPortfolioSnapshot).where(
        ZerodhaPortfolioSnapshot.user_id == workflow.user_id,
        ZerodhaPortfolioSnapshot.captured_at == captured_at,
    ))
    if snapshot is None or len(snapshot.holdings) != snapshot.holdings_count:
        record(db, workflow.id, "portfolio.snapshot_unavailable", "sync",
               snapshot_at=captured_at.isoformat())
        return
    await storage.append(db, workflow.id, KIND, IDENTITY, {"snapshot": {
        "id": snapshot.id, "captured_at": utc(snapshot.captured_at).isoformat(),
        "holdings_count": snapshot.holdings_count, "holdings": snapshot.holdings,
        "available_margin": snapshot.available_margin,
    }})
