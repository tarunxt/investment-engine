"""Pin the exact Zerodha sync used by an auto-rebalance until its audit expires."""

from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import select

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


async def pin_synced_holdings(db, workflow, stage):
    sync_receipt = (stage.summary_json or {}).get("final_inputs")
    if workflow.portfolio != "india" or not isinstance(sync_receipt, dict) or not sync_receipt.get("snapshot_at"):
        return
    try:
        captured_at = utc(datetime.fromisoformat(sync_receipt["snapshot_at"]))
    except (TypeError, ValueError):
        return
    if await frozen_snapshot(db, workflow):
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
