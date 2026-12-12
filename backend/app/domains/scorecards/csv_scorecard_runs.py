"""Save account preferences and publish a deterministic attempt on a frozen revision."""

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from app.domains.bottom_fishing import store
from app.domains.runs.workflow_events import record
from . import board, csv_scorecard, storage
from .csv_scorecard_themes import THEMES
from .og_chart_advice import TIGHT_BASE, TIGHT_BASE_CHANNEL_POLICY

PREFERENCE = "scorecards.csv_scorecard_weights.v1"


class FactorWeights(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    version: int = Field(ge=0)
    weights: dict[str, Annotated[Decimal, Field(ge=0, le=100, decimal_places=2)]] = Field(max_length=13)

    @model_validator(mode="after")
    def valid_weights(self):
        if set(self.weights) != set(csv_scorecard.DEFAULTS) or sum(self.weights.values()) != 100:
            raise ValueError("Enter all 13 factor weights totalling exactly 100%.")
        return self


def preference_key(portfolio, card):
    suffix = "" if portfolio == "india" else ".us"
    if card in THEMES:
        return f"{PREFERENCE}.{card}{suffix}"
    return PREFERENCE + suffix


async def settings(db, owner, portfolio="india", card=csv_scorecard.CARD):
    factors = csv_scorecard.factors_for(card)
    defaults = {key: weight for key, _, weight in factors}
    version, weights = await store.latest(db, owner, preference_key(portfolio, card), defaults)
    return {"version": version, "weights": weights, "defaults": defaults,
            "factors": [{"id": key, "label": name} for key, name, _ in factors],
            "calculation": csv_scorecard.calculation_methods(portfolio, card)}


async def save_settings(db, owner, body, portfolio="india", card=csv_scorecard.CARD):
    preference = preference_key(portfolio, card)
    await store.lock(db, owner)
    if card not in (await board.read_board(db, owner, portfolio))["enabled"]:
        raise HTTPException(404, f"Add {board.INTRO[card][0]} to your Stage 3 board first.")
    saved = await settings(db, owner, portfolio, card)
    if saved["version"] != body.version:
        raise HTTPException(409, "These factor weights changed. Reload before saving.")
    weights = {key: float(value) for key, value in body.weights.items()}
    if saved["weights"] != weights:
        store.append(db, owner, preference, weights)
        await db.flush()
        saved = await settings(db, owner, portfolio, card)
    await db.commit()
    return saved


async def saved_output_id(db, workflow_id, revision_id):
    stage = storage.Stage
    data = stage.summary_json
    return await db.scalar(select(stage.id).where(
        stage.workflow_id == workflow_id, storage.of_kind("attempt", revision_id),
        data["card"].as_string() == csv_scorecard.CARD,
        stage.status.in_(("completed", "partial")), data["result"]["scored"].as_integer() > 0,
    ).order_by(stage.id.desc()).limit(1))


def verified_zero_matches(manifest):
    tight_base = [receipt for key, receipt in manifest.get("screener_runs", {}).items()
                  if key.startswith(f"{TIGHT_BASE}:")]
    return bool(tight_base) and all(receipt.get("tight_base_policy") == TIGHT_BASE_CHANNEL_POLICY
                                    and receipt.get("verified_empty") is True for receipt in tight_base)


async def start(db, user, revision_id, body, portfolio="india", card=csv_scorecard.CARD):
    from .router import workflow

    owner = user.id
    theme = THEMES.get(card)
    parent = await workflow(db, owner, portfolio, body.sequence)
    revision = await storage.lookup(db, owner, portfolio, "revision", revision_id,
                                    sequence=body.sequence, card=card)
    if not revision:
        raise HTTPException(404, "The Stage 2 revision is unavailable for this workflow.")
    if theme and revision.manifest.get("strategy", "og") != "og":
        raise HTTPException(422, "Select a Stage 2 revision from OG Strategy.")
    identity = f"{card}/workflow-{body.sequence}"
    saved = await storage.by_key(db, "attempt", identity, workflow_id=parent.id, revision_id=revision_id)
    if saved:
        return {"id": saved.id, "run_id": None}
    configured = await board.read_board(db, owner, portfolio)
    if configured["version"] != body.board_version:
        raise HTTPException(409, "The scorecard board changed during this run. Start a new workflow.")
    if card not in configured["enabled"]:
        raise HTTPException(404, f"{board.INTRO[card][0]} is not installed on this board.")

    preferences = await settings(db, owner, portfolio, card)
    version = csv_scorecard.method_version(revision.manifest, card)
    started = datetime.now(timezone.utc)
    try:
        rows = await asyncio.to_thread(csv_scorecard.calculate, revision.manifest, preferences["weights"], card)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    finished = datetime.now(timezone.utc)
    scored = sum(row["score"] is not None for row in rows)
    no_matches = version == csv_scorecard.CHANNEL_SCORE_VERSION and not rows and verified_zero_matches(revision.manifest)
    status = "completed" if no_matches else "unassessed"
    if scored:
        status = "completed" if all(row["coverage"] == "Complete" for row in rows) else "partial"
    attempt = await storage.append(db, parent.id, "attempt", identity, {"card": card, "settings": {
        "weights": preferences["weights"], "version": preferences["version"], "method": version,
    }}, revision_id=revision_id)
    result = {"id": attempt.id, "revision_id": revision_id, "card": card, "name": board.INTRO[card][0],
              "status": status, "rows": rows, "jobs": 0, "completed": 0, "scored": scored,
              "input_count": len(rows), "as_of": revision.manifest.get("as_of"),
              "weights": preferences["weights"], "method": version,
              "attempt_elapsed_seconds": (finished - started).total_seconds()}
    if no_matches:
        result["no_matches"] = True
    elif not scored:
        result["error"] = (
            "Tight Base had no verified matches and chart coverage was incomplete."
            if version == csv_scorecard.CHANNEL_SCORE_VERSION and not rows
            else "The selected inputs contain no verified, scorable listings."
        )
    attempt.row.summary_json = {**attempt.data, "result": result}
    attempt.row.started_at = started
    attempt.row.completed_at = finished
    attempt.row.status = status
    record(db, parent.id, "scorecard.finished", card, record_id=attempt.id, revision_id=revision.id,
           status=status, listings=len(rows), scored=scored, formula_version=version,
           duration_seconds=result["attempt_elapsed_seconds"])
    await db.commit()
    return {"id": result["id"], "run_id": None}
