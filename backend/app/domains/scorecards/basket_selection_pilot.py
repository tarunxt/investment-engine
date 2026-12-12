"""Account-scoped admission and a durable audit for preview-only buy reviews."""

import os
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import User
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow
from app.domains.runs.models import AutoRebalanceWorkflowEvent as Event
from app.domains.runs.workflow_events import record
from app.infrastructure.database.session import get_async_db

from . import storage

Market = Literal["india", "indmoney_us"]
VERSION = "og-reviewed-buy-v1"
ALLOWLIST = "CREDX_BASKET_SELECTION_PILOT_ACCOUNTS"
OVERRIDE_EVENT = "basket.entry_override"
router = APIRouter()


class PilotOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observation_id: UUID
    listing: str = Field(pattern=r"^[A-Z]{2,15}:[A-Z0-9][A-Z0-9._&-]{0,47}$")


def explicitly_enabled(owner: int, market: Market) -> bool:
    if type(owner) is not int or owner <= 0 or market not in ("india", "indmoney_us"):
        return False
    scopes = {scope.strip() for scope in os.getenv(ALLOWLIST, "").split(",")}
    return f"{owner}:{market}" in scopes


async def admitted_final(db, owner, market, sequence, final_id, *, lock=False):
    if not explicitly_enabled(owner, market) or sequence <= 0 or final_id <= 0:
        return None
    from .chart_risk_replay import verified_basket_pilot_gate

    workflow_query = select(Workflow).where(
        Workflow.user_id == owner, Workflow.portfolio == market,
        Workflow.sequence == sequence, Workflow.status == "completed",
    )
    if lock:
        workflow_query = workflow_query.with_for_update(of=Workflow)
    workflow = await db.scalar(workflow_query)
    if workflow is None:
        return None
    final = await storage.latest_final(db, owner, market)
    if final is None or final.id != final_id or final.row.workflow_id != workflow.id:
        return None
    if not final.result_json or final.result_json.get("pending_cards"):
        return None
    revision = await storage.lookup(db, owner, market, "revision", final.data.get("revision_id"), sequence=sequence)
    if revision is None or revision.manifest.get("strategy") != "og":
        return None
    if not await verified_basket_pilot_gate(db, owner, market):
        return None
    return final


def contains_listing(rows, dual_venues, listing):
    # Route changes may use the captured alternate venue for the same verified security.
    for row in rows:
        canonical = row.get("listing")
        aliases = (dual_venues.get(canonical) or {}).get("listings", ())
        if listing == canonical or listing in aliases:
            return True
    return False


@router.get("/{market}/basket-selection-pilot/{sequence}/{final_id}")
async def status(market: Market, sequence: int, final_id: int,
                 current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    enabled = await admitted_final(db, current_user.id, market, sequence, final_id) is not None
    return {"enabled": enabled, "version": VERSION if enabled else None}


@router.post("/{market}/basket-selection-pilot/{sequence}/{final_id}/override")
async def override(market: Market, sequence: int, final_id: int, body: PilotOverride,
                   current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    final = await admitted_final(db, current_user.id, market, sequence, final_id, lock=True)
    if final is None:
        raise HTTPException(409, "Reviewed buy selection is unavailable. Reopen the basket in Advisory.")
    result = final.result_json
    if not contains_listing(result.get("rows") or (), result.get("dual_venues") or {}, body.listing):
        raise HTTPException(422, "This listing is absent from the reviewed basket.")
    observation = str(body.observation_id)
    existing = await db.scalar(select(Event).where(
        Event.workflow_id == final.row.workflow_id, Event.observation_id == observation,
    ))
    facts = {"listing": body.listing, "final_id": final.id, "policy_version": VERSION}
    if existing is not None:
        if existing.event_type != OVERRIDE_EVENT or existing.details != facts:
            raise HTTPException(409, "This review identifier already belongs to another event.")
    else:
        record(db, final.row.workflow_id, OVERRIDE_EVENT, "basket", observation_id=observation, **facts)
    await db.commit()
    return {"recorded": True}
