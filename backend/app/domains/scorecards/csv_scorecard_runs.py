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


def coverage_diagnostic(rows):
    from .rebalance_identity import AMBIGUOUS_TATA

    unassessed = sorted({row["listing"] for row in rows if row.get("listing") and row.get("score") is None})
    provisional = sorted({row["listing"] for row in rows if row.get("listing") and row.get("coverage") == "Provisional"})
    listings = unassessed or provisional
    if not listings:
        return None
    sample = ", ".join(listings[:3])
    if len(listings) > 3:
        sample += f" and {len(listings) - 3} more"
    if not unassessed:
        chart_fallbacks = [row for row in rows if row.get("coverage") == "Provisional" and row.get("method") and row.get("channel_verified") is False]
        if chart_fallbacks:
            return f"Required price, moving-average or RSI inputs are missing for {sample}; CSV-only Tight Base scores do not verify channel qualification."
        return f"Required price, moving-average or RSI inputs are missing for {sample}."
    label = f"Scorecard inputs missing for {sample}."
    # Keep the affected tickers in the tile's first line. The remainder is
    # shown on the coverage and output pages as the corrective action.
    if "NSE:TATAMOTORS" in unassessed:
        return f"{label}\n{AMBIGUOUS_TATA}"
    if "NSE:VARUNBEV" in unassessed:
        return f"{label}\nVerify Varun Beverages under NSE:VBL."
    return label


def with_coverage_diagnostic(result):
    if result["status"] not in ("partial", "unassessed"):
        return result
    rows = result["rows"]
    error = result.get("error") or coverage_diagnostic(rows)
    enriched = []
    for row in rows:
        if row.get("score") is not None and row.get("coverage") != "Provisional":
            enriched.append(row)
            continue
        reason = row.get("reason") or coverage_diagnostic([row])
        enriched.append({**row, "reason": reason} if reason else row)
    return {**result, "rows": enriched, **({"error": error} if error else {})}


async def review_swing_listings(db, owner, attempt):
    """Replay rule scoring on the saved inputs after checking unassessed Swing-only rows."""
    from .rebalance_identity import aliases, india_swing_directory, issuer_name, swing_isin, swing_listing_issue

    result = attempt.result_json
    card = attempt.data["card"]
    source = await storage.lookup(db, owner, "india", "revision", attempt.data["revision_id"], card=card)
    if not source:
        raise HTTPException(404, "The scorecard's saved inputs are unavailable.")
    manifest = source.manifest
    scored = {row["listing"] for row in result["rows"] if row["score"] is not None}
    unassessed = {row["listing"] for row in result["rows"] if row["score"] is None}
    stocks = {stock["listing"]: stock for stock in manifest["stocks"]}
    candidates = {stock["listing"]: stock for stock in manifest["stocks"]
                  if stock["listing"] in unassessed and stock["origin"] == "contender" and stock.get("sources")
                  and all(reference.startswith("swing:") for reference in stock.get("screener_runs", ()))}
    excluded = {}
    if candidates:
        master = await india_swing_directory()
        if not master:
            raise HTTPException(503, "The India equity directory is temporarily unavailable. Retry the listing check.")
        redirects = aliases(candidates.values(), master)
        for listing, stock in candidates.items():
            if target := redirects.get(listing):
                if (target in scored and target in stocks and swing_isin(stocks[target], master)
                        and issuer_name(stocks[target].get("name")) == issuer_name(master[target].get("name"))):
                    excluded[listing] = f"Already assessed as the verified listing {target}."
            elif not swing_isin(stock, master):
                excluded[listing] = swing_listing_issue(listing)
    replay = {**manifest, "stocks": [stock for stock in manifest["stocks"] if stock["listing"] not in excluded]}
    rows = await asyncio.to_thread(csv_scorecard.calculate, replay, result["weights"], card)
    complete = sum(row["coverage"] == "Complete" for row in rows)
    provisional = sum(row["coverage"] == "Provisional" for row in rows)
    return {"complete": complete, "provisional": provisional, "unassessed": len(rows) - complete - provisional,
            "excluded": [{"listing": listing, "reason": reason} for listing, reason in sorted(excluded.items())]}


async def start(db, user, revision_id, body, portfolio="india", card=csv_scorecard.CARD, *, active_base=None):
    from app.domains.runs.router import AUTO_REBALANCE_ACTIVE_STATUSES
    from .router import workflow
    from .run_parameter_work import managed
    from .screener_parameters_routes import base_revision, find_request, latest_for_source

    owner = user.id
    theme = THEMES.get(card)
    parent = await workflow(db, owner, portfolio, body.sequence)
    revision = await storage.lookup(db, owner, portfolio, "revision", revision_id,
                                    sequence=body.sequence, card=card)
    if not revision:
        raise HTTPException(404, "The Stage 2 revision is unavailable for this workflow.")
    if revision.manifest.get("analysis_only"):
        raise HTTPException(409, "Use the saved deterministic partial-analysis receipt; no new dispatch.")
    if theme and revision.manifest.get("strategy", "og") != "og":
        raise HTTPException(422, "Select a Stage 2 revision from OG Strategy.")
    identity = f"{card}/workflow-{body.sequence}"
    saved = await storage.by_key(db, "attempt", identity, workflow_id=parent.id, revision_id=revision_id)
    if saved:
        return {"id": saved.id, "run_id": None}
    active = parent.status in AUTO_REBALANCE_ACTIVE_STATUSES
    if active_base is not None:
        baseline = await base_revision(db, owner, portfolio, body.sequence)
        if not active or baseline.id != active_base or (await latest_for_source(db, baseline)).id != revision_id:
            raise HTTPException(409, "This workflow no longer uses that Stage 3 input revision.")
    elif active and managed(revision.manifest):
        request = await find_request(db, revision)
        if request and (not revision.data.get("parameters_base_revision_id") or request.data.get("repair_revision") == revision_id):
            raise HTTPException(409, "Wait for the verified Stage 3 input revision before scoring this workflow.")
    configured = await board.read_board(db, owner, portfolio)
    if configured["version"] != body.board_version:
        raise HTTPException(409, "The scorecard board changed during this run. Start a new workflow.")
    if card not in configured["enabled"]:
        raise HTTPException(404, f"{board.INTRO[card][0]} is not installed on this board.")

    preferences = await settings(db, owner, portfolio, card)
    if active:
        from app.domains.portfolio_events.native_threat import enqueue_from_scorecard

        # A normal merge already recorded this request. A workflow starting
        # from saved merged inputs can use the same durable trigger.
        if await enqueue_from_scorecard(db, parent, revision):
            await db.commit()
    result = await save_attempt(db, parent, revision, card, preferences)
    await db.commit()
    return {"id": result["id"], "run_id": None}


async def save_attempt(db, parent, revision, card, preferences, *, recovered_from=None):
    revision_id = revision.id
    identity = f"{card}/workflow-{parent.sequence}"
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
    analysis_only = bool(revision.manifest.get("analysis_only"))
    if analysis_only:
        no_matches = False
        status = "partial" if scored else "unassessed"
        rows = [{**row, "coverage": "Provisional" if row.get("score") is not None else "Unassessed"} for row in rows]
    attempt = await storage.append(db, parent.id, "attempt", identity, {"card": card, "settings": {
        "weights": preferences["weights"], "version": preferences["version"], "method": version,
    }, **({"recovered_from": recovered_from} if recovered_from else {})}, revision_id=revision_id)
    result = {"id": attempt.id, "revision_id": revision_id, "card": card, "name": board.INTRO[card][0],
              "status": status, "rows": rows, "jobs": 0, "completed": 0, "scored": scored,
              "input_count": len(rows), "as_of": revision.manifest.get("as_of"),
              "weights": preferences["weights"], "method": version,
              "attempt_elapsed_seconds": (finished - started).total_seconds()}
    if analysis_only:
        from .degraded_stage2_policy import BLOCKER

        result.update(analysis_only=True, error=BLOCKER)
    from .protective_shadow import card_output

    result["technical_protection"] = card_output(revision.manifest, card)
    if no_matches:
        result["no_matches"] = True
    elif not scored:
        result["error"] = (
            "Tight Base had no verified matches and chart coverage was incomplete."
            if version == csv_scorecard.CHANNEL_SCORE_VERSION and not rows
            else "The selected inputs contain no verified, scorable listings."
        )
    result = with_coverage_diagnostic(result)
    attempt.row.summary_json = {**attempt.data, "result": result}
    attempt.row.started_at = started
    attempt.row.completed_at = finished
    attempt.row.status = status
    record(db, parent.id, "scorecard.finished", card, record_id=attempt.id, revision_id=revision.id,
           status=status, listings=len(rows), scored=scored, formula_version=version,
           duration_seconds=result["attempt_elapsed_seconds"])
    return result
