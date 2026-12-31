import asyncio
import logging
from typing import Annotated, Literal
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .basket_screeners import final_response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import User
from app.domains.portfolio_trades.router import router as portfolio_trades_router
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, RunJob
from app.domains.jobs.models import Job
from app.domains.jobs.output_sources import SOURCE_CONTEXT_KIND
from app.domains.runs.schemas import RunModelTarget as Target
from app.domains.runs.use_cases.create_run import CreateRunUseCase, CreateRunCommand, RunModelTarget
from app.infrastructure.database.session import get_async_db
from app.infrastructure.locks.redis_lock import RedisLock
from app.domains.runs.router import _get_redis
from app.shared.types import UserId
from app.shared.exceptions import AppException
from . import board, custom, rebalance_policy, rebalance_progress
from . import csv_scorecard_runs, workflow_selection
from .csv_scorecard import CARD as CSV_CARD
from .csv_scorecard_themes import CsvCardId, THEMES
from . import technical_attempt, technical_incumbent_cache, technical_queue, us_technical
from .market_policy import compact_technical_legacy, india_technical_for_final, shared_us, us_technical_for_final
from . import threat_recovery, storage, pair_evidence, pair_plan, pair_progress, pair_work, threat_coverage
from .storage import Stage
from .prompts import build_prompt, batches, CARDS, single_job_card
from .scoring import project
from .technical_output import evidence_ids as technical_evidence_ids
from app.domains.recommendation_audit.schemas import Formula
from .final import (
    DEFAULT_WEIGHTS, available_card_weights, calculate_final, compare_formula, compare_rebalance_sizing,
    SCORECARD_MEAN, pin_rebalance_policy, policy, uses_scorecard_mean,
)
from .investor_profiles import VERSION
from .universe import digest, publish_manifest, uses_latest_snapshot, utc
from .research import collect as collect_research
from .chart_risk_replay import EntryReviewReceipt

from . import basket_selection_pilot, og_advice_routes, rebalance_observation

router = APIRouter(prefix="/runs/scorecards", tags=["equity-scorecards"])
router.include_router(basket_selection_pilot.router)
router.include_router(og_advice_routes.router)
router.include_router(rebalance_observation.router)
router.include_router(portfolio_trades_router)
Portfolio = Literal["india","indmoney_us"]
Card = Literal["rebalance","technical","threats","pairwise"]
log = logging.getLogger(__name__)


_packet_fetches = {}


async def shared_history(revision_id, manifest, username, seed=None):
    from .technical_sources import collect
    key = (manifest["owner_id"], revision_id)
    task = _packet_fetches.get(key)
    if task is None:
        task = asyncio.create_task(collect(manifest, username, {"prior_bars": seed} if seed else None, durable=True))
        _packet_fetches[key] = task
        task.add_done_callback(lambda finished: _packet_fetches.pop(key, None))
    return await asyncio.shield(task)


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VerifiedListing(Request):
    symbol: str = Field(pattern=r"^[A-Z0-9.-]{1,24}$")
    venue: Literal["NASDAQ","NYSE","NYSEAMERICAN","NYSEARCA"]
    security_id: str = Field(min_length=1,max_length=100)
    share_class: str = Field(min_length=1,max_length=100)
    source_url: str = Field(pattern=r"^https://[^ /]+/[^ ]+$",max_length=1000)


class MergeParameterPlan(Request):
    cards: list[CsvCardId] = Field(default_factory=list, max_length=4)
    board_version: int = Field(ge=0)
    resume_saved: bool = False


class Publication(Request):
    use_screeners: bool = False
    workflow_screen_batch: bool = False
    include_run_parameters: bool = False
    strict_workflow_merge: bool = False
    parameter_plan: MergeParameterPlan | None = None
    workflow_swing_id: int | None = Field(default=None, gt=0)
    request_key: str = Field(min_length=1,max_length=80)
    sequence: int = Field(gt=0)
    snapshot_id: int | None = Field(default=None,gt=0)
    captured_at: datetime | None = None
    swing_job_ids: list[int] = Field(max_length=500)
    verified_listings: list[VerifiedListing] = Field(default_factory=list,max_length=1000)
    strategy: Literal["og", "bfs"] | None = None

    @model_validator(mode="after")
    def validate_snapshot_reference(self):
        if self.snapshot_id is not None and self.captured_at is None:
            raise ValueError("A reviewed snapshot ID requires its capture timestamp.")
        if self.strict_workflow_merge and not (self.workflow_screen_batch and self.include_run_parameters and self.strategy == "og"):
            raise ValueError("Strict workflow merge is reserved for run-scoped OG inputs.")
        if self.parameter_plan is not None and not self.strict_workflow_merge:
            raise ValueError("An automatic parameter plan requires a strict workflow merge.")
        return self


class Start(Request):
    request_key: str = Field(min_length=1,max_length=80)
    sequence: int = Field(gt=0)
    targets: list[Target] = Field(default_factory=list,max_length=8)
    retry_attempt_id: int | None = Field(default=None,gt=0)
    check_pair_order: bool = False
    score_supported_factors: bool = False
    evidence_only: bool = False
    technical_mode: Literal["auto", "commentary"] | None = None
    pair_mode: Literal['full','balanced'] = 'full'
    estimated_budget_inr: float | None = Field(default=None,gt=0,le=100000,allow_inf_nan=False)
    strategy: Literal["og", "bfs"] | None = None
    rebalance_mode: Literal["shadow", "candidate"] | None = None


class Finalize(Request):
    investor_profile: str | None = None
    formula_version: Literal["coverage-adjusted-v1"] | None = None
    aggregation: Literal["scorecard-mean-v1"] | None = None
    include_recoveries: bool = False
    redistribute_unavailable: bool = False
    pending_cards: list[board.CardId] = Field(default_factory=list, max_length=64)
    selected_cards: list[board.CardId] | None = Field(default=None, max_length=64)
    sequence: int = Field(gt=0)
    attempts: dict[board.CardId,int]
    weights: dict[board.CardId,float]
    factors: dict[Card,dict[str,float]] = Field(default_factory=dict)
    actions: dict[str,float] | None = None
    compare_with: Formula | None = None


async def workflow(db, uid, portfolio, sequence):
    w = await db.scalar(select(Workflow).where(Workflow.user_id==uid,Workflow.portfolio==portfolio,Workflow.sequence==sequence).with_for_update())
    if not w:
        raise HTTPException(404,"Workflow not found")
    return w


async def owned(db, uid, portfolio, kind, record_id, *, lock=False, card=None):
    record = await storage.lookup(db, uid, portfolio, kind, record_id, lock=lock, card=card)
    if not record:
        raise HTTPException(404, "Scorecard record not found")
    return record


@router.get("/{portfolio}/board")
async def scorecard_board(portfolio:Portfolio, db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user),
                          sequence: int | None = None):
    return await board.present(db, user.id, await board.read_board(db, user.id, portfolio), sequence=sequence, portfolio=portfolio)


@router.get("/india/latest-basket")
async def latest_basket(cards: Annotated[list[board.CardId], Query(max_length=64)],
                        db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
                        include_recoveries: bool = False, sequence: Annotated[int | None, Query(gt=0)] = None):
    from .basket_preview import latest_basket as assemble_basket, recovered_basket_preview, workflow_basket_preview

    if include_recoveries and "technical" in cards:
        final = await storage.latest_final(db, user.id, "india", sequence)
        if final:
            preview = await recovered_basket_preview(db, final, user.id, "india")
            return preview or await final_response(db, final, user.id, "india")
        if sequence is not None:
            return None
    if sequence is not None:
        final = await storage.latest_final(db, user.id, "india", sequence)
        if final:
            return await final_response(db, final, user.id, "india")
        return await workflow_basket_preview(db, user.id, sequence, "india", set(cards))
    return await assemble_basket(db, user.id, set(cards))


@router.get("/indmoney_us/latest-basket")
async def us_basket(sequence: Annotated[int, Query(gt=0)], db: AsyncSession = Depends(get_async_db),
                    user: User = Depends(get_current_user), include_recoveries: bool = False):
    from .basket_preview import recovered_basket_preview, us_basket_preview

    final = await storage.latest_final(db, user.id, "indmoney_us", sequence)
    if final:
        if include_recoveries:
            preview = await recovered_basket_preview(db, final, user.id, "indmoney_us")
            if preview:
                return preview
        return await final_response(db, final, user.id, "indmoney_us")
    return await us_basket_preview(db, user.id, sequence)


@router.post("/{portfolio}/board")
async def update_board(portfolio:Portfolio, body:board.BoardChange,db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    legacy_us = portfolio == "indmoney_us" and (body.add or body.remove) in board.PROFILE_CARDS
    return await board.present(db, user.id, await board.save_board(db, user.id, body, portfolio=portfolio, legacy_us=legacy_us),
                               portfolio=portfolio)


@router.post("/india/board/profiles")
async def save_profile_package(body: board.ProfilePackage, db: AsyncSession = Depends(get_async_db),
                               user: User = Depends(get_current_user)):
    return await board.present(db, user.id, await board.save_package(db, user.id, body))


class RefreshWeights(board.BoardChange):
    package_edit: board.PackageEdit | None = None
    expected_final_id: int | None = Field(default=None, gt=0)
    settings_only: bool = False
    preview_cards: list[board.CardId] | None = Field(default=None, min_length=1, max_length=64)


@router.post("/{portfolio}/board/refresh")
async def refresh_weights(body:RefreshWeights, db:AsyncSession=Depends(get_async_db), user:User=Depends(get_current_user), portfolio:Portfolio="india"):
    if body.preview_cards is not None and (portfolio != "india" or not body.settings_only or body.expected_final_id is not None):
        raise HTTPException(422, "Preview refresh requires Zerodha basket settings only.")
    latest = None if body.settings_only else await storage.latest_final(db, user.id, portfolio)
    legacy_us = portfolio == "indmoney_us" and (body.add or body.remove) in board.PROFILE_CARDS
    if portfolio == "indmoney_us" and latest and body.expected_final_id == latest.id:
        prior = await owned(db, user.id, portfolio, "revision", latest.result_json["revision_id"])
        legacy_us = not prior.manifest.get("us_og_rule_capture") and not (set(body.weights) & set(THEMES))
    updated = await board.save_board(db, user.id, body, commit=False, package_edit=body.package_edit, portfolio=portfolio,
                                     legacy_us=legacy_us)
    final = None
    if latest and updated["enabled"]:
        previous = latest.result_json
        # Serialize with Stage 4 and evidence recovery before reading the pinned outputs.
        w = await workflow(db, user.id, portfolio, previous["sequence"])
        latest = await storage.latest_final(db, user.id, portfolio)
        if not latest or latest.row.workflow_id != w.id or body.expected_final_id not in (None, latest.id):
            raise HTTPException(409, "A newer final is available. Reopen the current basket before refreshing.")
        previous = latest.result_json
        weights = {**dict.fromkeys(CARDS, 0), **updated["weights"]}
        attempts = dict(previous["attempts"])
        if weights.get(CSV_CARD) and CSV_CARD not in attempts:
            if csv_attempt := await csv_scorecard_runs.saved_output_id(db, w.id, previous["revision_id"]):
                attempts[CSV_CARD] = csv_attempt
            elif not any(weights.get(card, 0) for card in attempts):
                if body.expected_final_id is not None:
                    raise HTTPException(422, "Run CSV Scorecard on this workflow before refreshing its basket.")
                response = {"board": await board.present(db, user.id, updated, portfolio=portfolio), "final": None}
                await db.commit()
                return response
        pending = [card for card in previous.get("pending_cards", []) if card not in attempts]
        request = Finalize(sequence=w.sequence, attempts=attempts, pending_cards=pending,
                           selected_cards=previous.get("selected_cards"),
                           **{**previous["policy"], "weights": weights, "investor_profile": updated.get("investor_profile")})
        final = await build_final(portfolio, previous["revision_id"], request, db, user, board_version=updated["version"])
        # Verify the same publication read by the basket's allocation history.
        from app.domains.runs.workflow_final_history import workflow_final_history
        end = datetime.now(timezone.utc)
        symbols = {row["listing"].split(":", 1)[1] for row in final["rows"]}
        observations, truncated = await db.run_sync(lambda session: workflow_final_history(
            session, user.id, symbols, end-timedelta(days=5), end, portfolio=portfolio))
        actual = {f"{r['exchange']}:{r['symbol']}": r["score"] for r in observations if r["sequence"] == w.sequence}
        expected = {r["listing"]: r["final"] for r in final["rows"] if r["final"] is not None}
        if truncated or actual != expected:
            raise HTTPException(409, "Basket history could not verify the recalculated final scores. Refresh was rolled back.")
        stage = await db.scalar(select(Stage).where(Stage.workflow_id == w.id, Stage.stage == "actionables").with_for_update())
        summary = stage.summary_json if stage and stage.summary_json else {}
        frozen = summary.get("frozen_final") or {}
        if frozen.get("schema") == final["schema"]:
            stage.summary_json = {**summary, "frozen_final": {**frozen, "final_id": final["id"]}}
    elif body.expected_final_id is not None:
        raise HTTPException(409, "This workflow final is no longer available.")
    response = {"board": await board.present(db, user.id, updated, portfolio=portfolio), "final": final}
    if body.preview_cards is not None:
        from .basket_preview import latest_basket as assemble_basket
        preview = await assemble_basket(db, user.id, set(body.preview_cards), reuse_final=False)
        if preview is None:
            raise HTTPException(422, "This profile has no usable scores from the selected scorecards.")
        response["preview"] = preview
    await db.commit()
    return response


@router.get("/{portfolio}/workflow-selection")
async def read_workflow_selection(portfolio: Portfolio, db: AsyncSession = Depends(get_async_db),
                                  user: User = Depends(get_current_user)):
    return await workflow_selection.read(db, user.id, portfolio)


@router.post("/{portfolio}/workflow-selection")
async def update_workflow_selection(portfolio: Portfolio, body: workflow_selection.EditSelection,
                                    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user)):
    return await workflow_selection.update(db, user.id, portfolio, body)


@router.get("/{portfolio}/{card}/weights")
async def csv_factor_weights(portfolio: Portfolio, card: CsvCardId, db: AsyncSession = Depends(get_async_db),
                             user: User = Depends(get_current_user)):
    return await csv_scorecard_runs.settings(db, user.id, portfolio, card)


@router.post("/{portfolio}/{card}/weights")
async def update_csv_factor_weights(portfolio: Portfolio, card: CsvCardId, body: csv_scorecard_runs.FactorWeights,
                                    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user)):
    return await csv_scorecard_runs.save_settings(db, user.id, body, portfolio, card)


@router.get("/{portfolio}/card-history/{card}")
async def card_history(portfolio: Portfolio, card: board.CardId, db: AsyncSession = Depends(get_async_db),
                       user: User = Depends(get_current_user)):
    records = (await db.execute(select(
        Stage.id, Workflow.sequence, Stage.status, Stage.created_at, Stage.started_at, Stage.completed_at,
        Stage.summary_json["revision_id"].as_integer(), Stage.summary_json["settings"]["targets"],
    ).join(Workflow).where(
        Workflow.user_id == user.id, Workflow.portfolio == portfolio, storage.of_kind("attempt"),
        Stage.summary_json["card"].as_string() == card,
    ).order_by(Stage.id.desc()).limit(50))).all()
    return [{"id": i, "sequence": seq, "status": status, "created_at": created, "started_at": started,
             "completed_at": completed, "revision_id": revision, "targets": targets or []}
            for i, seq, status, created, started, completed, revision, targets in records]


@router.get("/{portfolio}/methodology/{card}")
async def card_methodology(portfolio:Portfolio, card:Card | Literal["bottom"] | CsvCardId, user:User=Depends(get_current_user)):
    return board.methodology(card, portfolio)


@router.post("/{portfolio}/revisions/{revision_id}/custom/{card}/start")
async def start_custom(background:BackgroundTasks,revision_id:int,card:board.CustomKey | Literal["bottom"] | CsvCardId,body:custom.Launch,
                       db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user),portfolio:Portfolio="india"):
    revision = await owned(db, user.id, portfolio, "revision", revision_id)
    if revision.manifest.get("analysis_only"):
        raise HTTPException(409, "Partial Stage 2 is analysis-only; no new scorecard dispatch.")
    if card == "bottom":
        from . import bottom
        return await bottom.start(db, user, revision_id, body, background, portfolio)
    if card == CSV_CARD or card in THEMES:
        return await csv_scorecard_runs.start(db, user, revision_id, body, portfolio, card)
    if portfolio != "india":
        raise HTTPException(404, "This custom scorecard is unavailable for this portfolio")
    return await custom.start(db, user, revision_id, card, body)


@router.get("/{portfolio}/research-performance")
async def research_performance(portfolio:Portfolio, top:int=Query(5,ge=1,le=30), cost_bps:float=Query(10,ge=0,le=100),
                               db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    from .evaluation import evaluate
    return await evaluate(db,user.id,portfolio,top,cost_bps)


@router.get("/{portfolio}/pairwise-ranking-validation")
async def pairwise_ranking_validation(portfolio: Portfolio, db: AsyncSession = Depends(get_async_db),
                                      user: User = Depends(get_current_user)):
    from .pair_trial import ranking_validation
    return await ranking_validation(db, user.id, portfolio)


@router.get("/{portfolio}/pairwise-design")
async def pairwise_design(portfolio: Portfolio, db: AsyncSession = Depends(get_async_db),
                          user: User = Depends(get_current_user)):
    from .pair_design import saved_design
    return await saved_design(db, user.id, portfolio)


@router.get("/{portfolio}/finals/{final_id}/pairwise-preview")
async def pairwise_candidate_preview(
    portfolio: Portfolio, final_id: int,
    method: Literal["bradley_terry", "deterministic", "selective", "without_pairwise"] = "selective",
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .pair_rollout import saved_candidate
    return await saved_candidate(db, user.id, portfolio, final_id, method)


@router.get("/{portfolio}/pairwise-rollout")
async def pairwise_rollout(portfolio: Portfolio, db: AsyncSession = Depends(get_async_db),
                           user: User = Depends(get_current_user)):
    from .pair_rollout import saved_rollout
    return await saved_rollout(db, user.id, portfolio)


@router.get("/{portfolio}/pairwise-trials")
async def pairwise_trials(portfolio:Portfolio,db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    from .pair_trial import saved_trials
    return await saved_trials(db,user.id,portfolio)


@router.get("/{portfolio}/bottom-validation")
async def bottom_validation_report(
    portfolio: Portfolio, response: Response, as_of: date | None = None, start: date | None = None,
    top: int = Query(5, ge=1, le=30), cost_bps: float = Query(10, ge=0, le=100),
    scope: Literal["og", "paper"] = "og",
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .bottom_validation import evaluate
    from app.domains.bottom_fishing.market import INDIA
    from .research import NEW_YORK
    today = datetime.now(INDIA if portfolio == "india" else NEW_YORK).date()
    cutoff = as_of or today
    if cutoff > today or start is not None and start > cutoff:
        raise HTTPException(422, "Choose a historical date window ending on or before today.")
    timings = {}
    report = await evaluate(db, user.id, portfolio, cutoff, start=start, top=top, cost_bps=cost_bps, scope=scope,
                            timings=timings)
    response.headers["Server-Timing"] = ", ".join(f"validation-{phase};dur={milliseconds:.1f}"
                                                   for phase, milliseconds in timings.items())
    return report


@router.get("/{portfolio}/bottom-performance")
async def bottom_performance_report(
    portfolio: Portfolio, scope: Literal["og", "paper"] = "og",
    days: int = Query(90, ge=1, le=365), limit: int = Query(250, ge=5, le=500),
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .bottom_metrics import report
    return await report(db, user.id, portfolio, scope=scope, days=days, limit=limit)


@router.get("/{portfolio}/pairwise-metrics")
async def pairwise_metrics(portfolio: Portfolio, limit: int = Query(60, ge=1, le=100),
                           db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user)):
    from .pair_metrics import saved_metrics

    return await saved_metrics(db, user.id, portfolio, limit=limit)


@router.get("/{portfolio}/technical-metrics")
async def technical_metrics(portfolio:Portfolio, limit:int=Query(60,ge=1,le=120),
                            db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    from .technical_metrics import report
    return await report(db, user.id, portfolio, limit)


@router.get("/india/technical-validation")
async def technical_validation(db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    from .research import INDIA
    from .technical_validation import evaluate
    return await evaluate(db,user.id,datetime.now(INDIA).date())


@router.get("/india/technical-legacy-shadow")
async def india_technical_legacy_shadow(db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    from .technical_shadow_replay import report
    return await report(db, user.id)


@router.get("/indmoney_us/technical-validation")
async def us_technical_validation(db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    from .research import NEW_YORK
    from .technical_validation import evaluate

    return await evaluate(db, user.id, datetime.now(NEW_YORK).date(), portfolio="indmoney_us")


class ExecutionObservation(Request):
    decision: date
    listing: str = Field(pattern=r"^(NSE|BSE):[A-Z0-9&. -]{1,40}$")
    status: Literal["filled","skipped","unfilled"]
    entry_session: date | None = None
    exit_session: date | None = None
    entry_fill: float | None = Field(default=None,gt=0,allow_inf_nan=False)
    exit_fill: float | None = Field(default=None,gt=0,allow_inf_nan=False)
    entry_reference: float | None = Field(default=None,gt=0,allow_inf_nan=False)
    exit_reference: float | None = Field(default=None,gt=0,allow_inf_nan=False)
    entry_fees_per_share: float | None = Field(default=None,ge=0,allow_inf_nan=False)
    exit_fees_per_share: float | None = Field(default=None,ge=0,allow_inf_nan=False)


@router.post("/india/technical-execution-review")
async def technical_execution_review(observations:list[ExecutionObservation],db:AsyncSession=Depends(get_async_db),
                                     user:User=Depends(get_current_user)):
    if len(observations)>5000:
        raise HTTPException(422,"At most 5,000 dated observations per evaluation")
    if len({(r.decision,r.listing) for r in observations})!=len(observations):
        raise HTTPException(422,"Duplicate decision and listing in execution observations")
    from .technical_validation import evaluate
    return await evaluate(db,user.id,datetime.now(timezone.utc).date(),executions=observations)


@router.post("/{portfolio}/workflows/{sequence}/degraded-merge")
async def degraded_merge(portfolio:Portfolio, sequence:int, db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user),
                         resume_native_revision_id:int | None=None):
    from app.core.recovery import recovery_mode
    from .degraded_stage2 import recover, resume_existing_native

    if resume_native_revision_id is None:
        from app.domains.bottom_fishing.store import lock

        await lock(db, user.id)
    parent = await workflow(db, user.id, portfolio, sequence)
    if recovery_mode() and (parent.status not in {"failed", "interrupted"} or parent.completed_at is None):
        raise HTTPException(409, "Analysis-only recovery requires a terminal failed or interrupted workflow")
    if resume_native_revision_id is not None:
        if resume_native_revision_id <= 0:
            raise HTTPException(422, "Positive exact partial revision ID required")
        return await resume_existing_native(db, user, parent, resume_native_revision_id)
    return await recover(db, user, parent)


@router.get("/{portfolio}/workflows/{sequence}/coverage")
async def workflow_coverage(portfolio:Portfolio, sequence:int, db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    from .coverage import available
    return await available(db,user.id,portfolio,sequence)


@router.get("/{portfolio}/workflows/{sequence}/technical-coverage")
async def workflow_technical_coverage(portfolio:Portfolio, sequence:int, db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    from .coverage import available
    return await available(db, user.id, portfolio, sequence, technical_only=True)


@router.get("/{portfolio}/workflows/{sequence}/chart-risk-replay")
async def workflow_chart_risk_replay(
    portfolio: Portfolio, sequence: int, response: Response,
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .chart_risk_replay import report
    response.headers["Cache-Control"] = "private, no-store"
    return await report(db, user.id, portfolio, sequence)


@router.post("/{portfolio}/workflows/{sequence}/chart-risk-replay/entry-observation")
async def workflow_entry_review_observation(
    portfolio: Portfolio, sequence: int, body: EntryReviewReceipt,
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .chart_risk_replay import save_entry_review
    return await save_entry_review(db, user.id, portfolio, sequence, body)


@router.post("/india/workflows/{sequence}/prepare-swing-source")
async def prepare_saved_swing(sequence: int, db: AsyncSession = Depends(get_async_db),
                              user: User = Depends(get_current_user), use_latest: bool = False):
    from .swing_recovery import prepare_swing_source
    parent = await workflow(db, user.id, "india", sequence)
    revision = await prepare_swing_source(db, user.id, parent, use_latest=use_latest)
    manifest = revision.manifest
    result = {"id": revision.id, "sequence": sequence, "listings": len(manifest["stocks"]),
              "snapshot_id": manifest["snapshot_id"], "swing_job_ids": manifest["swing_job_ids"]}
    await db.commit()
    return result


@router.post("/{portfolio}/revisions")
async def publish(portfolio:Portfolio, body:Publication, db:AsyncSession=Depends(get_async_db),
                  user:User=Depends(get_current_user), background: BackgroundTasks = None):
    if body.strict_workflow_merge:
        from app.domains.bottom_fishing.store import lock

        await lock(db, user.id)
    w=await workflow(db,user.id,portfolio,body.sequence)
    previous=await storage.by_key(db, "revision", body.request_key, workflow_id=w.id)
    if previous:
        m=previous.manifest
        if body.strict_workflow_merge:
            from .screener_parameters_routes import latest_workflow
            from app.domains.runs.router import AUTO_REBALANCE_ACTIVE_STATUSES

            if w.status not in AUTO_REBALANCE_ACTIVE_STATUSES or not await latest_workflow(db, w):
                raise HTTPException(409, "Workflow cancelled, terminal or superseded.")
        if m.get("strategy") and body.strategy and m["strategy"] != body.strategy:
            raise HTTPException(409, "Publication key already names a different strategy")
        latest = uses_latest_snapshot(body, portfolio)
        saved_as_latest = m.get("snapshot_selection") == "latest" or (
            portfolio == "india" and bool(m.get("workflow_screen_batch"))
        )
        snapshot_matches = latest == saved_as_latest and (
            latest or (body.snapshot_id in (None, m["snapshot_id"]) and
                       (body.strict_workflow_merge and body.captured_at is None or
                        utc(datetime.fromisoformat(m["snapshot_at"])) == utc(body.captured_at)))
        )
        if (not snapshot_matches
                or bool(m.get("strict_workflow_merge")) != body.strict_workflow_merge
                or m.get("parameter_plan") != (body.parameter_plan.model_dump() if body.parameter_plan else None)
                or bool(m.get("workflow_screen_batch")) != body.workflow_screen_batch
                or m.get("workflow_swing_id") != body.workflow_swing_id
                or m.get("verified_listings", []) != [v.model_dump() for v in body.verified_listings]
                or m.get("requested_swing_jobs", m["swing_job_ids"]) != sorted(set(body.swing_job_ids))):
            raise HTTPException(409,"Publication key already names different source inputs")
        return {"id":previous.id,"manifest":m,"digest":previous.digest}
    strict_inputs = None
    if body.strict_workflow_merge:
        from .workflow_merge_admission import verify_inputs

        strict_inputs = await verify_inputs(db, user.id, w, body)
        # The old India client latest-snapshot hint still resolves the pinned
        # sync; US uses the exact recorded capture. Never read a current import.
        body = body.model_copy(update={"captured_at": strict_inputs[0]})
    if portfolio == "india" and body.use_screeners:
        from .screener_manifest import publish_with_screeners
        m = await publish_with_screeners(db, user.id, w, body,
                                         verified_workflow_outputs=strict_inputs[2] if strict_inputs else None)
    elif portfolio == "indmoney_us" and body.workflow_screen_batch:
        from .screener_manifest import publish_us_with_screeners
        m = await publish_us_with_screeners(db, user.id, w, body)
    elif portfolio == "indmoney_us" and body.use_screeners:
        from .screener_manifest import publish_us_standalone
        m = await publish_us_standalone(db, user.id, w, body)
    else:
        m = await publish_manifest(db, user.id, w, body)
        if portfolio == "india":
            from .rebalance_identity import merge_dual_venues
            m = await merge_dual_venues(m)
    if body.strategy:
        m = {**m, "strategy": body.strategy}
    from .universe_scope import FULL_UNIVERSE, uses_full_universe

    if uses_full_universe(body):
        m["scorecard_candidate_scope"] = FULL_UNIVERSE
    if body.include_run_parameters:
        from .screener_parameters import initialize

        await initialize(db, user.id, w, m)
    if strict_inputs:
        from .workflow_merge_admission import validate_manifest

        validate_manifest(m, strict_inputs[0], strict_inputs[1])
        m["strict_workflow_merge"] = True
        if body.parameter_plan is not None:
            m["parameter_plan"] = body.parameter_plan.model_dump()
    record=await storage.append(db, w.id, "revision", body.request_key, {"digest": digest(m), "manifest": m})
    if strict_inputs:
        from .screener_parameters_routes import ensure_normal_request

        await ensure_normal_request(db, user, w, record, body.parameter_plan)
    out={"id":record.id,"manifest":m,"digest":record.digest}
    threat_request = None
    if body.workflow_screen_batch or body.include_run_parameters:
        from app.domains.portfolio_events.native_threat import enqueue_stage

        threat_request = await enqueue_stage(db, w, record)
    await db.commit()
    if threat_request and background is not None:
        from app.domains.portfolio_events.native_threat_tasks import nudge

        background.add_task(nudge)
    if (portfolio == "india" or shared_us("rebalance")) and m["stocks"]:
        from .tasks import warm_rebalance_sources
        from app.core.recovery import recovery_mode
        if not recovery_mode():
            try:
                args = (user.id, record.id) if portfolio == "india" else (user.id, record.id, portfolio)
                await asyncio.to_thread(warm_rebalance_sources.delay, *args)
            except Exception:
                import logging
                logging.getLogger(__name__).exception("Rebalance prefetch unavailable for revision %s",record.id)
    return out


@router.post("/india/revisions/{revision_id}/refresh-screeners")
async def refresh_screeners(revision_id:int, db:AsyncSession=Depends(get_async_db), user:User=Depends(get_current_user)):
    revision = await owned(db, user.id, "india", "revision", revision_id)
    if revision.manifest.get("analysis_only"):
        raise HTTPException(409, "Partial analysis revision is immutable.")
    from .screener_manifest import refresh
    return {"id": await refresh(db, user, revision_id)}


@router.post("/{portfolio}/revisions/{revision_id}/rebalance/readiness")
async def rebalance_preflight(revision_id:int,db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user),portfolio:Portfolio="india"):
    if portfolio != "india" and not shared_us("rebalance"):
        raise HTTPException(404,"Shared Rebalance readiness is unavailable for this portfolio")
    from .rebalance_readiness import prepare, checklist
    rev=await owned(db,user.id,portfolio,"revision",revision_id,card="rebalance")
    packet=await prepare(db,rev,user.id,user.username)
    return checklist(packet.data["research"])


@router.get("/{portfolio}/revisions")
async def revisions(portfolio:Portfolio, db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    records=(await db.execute(select(Stage.id,Workflow.sequence,Stage.created_at).join(Workflow).where(
        storage.of_kind("revision"),Workflow.user_id==user.id,Workflow.portfolio==portfolio)
        .order_by(Workflow.sequence.desc(), Stage.id.desc()).limit(100))).all()
    return [{"id":i,"sequence":seq,"created_at":at} for i,seq,at in records]


@router.get("/{portfolio}/revisions/{revision_id}")
async def detail(portfolio:Portfolio,revision_id:int,db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user),
                 card:board.CardId | None=None, latest_parameters: bool = False):
    rev=await owned(db,user.id,portfolio,"revision",revision_id,card=card)
    if latest_parameters:
        from .screener_parameters_routes import latest_for_source

        enriched = await latest_for_source(db, rev)
        rev = storage.Document(enriched.row, card)
    attempts=(await db.execute(select(Stage.id,Stage.summary_json["card"].as_string(),Stage.run_id,Stage.status,
                                      Stage.summary_json["technical_evidence_id"].as_integer()).where(
        storage.of_kind("attempt",rev.id),
        Stage.summary_json["settings"]["risk_only"].as_boolean().is_not(True)).order_by(Stage.id.desc()))).all()
    # Present a linked paid review as one catalogue attempt. Its evidence is directly addressable.
    reviewed = {evidence for _, _, run, _, evidence in attempts if run is not None and evidence is not None}
    finals=(await db.execute(select(Stage.id,Stage.summary_json["digest"].as_string()).where(
        storage.of_kind("final",rev.id)).order_by(Stage.id.desc()))).all()
    return {"id":rev.id,"manifest":rev.manifest,"digest":rev.digest,"attempts":[{"id":i,"card":c,"run_id":r,**({} if status in ("completed","partial","unassessed") else {"terminal":False})} for i,c,r,status,evidence in attempts if i not in reviewed and not (evidence and status == "failed")],
            "finals":[{"id":i,"digest":d} for i,d in finals],"default_weights":DEFAULT_WEIGHTS}


@router.post("/{portfolio}/revisions/{revision_id}/{card}/start")
async def start(portfolio:Portfolio,revision_id:int,card:Card,body:Start,db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    return await start_scorecard(portfolio,revision_id,card,body,db,user)


async def start_technical(portfolio, rev, body, db, user):
    from .technical_output import assignment_contract, carry_parent, ensure_ledgers, legacy_eligible
    from .technical_validation import stage4_validated

    owner, username, manifest, revision_id = user.id, user.username, rev.manifest, rev.id
    identity = "technical/" + body.request_key
    if len(body.targets) > 1:
        raise HTTPException(422, "Choose exactly one model for this scorecard.")
    if body.check_pair_order:
        raise HTTPException(422, "Extra reversed-order jobs are disabled.")
    if body.retry_attempt_id and (body.evidence_only or not body.targets):
        raise HTTPException(422, "Commentary retry needs a model. Use evidence recovery to check market data.")
    w = await workflow(db, owner, portfolio, body.sequence)
    rev = await owned(db, owner, portfolio, "revision", revision_id, lock=True, card="technical")
    settings = {"targets": [target.model_dump() for target in body.targets], "parent": body.retry_attempt_id,
                "evidence_only": body.evidence_only, "technical_mode": body.technical_mode}
    previous = await storage.by_key(db, "attempt", identity, revision_id=rev.id)
    if previous:
        archived = previous.data["settings"]
        if previous.row.workflow_id != w.id or any(archived.get(key, False if key == "evidence_only" else None) != value
                                                   for key, value in settings.items()):
            raise HTTPException(409, "Attempt key already names different inputs")
        child = await technical_attempt.latest_child(db, owner, portfolio, previous)
        return technical_attempt.response(previous, child)
    if w.status == "cancelled":
        raise HTTPException(409, "This workflow was cancelled")

    packet = await storage.by_key(db, "packet", "technical-v3", revision_id=rev.id)
    parent_result = None
    if body.retry_attempt_id:
        parent = await owned(db, owner, portfolio, "attempt", body.retry_attempt_id)
        parent_result = parent.result_json
        if (parent.data["revision_id"] != rev.id or parent.data["card"] != "technical" or not parent_result
                or parent_result.get("scoring_version") != 3 or parent.row.status == "processing"):
            raise HTTPException(422, "Select a finished Technical v3 attempt from this revision")
        packet_id = parent.data["settings"].get("packet_id")
        if not packet_id:
            raise HTTPException(422, "Collect verified market evidence before requesting commentary")
        packet = await owned(db, owner, portfolio, "packet", packet_id)
        method = parent_result.get("stage4_method", "legacy")
    elif portfolio == "india":
        use_v3 = india_technical_for_final() or await stage4_validated(db, owner, manifest["as_of"])
        method = "v3" if use_v3 else "legacy"
    else:
        method = "v3" if us_technical_for_final() else "legacy"
    settings.update(stage4_method=method, assignments=[])
    if portfolio != "india":
        settings["shared_scorecard"] = True
    attempt = await storage.append(db, w.id, "attempt", identity, {"card": "technical", "settings": settings},
                                   revision_id=rev.id)
    pending = ensure_ledgers(manifest, {"version": 3, "technical": {}, "listings": {}, "calendars": {}})
    placeholder = technical_attempt.view(attempt, manifest, pending, method=method, state="processing",
                                         message="Collecting verified market evidence.")
    technical_attempt.save(attempt, placeholder, data_recovery=True)
    await technical_queue.enqueue(db, attempt, placeholder, portfolio=portfolio, start_delay=120)
    evidence_id, wf_id, sequence, label = attempt.id, w.id, w.sequence, w.label
    await db.commit()

    source_error = False
    if packet is None:
        try:
            history = await pair_evidence.latest_history(db, revision_id)
            required = {row["listing"] for row in manifest["stocks"]}
            if history and not required.issubset(history.get("technical", {})):
                history = None
            seed = None
            if history is None and portfolio == "india":
                from .technical_history import prior_bars

                seed = await prior_bars(db, manifest, required)
            await db.commit()
            research = history or (await shared_history(revision_id, manifest, username, seed) if seed
                                   else await shared_history(revision_id, manifest, username))
            if not isinstance(research, dict) or research.get("version") != 3:
                raise ValueError("Market data returned an invalid Technical evidence packet")
        except Exception:
            log.exception("Technical evidence collection failed for attempt %s", evidence_id)
            await db.rollback()
            source_error = True
            research = pending
        rev = await owned(db, owner, portfolio, "revision", revision_id, lock=True, card="technical")
        key = f"technical-v3/failed/{evidence_id}" if source_error else "technical-v3"
        packet = await storage.by_key(db, "packet", key, revision_id=revision_id)
        if packet is None:
            packet = await storage.append(db, wf_id, "packet", key, {"research": research}, revision_id=revision_id)
    settings["packet_id"] = packet.id
    research = ensure_ledgers(manifest, packet.data["research"])
    if parent_result:
        research = carry_parent(research, parent_result)
    mode = "commentary" if body.technical_mode == "commentary" else None
    if body.technical_mode == "auto" and compact_technical_legacy():
        mode = "legacy"
    assignments = []
    reused_grades = {}
    explicit_evidence = (body.evidence_only or not body.targets or
                         body.technical_mode == "auto" and (portfolio != "india" or method == "v3"))
    if not explicit_evidence:
        def eligible(key):
            if mode == "legacy":
                return research.get("legacy_baselines", {}).get(key) is None and legacy_eligible(research, key)
            if parent_result and key in research.get("carried_comments", {}):
                return False
            return research["technical"][key]["score"] is not None

        selected = {stock["listing"] for stock in manifest["stocks"] if eligible(stock["listing"])}
        if mode == "commentary":
            selected = technical_attempt.commentary_candidates(research["technical"], selected)
        elif portfolio == "india" and method == "legacy":
            model = technical_incumbent_cache.pinned_model(settings["targets"][0])
            if model:
                needed = {key for key in selected if research.get("legacy_baselines", {}).get(key) is None}
                fingerprints = technical_incumbent_cache.exact_inputs(research, needed, mode)
                reused_grades = await technical_incumbent_cache.find(db, owner, evidence_id, model, fingerprints)
                selected -= reused_grades.keys()
                settings["technical_incumbent_inputs"] = {key: fingerprints[key] for key in fingerprints.keys() & selected}
                if reused_grades:
                    settings["technical_incumbent_reuse"] = reused_grades
                    research = technical_incumbent_cache.apply(research, reused_grades)
        assignments = [(ready, []) for keys, _ in batches(manifest["stocks"], "technical", portfolio=portfolio)
                       if (ready := [key for key in keys if key in selected])]
    message = ("Market evidence collection failed. Evidence recovery is available." if source_error else
               "Scored from verified market evidence. No model job requested." if explicit_evidence else
               "Verified market evidence saved. Model review is pending." if assignments else
               "Reused the incumbent grades for matching verified evidence. No model job requested." if reused_grades else
               "No eligible verified listings need model review.")
    attempt = await owned(db, owner, portfolio, "attempt", evidence_id, lock=True)
    base = technical_attempt.view(attempt, manifest, research, method=method, message=message)
    base["commentary_status"] = "pending" if assignments else "skipped"
    technical_incumbent_cache.audit(base, reused_grades)
    technical_attempt.save(attempt, base, settings=settings)
    await technical_queue.refresh_start(db, attempt, base, portfolio=portfolio)
    child = None
    if assignments:
        child_settings = {**settings, "assignments": assignments, "technical_model_mode": mode}
        child = await storage.append(db, wf_id, "attempt", f"technical/model/{attempt.id}",
                                     {"card": "technical", "settings": child_settings,
                                      "technical_evidence_id": attempt.id, "technical_root": attempt.id,
                                      "technical_preview": base["technical_counts"]}, revision_id=revision_id)
        attempt.row.summary_json = {**attempt.data, "technical_commentary_id": child.id}
    await db.commit()
    if not child:
        return technical_attempt.response(attempt)

    child_id, evidence_id = child.id, attempt.id
    redis = None
    try:
        absent = {row["listing"] for row in manifest["stocks"] if row["origin"] == "contender" and row["units"] == 0}
        contexts = tuple({"kind": SOURCE_CONTEXT_KIND, "market": manifest["market"], "scorecard_batch": {
            "kind": "equity_scorecard_batch_v1", "card": "technical", "listings": keys,
            "absent_contenders": sorted(absent.intersection(keys)),
            **({"technical_records": assignment_contract(keys, research, mode)} if mode else
               {"technical_v3": {key: technical_evidence_ids(research["technical"][key]) for key in keys}}),
        }} for keys, _ in assignments)
        prompts = tuple(build_prompt(rev,"technical",keys,pairs,research,**({"technical_mode": mode} if mode else {}))
                        for keys, pairs in assignments)
        redis = _get_redis()
        result = await CreateRunUseCase(db, RedisLock(redis)).execute(CreateRunCommand(
            prompt=prompts[0], batch_prompts=prompts, scorecard_batches=contexts, scorecard_attempt_id=child_id,
            targets=[RunModelTarget(**target.model_dump()) for target in body.targets], user_id=UserId(owner),
            allow_parallel=True, auto_rebalance_portfolio=portfolio, auto_rebalance_sequence=sequence,
            auto_rebalance_label=f"{label} (Technical Scan)"))
        return {"id": child_id, "run_id": result.id, "scoring_version": 3, "evidence_id": evidence_id}
    except Exception:
        log.exception("Could not complete Technical model dispatch for evidence output %s", evidence_id)
        await db.rollback()
        attempt = await owned(db, owner, portfolio, "attempt", evidence_id, lock=True)
        child = await owned(db, owner, portfolio, "attempt", child_id, lock=True)
        # The run and its queue obligations may already have committed before a transport error.
        if child.row.run_id is None:
            child.row.status = "failed"
            child.row.summary_json = {**child.data, "technical_dispatch_failed": True}
            technical_attempt.save(attempt, {**attempt.result_json, "commentary_status": "unavailable",
                "research_notices": [*attempt.result_json["research_notices"], "Model dispatch unavailable. Verified scores are saved."]})
        await db.commit()
        return technical_attempt.response(attempt, child)
    finally:
        if redis is not None:
            try:
                await redis.aclose()
            except Exception:
                log.exception("Could not close the Technical model Redis connection")


async def start_scorecard(portfolio,revision_id,card,body,db,user,*,managed=False,blocked_pairs=(),retry_counts=None):
    owner = user.id
    current_board = await board.read_board(db, owner, portfolio)
    if card in current_board.get("removed", []):
        raise HTTPException(409, "Add this scorecard to the strategy before starting a new attempt.")
    rev = await owned(db,owner,portfolio,"revision",revision_id,card=card)
    if rev.manifest.get("analysis_only"):
        raise HTTPException(409, "Partial Stage 2 is analysis-only; no new scorecard dispatch.")
    pair_v3 = card == "pairwise" and (portfolio == "india" or shared_us(card))
    if not rev.manifest["stocks"] and not pair_v3:
        raise HTTPException(422,"Resolve the flagged Stage 2 listing identities before scoring")
    if card == "technical" and (portfolio == "india" or shared_us(card)):
        return await start_technical(portfolio, rev, body, db, user)
    if card != "technical" and (not body.targets or body.technical_mode):
        raise HTTPException(422, "Select a model for this scorecard. Technical mode applies only to Technical.")
    identity = card + "/" + body.request_key
    if card=="pairwise" and body.retry_attempt_id and (portfolio=="india" or shared_us(card)):
        identity=f"pairwise/resume/{body.sequence}/{body.retry_attempt_id}/{body.pair_mode}" + ("/evidence" if body.evidence_only else "")
    technical_us = portfolio == "indmoney_us" and card == "technical"
    shared_threats = card == "threats" and (portfolio == "india" or shared_us(card))
    if shared_threats:
        from . import threat_workflow
        if threat_workflow.enabled(portfolio):
            return await threat_workflow.admit(db, user, portfolio, rev, body)
    rebalance_v2 = card == "rebalance" and (portfolio == "india" or shared_us(card))
    if body.rebalance_mode and not rebalance_v2:
        raise HTTPException(422, "Rebalance mode applies only to the shared Rebalance scorecard.")
    strategy = rev.manifest.get("strategy")
    if rebalance_v2 and body.strategy and strategy and body.strategy != strategy:
        raise HTTPException(409, "Rebalance must use this Stage 2 revision's strategy.")
    packet_key = "rebalance-preflight-v1" if rebalance_v2 else "pairwise-v3" if pair_v3 else "market-v2"
    shared = pair_v3 or rebalance_v2
    repair_fields={}
    prior_rebalance_policy = None
    if rebalance_v2 and body.retry_attempt_id:
        from .rebalance_recovery import gaps
        original=await owned(db,owner,portfolio,"attempt",body.retry_attempt_id)
        if original.data.get("revision_id")!=rev.id or original.data.get("card")!=card or not original.result_json or (portfolio != "india" and original.result_json.get("rebalance_version")!=2):
            raise HTTPException(422,"Select a finished Rebalance output from this Stage 2 revision")
        original_settings = original.data["settings"]
        prior_rebalance_policy = original_settings.get("rebalance_policy")
        if original_settings.get("requested_targets", original_settings.get("targets")) != [t.model_dump() for t in body.targets]:
            raise HTTPException(422,"Use the original Rebalance model slots for repair")
        if prior_rebalance_policy and prior_rebalance_policy.get("mode") == "candidate":
            raise HTTPException(422, "This attempt already used bounded thesis repair. Refresh evidence or start a new Rebalance attempt.")
        repair_fields=gaps(original.result_json)
        if not repair_fields:
            raise HTTPException(422,"All applicable Rebalance factors and sizing fields are present")
        identity=f"rebalance/repair/{body.retry_attempt_id}/{body.request_key}"
        packet_key="rebalance/repair/"+str(body.retry_attempt_id)+"/"+body.request_key
    packet = await storage.by_key(db,"packet",packet_key,revision_id=rev.id) if shared else None
    if shared_threats and not body.retry_attempt_id:
        packet = await storage.by_key(db,"packet","threats-v3",revision_id=rev.id)
    already_started = await storage.by_key(db,"attempt",identity,revision_id=rev.id)
    if not already_started and single_job_card(portfolio, card):
        if len(body.targets) != 1:
            raise HTTPException(422, "Choose exactly one model for this scorecard.")
        if body.check_pair_order:
            raise HTTPException(422, "Pairwise uses the selected model across comparison batches. Extra reversed-order jobs are disabled.")
    research = packet.data["research"] if packet else {}
    prior_packet = None
    history = None
    if not already_started and not packet and not (pair_v3 and body.retry_attempt_id):
        manifest = rev.manifest
        username = user.username
        wanted = None
        if shared_threats and body.retry_attempt_id:
            from .threat_output import target_gaps
            prior = await owned(db,owner,portfolio,"attempt",body.retry_attempt_id)
            if prior.data["revision_id"] != rev.id or prior.data["card"] != "threats" or not prior.result_json:
                raise HTTPException(422,"Select a finished Threats output from this revision")
            if portfolio != "india" and prior.result_json.get("assessment_version") != 3:
                raise HTTPException(422,"Use a new Threats run for this historical scorecard version")
            if body.targets[0].model_dump() not in prior.data["settings"]["targets"]:
                raise HTTPException(422,"Select the original Threats model for recovery")
            prior_packet = await pair_evidence.attempt_packet(db, prior)
            wanted = target_gaps(prior.result_json["rows"])
            if not wanted:
                raise HTTPException(422,"All Threats categories are resolved")
        if shared_threats and portfolio == "india":
            history = await threat_recovery.saved_inputs(db,rev.id)
        elif shared:
            history = await pair_evidence.latest_history(db,rev.id)
        seed=None
        if pair_v3 and portfolio == "india" and manifest["stocks"]:
            from .technical_history import pairwise_prior_bars
            seed = await pairwise_prior_bars(db, manifest, [s["listing"] for s in manifest["stocks"]])
        await db.commit()
        if shared_threats:
            if portfolio == "india":
                from .threat_sources import collect
                research = await collect(manifest, username, wanted, previous=prior_packet, venue_history=history)
            else:
                from .threat_us import collect
                research = await collect(manifest, wanted, previous=prior_packet)
        elif rebalance_v2:
            from .rebalance_readiness import prepare
            previous = None
            if body.retry_attempt_id:
                previous = await pair_evidence.attempt_packet(db,original)
            if body.retry_attempt_id and original.data.get("data_recovery") and previous:
                packet=await owned(db,owner,portfolio,"packet",original.data["settings"]["packet_id"])
            else:
                packet=await prepare(db,rev,owner,username,previous,refresh=bool(body.retry_attempt_id))
            research=packet.data["research"]
        elif pair_v3:
            from .technical_sources import collect
            base = history or {}
            news = await pair_evidence.news(manifest) if manifest["stocks"] else {}
            initial = pair_evidence.reconcile(manifest, base, news)
            missing = {k for k, packet in initial["packets"].items() if not pair_plan.ready(packet)}
            if missing:
                history = await collect(manifest, username, {**base, "prior_bars": seed}, missing, pair_repair=True)
                research = pair_evidence.reconcile(manifest, history, news)
            else:
                research = initial
        elif technical_us:
            try:
                research = await us_technical.collect(manifest)
            except Exception:
                log.exception("Legacy US Technical evidence collection failed for Stage 2 revision %s", revision_id)
                reason = "US market evidence temporarily unavailable"
                research = {"us_technical_version": 1, "listings": {}, "sessions": [],
                            "notices": [reason], "gaps": {row["listing"]: reason for row in manifest["stocks"]}}
        else:
            research = await collect_research(manifest,card,username=username)
    w=await workflow(db,owner,portfolio,body.sequence)
    rev=await owned(db,owner,portfolio,"revision",revision_id,lock=True,card=card)
    config={"targets":[t.model_dump() for t in body.targets],"parent":body.retry_attempt_id}
    if rebalance_v2 and body.score_supported_factors:
        config["score_supported_factors"] = True
    if rebalance_v2 and packet:
        config["packet_id"]=packet.id
    if portfolio != "india" and (shared or shared_threats):
        config["shared_scorecard"] = True
    if pair_v3:
        config.update(pair_mode=body.pair_mode,estimated_budget_inr=body.estimated_budget_inr)
        if body.evidence_only:
            config["evidence_only"]=True
    existing=await storage.by_key(db,"attempt",identity,revision_id=rev.id)
    if existing:
        settings = existing.data["settings"]
        checked = {**settings, "targets": settings.get("requested_targets", settings.get("targets"))}
        if (bool(settings.get("check_pair_order")) != body.check_pair_order or existing.row.workflow_id != w.id
                or settings.get("requested_rebalance_mode") != body.rebalance_mode
                or any(checked.get(k, "full" if k=="pair_mode" else None) != v for k,v in config.items()
                       if k not in ("packet_id", "shared_scorecard"))):
            raise HTTPException(409,"Attempt key already names different inputs")
        return {"id":existing.id,"run_id":existing.row.run_id}
    roadmap = None
    if rebalance_v2:
        config["rebalance_protocol"] = 2
        try:
            if body.retry_attempt_id:
                if body.rebalance_mode and body.rebalance_mode != (prior_rebalance_policy or {}).get("mode"):
                    raise ValueError("Repair keeps the original Rebalance policy.")
                roadmap = prior_rebalance_policy
            else:
                roadmap = await asyncio.to_thread(
                    rebalance_policy.resolve, rev.manifest["market"], strategy, owner,
                    requested=body.rebalance_mode, profile=current_board.get("investor_profile"),
                )
            if roadmap and roadmap["mode"] == "candidate":
                if rebalance_policy.FLASH not in config["targets"]:
                    if body.rebalance_mode == "candidate":
                        raise ValueError("Select DeepSeek Flash for the validated Rebalance candidate.")
                    roadmap = rebalance_policy.resolve(rev.manifest["market"], strategy, owner, requested="shadow",
                                                       profile=current_board.get("investor_profile"))
                else:
                    config["requested_targets"] = config["targets"]
                    config["targets"] = [dict(rebalance_policy.FLASH)]
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if roadmap:
            config["rebalance_policy"] = roadmap
        if body.rebalance_mode:
            config["requested_rebalance_mode"] = body.rebalance_mode
    if pair_v3 and not managed and not body.evidence_only:
        active = await db.scalar(select(Stage.id).where(storage.of_kind("pair_work",rev.id),
            Stage.workflow_id==w.id,Stage.status.in_(("queued","processing")),
            ((Stage.summary_json["budget"].as_float()>0) | (Stage.summary_json["judge_ready"].as_boolean()==True)),Stage.summary_json["mode"].as_string()==body.pair_mode,
            Stage.summary_json["target"].as_string()==digest(config["targets"])).limit(1))
        if active:
            raise HTTPException(409,"A budgeted Pairwise schedule is already active for this model and revision")
    if body.check_pair_order:
        raise HTTPException(422, "Extra reversed-order jobs are disabled.")
    parent=None
    missing=None
    if body.retry_attempt_id:
        parent=await owned(db,user.id,portfolio,"attempt",body.retry_attempt_id)
        if shared_threats:
            # Compare against sources actually sent, including archived ancestors. A free
            # evidence refresh can make a listing eligible without consuming those sources.
            attempted = {}
            for _, _, keys, _, evidence in await observations(db, parent, owner, portfolio):
                if not isinstance(evidence,dict):
                    continue
                for key in keys:
                    seen = attempted.setdefault(key,set())
                    for cat in evidence.get("targets",{}).get(key,[]):
                        seen.update((cat,sid) for sid in evidence["matrix"][key][cat])
                    seen.update(("issuer",sid) for sid in evidence.get("issuer_sources",{}).get(key,[]))
            ready = threat_coverage.plan(research, parent.result_json["rows"])
            eligible = {key:cats for key,cats in ready.items() if
                        any((cat,sid) not in attempted.get(key,set()) for cat in cats for sid in research["matrix"][key][cat])
                        or any(("issuer",sid) not in attempted.get(key,set()) for sid in research.get("issuer_sources",{}).get(key,[]))}
            if not eligible:
                raise HTTPException(422,"No new evidence can produce or improve a stock score yet. Refresh missing sources. No model job started.")
            research["targets"] = eligible
        elif rebalance_v2:
            from .rebalance_recovery import exclude_exhausted, with_evidence
            repair_fields=with_evidence(repair_fields,research["packets"])
            repair_fields=await exclude_exhausted(db,parent,repair_fields,research["packets"],owner,portfolio)
            if not repair_fields:
                raise HTTPException(422,"No new source evidence for the missing fields. No model jobs were queued.")
            config["repair_fields"]=repair_fields
        else:
            if card!="pairwise" or parent.data["revision_id"]!=rev.id or parent.data["card"]!=card or not parent.result_json:
                raise HTTPException(422,"Select a finished Pairwise attempt with the same inputs and model slots")
            original_targets = parent.data["settings"]["targets"]
            if single_job_card(portfolio, card):
                if config["targets"][0] not in original_targets:
                    raise HTTPException(422, "Retry with a model from the original Pairwise run.")
                config["vote_slot"] = parent.data["settings"].get("vote_slot", original_targets.index(config["targets"][0]))
            elif original_targets != config["targets"]:
                raise HTTPException(422, "Retry with the original Pairwise model slots.")
            if not parent.data["settings"].get("packet_id"):
                # Legacy assignments and sources must keep their original contract across a retry.
                research=parent.data["settings"].get("research",{})
            missing=[(r["listing"],v["opponent"]) for r in parent.result_json["rows"] for v in r["comparisons"]
                     if v["verdict"]=="UNKNOWN" and r["listing"]<v["opponent"]]
            if pair_v3:
                if body.pair_mode != parent.data["settings"].get("pair_mode","full"):
                    raise HTTPException(422,"Resume the original Pairwise schedule")
                research=await pair_evidence.attempt_packet(db,parent)
                if not research.get("packets") or (portfolio != "india" and parent.data["settings"].get("pair_protocol") != 3):
                    raise HTTPException(422,"Repair missing evidence before judging legacy comparisons")
                config["packet_id"]=parent.data["settings"].get("packet_id")
            if not missing and not pair_v3:
                raise HTTPException(422,"All pair assignments have been resolved")
    assignments=list(batches(rev.manifest["stocks"],card,pairs=missing,portfolio=portfolio))
    if shared_threats:
        if body.retry_attempt_id:
            assignments = [(sorted(research["targets"]),[])]
        elif not research["sources"]:
            assignments = []
    if rebalance_v2:
        from .rebalance_readiness import checklist
        readiness=checklist(research)
        eligible={r["listing"] for r in readiness["rows"] if r["state"]=="ready"}
        if body.score_supported_factors:
            from .rebalance_readiness import supported_listings
            eligible.update(supported_listings(research))
        if roadmap and roadmap["mode"] == "candidate":
            eligible = {key for key, packet in research["packets"].items() if packet["allowed"].get("cruxx")}
        if repair_fields:
            repair_fields={k:v for k,v in repair_fields.items() if k in eligible}
            config["repair_fields"]=repair_fields
            if not repair_fields:
                raise HTTPException(422,"No newly ready Rebalance fields. Check source recovery before scoring.")
            eligible=set(repair_fields)
        assignments=[(sorted(eligible),[])] if eligible and not body.evidence_only else []
    if shared_threats and not body.retry_attempt_id:
        packet = await storage.by_key(db,"packet","threats-v3",revision_id=rev.id)
        if not packet:
            packet = await storage.append(db,w.id,"packet","threats-v3",{"research":research},revision_id=rev.id)
        research = packet.data["research"]
        config["packet_id"] = packet.id
        ready = threat_coverage.plan(research)
        config["threat_targets"] = ready
        research = {**research, "targets": ready}
        assignments = [(sorted(ready),[])] if ready and not body.evidence_only else []
    elif shared and research.get("version") in (2,3,4):
        packet = (packet if rebalance_v2 and packet else await owned(db,owner,portfolio,"packet",config["packet_id"]) if config.get("packet_id") else
                  await storage.by_key(db,"packet",packet_key,revision_id=rev.id))
        if not packet:
            packet = await storage.append(db,w.id,"packet",packet_key,{"research":research},revision_id=rev.id)
        research = packet.data["research"]
        config["packet_id"]=packet.id
    else:
        config["research"]=research
    if pair_v3:
        from .pair_policy import freeze_policy

        if history is not None:
            await pair_evidence.save_history(db,rev,w.id,history)
        inherited = parent.data["settings"].get("pair_policy") if parent else None
        pair_policy = freeze_policy(rev.manifest, research, body.pair_mode, inherited=inherited,
                                    historic_parent=parent is not None)
        config["pair_policy"] = pair_policy
        research = {**research, "pair_policy": pair_policy}
        keys=[s["listing"] for s in rev.manifest["stocks"]]
        previous=research["packets"] if parent else None
        selected,_=pair_plan.plan(keys,research,body.pair_mode,parent.result_json if parent else None,previous)
        if blocked_pairs:
            selected = [pair for pair in selected if pair_work.comparison_key(pair) not in blocked_pairs]
        complete_inputs=all(pair_plan.ready(research["packets"].get(k,{})) for k in keys)
        assignments = []
        if not body.evidence_only:
            attempts = retry_counts or {}
            for retry_count in range(pair_work.MAX_MODEL_ATTEMPTS_PER_PAIR):
                cohort = [pair for pair in selected if attempts.get(pair_work.comparison_key(pair), 0) == retry_count]
                assignments.extend(pair_plan.assigned_batches(
                    cohort, keys=keys, mode=body.pair_mode, packets=research["packets"], cutoff=rev.manifest["as_of"],
                    max_pairs=max(1, pair_plan.BATCH_SIZE // (2 ** retry_count)),
                ))
        admission_error = None
        if assignments:
            from app.domains.runs.spend_guard import request_capacity
            target = body.targets[0]
            capacity, admission_error = await request_capacity(db, w, target.provider, target.model)
            if capacity is not None:
                assignments = assignments[:capacity]
            if admission_error and managed:
                raise HTTPException(422, admission_error)
        pair_prompts = ()
        if assignments:
            pair_prompts = tuple(build_prompt(rev, card, keys, pairs, research) for keys, pairs in assignments)
            if body.estimated_budget_inr is not None:
                try:
                    estimate = await pair_evidence.check_budget(
                        pair_prompts, body.targets[0], body.estimated_budget_inr,
                    )
                except HTTPException:
                    try:
                        allowed, estimate = await pair_evidence.fit_budget(
                            pair_prompts, body.targets[0], body.estimated_budget_inr,
                        )
                    except HTTPException as exc:
                        admission_error, allowed = str(exc.detail), 0
                    if not allowed and not admission_error:
                        admission_error = "No remaining Pairwise batch fits the planning budget"
                    assignments, pair_prompts = assignments[:allowed], pair_prompts[:allowed]
                if assignments:
                    config["wave_estimate"] = estimate
                elif managed:
                    raise HTTPException(422, admission_error)
        config.update(pair_protocol=3, pair_batch_identity=1)
        if parent and not selected:
            raise HTTPException(422,"No new eligible pairs. Repair the remaining evidence first.")
    if technical_us:
        assignments = [(ready, []) for keys, _ in assignments
                       if (ready := [key for key in keys if research["listings"].get(key)]) and body.targets and not body.evidence_only and body.technical_mode != "auto"]
    config["assignments"]=assignments
    if shared_threats and body.retry_attempt_id:
        retry_identity = f"threats/retry/{body.retry_attempt_id}/" + digest({"targets":research["targets"],"sources":sorted(research["sources"])})
        previous_retry = await storage.by_key(db,"attempt",retry_identity,workflow_id=w.id,revision_id=rev.id)
        if previous_retry:
            return {"id":previous_retry.id,"run_id":previous_retry.row.run_id}
        identity = retry_identity
    attempt=await storage.append(db,w.id,"attempt",identity,{"card":card,"settings":config},revision_id=rev.id)
    shared_metadata = {"shared_method_version": 1, "as_of": rev.manifest["as_of"]} if config.get("shared_scorecard") else {}
    async def save_rebalance_evidence(message=None):
        from .rebalance_readiness import annotate
        empty=rebalance_progress.project_records(rev.manifest, [], research, roadmap)
        notices = list(research.get("notices", []))
        if message:
            notices.append(message)
            empty["unassessed_trace"] = {row["listing"]: [message] for row in empty["rows"]}
        scored = sum(row.get("score") is not None for row in empty["rows"])
        status = "partial" if scored else "unassessed"
        result=annotate({**empty,**shared_metadata,"id":attempt.id,"card":card,"revision_id":rev.id,"status":status,
            "jobs":0,"completed":0,"scored":scored,"source_hashes":{},"research_notices":notices},research, score_supported_factors=body.score_supported_factors)
        attempt.row.summary_json={**attempt.data,"settings":{**config,"assignments":[]},"result":result,"data_recovery":True}
        attempt.row.status=status
        await db.commit()
        return {"id":attempt.id,"run_id":None}
    if rebalance_v2 and not assignments:
        return await save_rebalance_evidence()
    if pair_v3 and not assignments:
        issues = [{"reason": admission_error, "code": "dispatch_blocked"}] if admission_error else []
        data=pair_plan.project_plan(rev.manifest,research,body.pair_mode,{"errors":issues},
                                    parent.result_json if parent else None,previous)
        pair_evidence.finish(data,attempt,research,rev.id)
        attempt.row.summary_json={**attempt.data,"data_recovery":True}
        if not managed and len(keys)>1 and (not complete_inputs or admission_error or not body.evidence_only):
            await pair_work.register(db,attempt,owner,w.sequence,None if body.evidence_only else body.estimated_budget_inr,
                                     judge_ready=not body.evidence_only, admission_error=admission_error,
                                     **({"portfolio": portfolio} if portfolio != "india" else {}))
        await db.commit()
        return {"id":attempt.id,"run_id":None}
    if shared_threats and not assignments:
        from .threat_output import project as empty_threats
        out = {**threat_coverage.annotate(empty_threats(rev.manifest,[]),research),**shared_metadata,"id":attempt.id,"revision_id":rev.id,"card":card,
               "status":"unassessed","scored":0,"jobs":0,"completed":0,"source_hashes":{},
               "research_notices":[*research["notices"],"Evidence-only request. No model job started." if body.evidence_only else "No unverified category has usable evidence. Collect missing sources before scoring."]}
        attempt.row.summary_json = {**attempt.data,"result":out}
        attempt.row.status = "unassessed"
        await db.commit()
        return {"id":attempt.id,"run_id":None}
    if technical_us and not assignments:
        us_technical.save(attempt, rev.manifest, research)
        await db.commit()
        return {"id": attempt.id, "run_id": None}
    absent = {r["listing"] for r in rev.manifest["stocks"] if r["origin"] == "contender" and r["units"] == 0}
    batch_contexts = tuple({
        "kind": SOURCE_CONTEXT_KIND,
        "market": rev.manifest["market"],
        "scorecard_batch": {
            "kind": "equity_scorecard_batch_v1", "card": card, "listings": keys,
            "absent_contenders": sorted(absent.intersection(keys)),
            **({"rebalance_v2":rev.id,"repair_fields":repair_fields,**rebalance_policy.batch_options(roadmap)} if rebalance_v2 else {}),
            **(pair_batch_context(keys, pairs, research, rev.manifest["as_of"])
               if card=="pairwise" and pairs and research.get("version")==2 else {}),
        },
    } for keys, pairs in assignments)
    prompts=pair_prompts if pair_v3 else tuple(build_prompt(rev,card,keys,pairs,research) for keys,pairs in assignments)
    if pair_v3:
        initial = pair_plan.project_plan(rev.manifest, research, body.pair_mode, {"errors": []},
                                         parent.result_json if parent else None, previous, jobs=len(assignments))
        pair_progress.save_preview(attempt, initial, research, rev.id)
        if not managed:
            await pair_work.register(db,attempt,owner,w.sequence,body.estimated_budget_inr,judge_ready=True,
                                     **({"portfolio": portfolio} if portfolio != "india" else {}))
    redis=_get_redis()
    try:
        result=await CreateRunUseCase(db,RedisLock(redis)).execute(CreateRunCommand(
            prompt=prompts[0],batch_prompts=prompts,scorecard_batches=batch_contexts,scorecard_attempt_id=attempt.id,targets=[RunModelTarget(**t) for t in config["targets"]],
            stagger_gemini=not (portfolio == "india" and card == "rebalance"),
            user_id=UserId(user.id),allow_parallel=True,auto_rebalance_portfolio=portfolio,auto_rebalance_sequence=w.sequence,
            auto_rebalance_label=f"{w.label} ({card.title()} Scan)"))
    except AppException as exc:
        if rebalance_v2 and exc.code == "VALIDATION_ERROR" and exc.message == "A selected scorecard model is temporarily unavailable":
            return await save_rebalance_evidence(exc.message)
        if pair_v3 and exc.code == "VALIDATION_ERROR" and exc.message == "A selected scorecard model is temporarily unavailable":
            if managed:
                raise HTTPException(503, exc.message) from exc
            data = pair_plan.project_plan(rev.manifest, research, body.pair_mode, {
                "errors": [{"reason": exc.message, "code": "provider_unavailable"}],
                "batch_diagnostics": [{"code": "provider_unavailable"}],
            }, parent.result_json if parent else None, previous)
            pair_evidence.finish(data, attempt, research, rev.id)
            detail = {key: value for key, value in attempt.data.items() if key != "preview"}
            attempt.row.summary_json = {**detail, "data_recovery": True}
            await db.commit()
            return {"id": attempt.id, "run_id": None}
        if technical_us and exc.code == "VALIDATION_ERROR" and exc.message == "A selected scorecard model is temporarily unavailable":
            us_technical.save(attempt, rev.manifest, research)
            await db.commit()
            return {"id": attempt.id, "run_id": None}
        raise HTTPException(exc.status_code,exc.message) from exc
    finally:
        await redis.aclose()
    return {"id":attempt.id,"run_id":result.id}


def pair_batch_context(keys, pairs, research, cutoff):
    from .pair_records import compact_enabled, validation_packets
    packets = research["packets"]
    sources = validation_packets(packets, keys, cutoff) if compact_enabled(research) else {
        key: {"sources": {source_id: {"url": ref["url"], "as_of": ref["as_of"]}
                          for source_id, ref in packets[key]["sources"].items()}}
        for key in keys
    }
    return {"pairs_v2": pairs, "pair_batch_id": pair_progress.batch_id(keys, pairs),
            "as_of": cutoff, "packet_sources": sources}


async def paired_attempt_output(db, user, portfolio, attempt):
    revision_id = attempt.data["revision_id"]
    settings = attempt.data["settings"]
    rev = await owned(db, user.id, portfolio, "revision", revision_id, card="pairwise")
    packet = await pair_evidence.attempt_packet(db, attempt)
    parent = await owned(db, user.id, portfolio, "attempt", settings["parent"]) if settings.get("parent") else None
    previous = await pair_evidence.attempt_packet(db, parent) if parent else {}
    jobs = (await db.scalars(select(Job).join(RunJob, RunJob.job_id == Job.id)
                            .where(RunJob.run_id == attempt.row.run_id, RunJob.stage == 1)
                            .order_by(Job.id))).all() if attempt.row.run_id is not None else []
    result, processing = await pair_progress.snapshot(db, attempt, rev, packet, parent, previous, jobs)
    if processing:
        existing = attempt.data.get("preview")
        out = pair_progress.save_preview(attempt, result, packet, revision_id)
        if existing != out:
            await db.commit()
        return out

    out = pair_evidence.finish(result, attempt, packet, revision_id)
    out["completed"] = result["completed"]
    attempt.row.summary_json = {key: value for key, value in attempt.data.items() if key != "preview"}
    await db.commit()
    return out


async def observations(db, attempt, uid, portfolio, *, preloaded_packets=None):
    chain=[]
    while attempt:
        chain.append(attempt)
        settings=attempt.data["settings"]
        parent=None if (settings.get("pair_protocol")==3 or settings.get("repair_fields") or
                        attempt.data.get("technical_evidence_id")) else settings.get("parent")
        attempt=await owned(db,uid,portfolio,"attempt",parent) if parent else None
    evidence=[]
    for a in reversed(chain):
        if a.data.get("data_recovery"):
            continue
        jobs=(await db.execute(select(Job).join(RunJob,RunJob.job_id==Job.id)
                               .where(RunJob.run_id==a.row.run_id,RunJob.stage==1).order_by(Job.id))).scalars().all()
        count=len(a.data["settings"]["targets"])
        assignments=a.data["settings"]["assignments"]
        settings = a.data["settings"]
        if settings.get("pair_protocol")!=3 and len(jobs)!=count*len(assignments):
            raise HTTPException(409,"Scorecard batch coverage is incomplete")
        packet_id = settings.get("packet_id")
        research = settings.get("research")
        if packet_id:
            research = (preloaded_packets or {}).get(packet_id)
            if research is None:
                packet = await owned(db, uid, portfolio, "packet", packet_id)
                research = packet.data["research"]
        if a.data.get("technical_evidence_id"):
            from .technical_output import carry_parent, ensure_ledgers

            revision = await owned(db, uid, portfolio, "revision", a.data["revision_id"], card="technical")
            research = ensure_ledgers(revision.manifest, research)
            if settings.get("parent"):
                previous = await owned(db, uid, portfolio, "attempt", settings["parent"])
                research = carry_parent(research, previous.result_json)
            research = technical_incumbent_cache.apply(research, settings.get("technical_incumbent_reuse"))
        if "threat_targets" in settings:
            research = {**research, "targets": settings["threat_targets"]}
        if settings.get("pair_protocol") == 3:
            matched, _ = pair_progress.observations(jobs, settings)
            evidence.extend((job, settings.get("vote_slot", 0), keys, pairs, research) for job,keys,pairs in matched)
            continue
        evidence.extend((job,settings.get("vote_slot", i%count),*assignments[i//count],
                         {**research,"order_check":True} if research and i//count>=settings.get("primary_batches",len(assignments)) else research) for i,job in enumerate(jobs))
    return evidence


@router.get("/{portfolio}/attempts/{attempt_id}/rebalance-shadow")
async def rebalance_shadow(portfolio: Portfolio, attempt_id: int, db: AsyncSession = Depends(get_async_db),
                           user: User = Depends(get_current_user), view: Literal["full", "compact"] = "full"):
    """Compare a saved Rebalance output with the rule engine using its frozen inputs."""
    from .rebalance_audit import replay

    attempt = await owned(db, user.id, portfolio, "attempt", attempt_id, card="rebalance")
    saved = attempt.result_json or {}
    settings = attempt.data.get("settings", {})
    if saved.get("rebalance_version") != 2 or not saved.get("rows"):
        raise HTTPException(409, "Select a saved shared Rebalance output to preview the rules.")
    if (settings.get("rebalance_policy") or {}).get("mode") == "candidate":
        raise HTTPException(409, "Select the incumbent output to preview a comparison.")
    if settings.get("parent") or attempt.data.get("recovered_from") or saved.get("recovered_from"):
        raise HTTPException(409, "Select the original Rebalance output for a same-evidence review.")
    revision_id = attempt.data["revision_id"]
    revision = await owned(db, user.id, portfolio, "revision", revision_id, card="rebalance")
    packet_id = settings.get("packet_id")
    packet = await storage.lookup(db, user.id, portfolio, "packet", packet_id) if packet_id else None
    research = packet.data.get("research") if packet and packet.data["revision_id"] == revision_id else None
    if not research or research.get("version") != 4:
        raise HTTPException(409, "The saved dated evidence packet is unavailable for this output.")
    jobs = await observations(
        db, attempt, user.id, portfolio, preloaded_packets={packet_id: research},
    ) if attempt.row.run_id else []
    roadmap = {
        **(settings.get("rebalance_policy") or {}),
        "version": rebalance_policy.VERSION,
        "mode": "shadow",
        "market": revision.manifest["market"],
        **({"strategy": revision.manifest["strategy"]} if revision.manifest.get("strategy") else {}),
    }
    computed = rebalance_progress.project_records(revision.manifest, jobs, research, roadmap)
    shadows = {row["listing"]: row["rubric_shadow"] for row in computed["rows"] if "rubric_shadow" in row}
    metadata = {
        "rebalance_policy": roadmap,
        **({name: computed[name] for name in ("rubric_shadow_version", "rubric_version", "rubric_weights", "rubric_summary") if name in computed}),
        "shadow_receipt": {"attempt_id": attempt_id, "revision_id": revision_id,
                           "evidence_hash": digest(research["packets"]), "paid_requests": 0},
    }
    if view == "compact":
        incumbents = {row["listing"]: row for row in saved["rows"]}
        rows = []
        for stock in revision.manifest["stocks"]:
            listing = stock["listing"]
            row = incumbents.get(listing, {})
            rows.append({
                "listing": listing, "score": row.get("score"), "action": row.get("action"),
                "coverage": row.get("coverage", "Unassessed"),
                **({"rubric_shadow": shadows[listing]} if listing in shadows else {}),
            })
        return {
            "id": attempt_id, "revision_id": revision_id, "status": attempt.row.status,
            "rebalance_version": 2, "rows": rows, "jobs": 0, "completed": 0, **metadata,
        }
    rows = [{**row, "rubric_shadow": shadows[row["listing"]]} if row["listing"] in shadows else row
            for row in saved["rows"]]
    return replay({**saved, "rows": rows, **metadata})


def saved_threat_result(attempt, portfolio):
    result = attempt.result_json
    if portfolio != "india" and result.get("assessment_version") != 3:
        return result
    targets = (attempt.data.get("settings") or {}).get("targets") or []
    return {
        **result,
        "threat_target": result.get("threat_target") or (targets[0] if targets else None),
        "threat_diagnostics": result.get("threat_diagnostics") or threat_coverage.diagnostics(result.get("rows", ())),
    }


@router.get("/{portfolio}/attempts/{attempt_id}/csv-calculation")
async def csv_attempt_calculation(portfolio: Portfolio, attempt_id: int, listing: Annotated[str, Query(max_length=100)],
                                  factor: Annotated[str | None, Query(max_length=32)] = None,
                                  db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user)):
    from . import csv_scorecard

    attempt = await owned(db, user.id, portfolio, "attempt", attempt_id)
    result = attempt.result_json
    card = attempt.data.get("card")
    theme = THEMES.get(card)
    if (card != CSV_CARD and not theme) or not result:
        raise HTTPException(404, "CSV scorecard output was not found.")
    row = next((row for row in result["rows"] if row["listing"] == listing and row["score"] is not None), None)
    if not row or factor is not None and factor not in csv_scorecard.DEFAULTS:
        raise HTTPException(404, "The selected CSV score is unavailable.")
    versions = (theme.version,) if theme else ("screener-in-reversal-v1", csv_scorecard.VERSION)
    if card == csv_scorecard.CHANNEL_CARD:
        versions += (csv_scorecard.CHANNEL_SCORE_VERSION,)
    if result.get("method") not in versions:
        raise HTTPException(422, "This saved scoring method does not have a calculation breakdown.")
    revision = await owned(db, user.id, portfolio, "revision", result["revision_id"], card=card)
    try:
        return csv_scorecard.explain(revision.manifest, result, row, factor)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/{portfolio}/attempts/{attempt_id}")
async def attempt_result(portfolio:Portfolio,attempt_id:int,db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user),
                         review_swing: bool = False):
    a=await owned(db,user.id,portfolio,"attempt",attempt_id)
    if a.data.get("card") == "bottom":
        from . import bottom
        return await bottom.read_result(db, user.id, portfolio, a)
    if (a.data.get("card") == CSV_CARD or a.data.get("card") in THEMES) and a.result_json:
        result = csv_scorecard_runs.with_coverage_diagnostic(a.result_json)
        from .protective_recovery import card_result, latest
        research = await latest(db, a.row.workflow_id, a.data["revision_id"])
        if research:
            result = {**result, "protective_history_research": card_result(research, a.data["card"])}
        if review_swing and portfolio == "india" and result["status"] in ("partial", "unassessed"):
            result = {**result, "swing_listing_review": await csv_scorecard_runs.review_swing_listings(db, user.id, a)}
        return result
    if (a.data.get("card") == "threats" and a.result_json
            and a.row.status in {"completed", "partial", "unassessed", "failed", "cancelled"}
            and (not a.data.get("threat_work") or a.data["threat_work"].get("phase") == "done")):
        # Replays create a distinct immutable attempt. A saved read need not lock it.
        return saved_threat_result(a, portfolio)
    db.expire(a.row)
    a=await owned(db,user.id,portfolio,"attempt",attempt_id,lock=True)
    if a.data.get("threat_work"):
        from .threat_workflow import reconcile
        rev = await owned(db, user.id, portfolio, "revision", a.data["revision_id"], card="threats")
        return await reconcile(db, a, rev)
    from .rebalance_audit import replay
    if a.result_json:
        if a.result_json.get("scoring_version")==3:
            work=await technical_queue.work_for(db,a)
            from .technical_history import closing_display
            result = await closing_display(db, user.id, a.result_json, portfolio=portfolio)
            return {**result, "recovery": technical_queue.summary(work)}
        if portfolio=="india" and a.data["card"]=="pairwise" and not a.result_json.get("pair_counts"):
            packet=await pair_evidence.attempt_packet(db,a)
            if packet.get("packets"):
                out=a.result_json
                counts=pair_plan.summarize(out["rows"],packet["packets"],"full",calls=out["jobs"],errors=len(out.get("errors",[])))
                return {**out,"pair_counts":counts,"evidence_readiness":pair_plan.evidence_detail(packet["packets"])}
        if a.data["card"]=="pairwise" and (portfolio=="india" or a.data["settings"].get("pair_protocol")==3):
            progress=await pair_work.progress(db,a.data["revision_id"],a.row.workflow_id)
            if progress and a.id in (progress["root"],progress["output"]):
                return {**a.result_json,"recovery":progress}
        if a.data["card"]=="rebalance" and (portfolio=="india" or a.result_json.get("rebalance_version")==2) and not a.result_json.get("rebalance_readiness"):
            from .rebalance_readiness import annotate
            frozen=await pair_evidence.attempt_packet(db,a) if a.data.get("settings") else {}
            if frozen.get("packets") and frozen.get("version")==4:
                return replay(annotate(dict(a.result_json),frozen, score_supported_factors=a.data["settings"].get("score_supported_factors",False)))
        if a.data["card"]=="threats":
            return saved_threat_result(a, portfolio)
        return replay(a.result_json) if portfolio=="india" or a.result_json.get("rebalance_version")==2 else a.result_json
    if a.data["settings"].get("pair_protocol") == 3:
        return await paired_attempt_output(db, user, portfolio, a)
    evidence_id = a.data.get("technical_evidence_id")
    if evidence_id and not a.row.run_id:
        return await technical_model_preview(db, user.id, portfolio, a, evidence_id, 0, 0)
    try:
        jobs=await observations(db,a,user.id,portfolio)
    except HTTPException as exc:
        if not evidence_id or exc.status_code != 409:
            raise
        log.warning("Incomplete Technical model batch for evidence output %s", evidence_id)
        return await technical_model_preview(db, user.id, portfolio, a, evidence_id, 0, 0, unavailable=True)
    done=sum(j.status in ("partial","completed","failed","cancelled") for j,*_ in jobs)
    base={"id":a.id,"revision_id":a.data["revision_id"],"card":a.data["card"],"jobs":len(jobs),"completed":done}
    if a.data["card"] == "rebalance" and (
        a.data["settings"].get("rebalance_protocol") == 2 or
        (jobs and (jobs[-1][-1] or {}).get("version") == 4)
    ):
        rev = await owned(db, user.id, portfolio, "revision", a.data["revision_id"], card="rebalance")
        out = await rebalance_progress.project(db, a, rev, jobs, base, owner=user.id, portfolio=portfolio)
        if out["status"] != "processing":
            a.row.summary_json = {**a.data, "result": out}
            a.row.status = out["status"]
            await db.commit()
        return replay(out)
    if done!=len(jobs):
        if evidence_id:
            return await technical_model_preview(db, user.id, portfolio, a, evidence_id, len(jobs), done)
        if a.data["card"] == "technical" and (jobs[-1][-1] or {}).get("technical"):
            from .technical_output import saved_rows
            from .technical_history import closing_display
            rev = await owned(db,user.id,portfolio,"revision",a.data["revision_id"],card=a.data["card"])
            packet = jobs[-1][-1]
            preview = saved_rows(rev.manifest,packet,packet.get("carried_comments",{}),[],[j.id for j,*_ in jobs])
            out = {**base,**preview,"status":"processing","scored":sum(r["score"] is not None for r in preview["rows"])}
            return await closing_display(db,user.id,out,portfolio=portfolio)
        return {**base,"status":"processing","rows":[]}
    rev=await owned(db,user.id,portfolio,"revision",a.data["revision_id"],card=a.data["card"])
    definition = a.data["settings"].get("definition")
    result = custom.project(definition, rev.manifest, jobs) if definition else project(a.data["card"],rev.manifest,jobs)
    if a.data["settings"].get("shared_scorecard"):
        base.update(shared_method_version=1, as_of=rev.manifest["as_of"])
    if a.data["settings"].get("repair_fields"):
        from .rebalance_recovery import combine
        parent=await owned(db,user.id,portfolio,"attempt",a.data["settings"]["parent"])
        result=combine(parent.result_json,result,a.data["settings"]["repair_fields"], market=rev.manifest["market"])
    research = jobs[-1][-1] if jobs else None
    if a.data["card"] == "technical" and portfolio == "indmoney_us" and (research or {}).get("us_technical_version"):
        result = us_technical.output(rev.manifest, research, result)
    scored=sum(r["score"] is not None for r in result["rows"])
    status = result.get("status") if result.get("us_technical_version") else (
        "completed" if all(r["coverage"]=="Complete" for r in result["rows"]) and not result["errors"] else "partial" if scored else "unassessed"
    )
    out={**base,**result,"status":status,
                   "research_notices":(research or {}).get("notices",[]),"scored":scored,"source_hashes":{str(j.id):digest(j.response or "") for j,*_ in jobs}}
    if a.data["card"]=="rebalance" and research and research.get("readiness_version"):
        from .rebalance_readiness import annotate
        annotate(out,research, score_supported_factors=a.data["settings"].get("score_supported_factors",False))
    archived_grades = None
    if result.get("scoring_version")==3:
        settings = a.data["settings"]
        out["stage4_method"] = settings.get("stage4_method", "v3" if settings.get("technical_validated") else "legacy")
        from .final import annotate_technical_result

        annotate_technical_result(out)
        if evidence_id:
            kind = settings.get("technical_model_mode") or "incumbent"
            out.update(evidence_id=evidence_id, model_work=kind,
                       commentary_status="partial" if out["errors"] else "completed")
            costs = [job.estimated_cost for job, *_ in jobs if job.estimated_cost is not None]
            out["technical_model_cost"] = {"work": kind, "estimated_usd": sum(costs) if costs else None,
                                           "jobs_without_estimate": len(jobs) - len(costs)}
            technical_incumbent_cache.audit(out, settings.get("technical_incumbent_reuse"))
            archived_grades = await technical_incumbent_cache.archive_grades(db, user.id, out, settings)
        counts=out["technical_counts"]
        counts.setdefault("timing", {})["commentary_observed_complete"] = datetime.now(timezone.utc).isoformat()
        if counts["complete"]==counts["expected"]:
            out["status"]="completed"
        work=await technical_queue.enqueue(db,a,out,**({"portfolio": portfolio} if portfolio != "india" else {}))
        if work:
            out["recovery"]=technical_queue.summary(work)
    a.row.summary_json={**a.data,"result":out,
                        **({technical_incumbent_cache.ARCHIVE_KEY: archived_grades} if archived_grades else {})}
    a.row.status=out["status"]
    await db.commit()
    if result.get("scoring_version")==3:
        from .technical_history import closing_display
        return await closing_display(db, user.id, out, portfolio=portfolio)
    return replay(out) if portfolio=="india" or out.get("rebalance_version")==2 else out


async def technical_model_preview(db, owner, portfolio, attempt, evidence_id, jobs, completed, *, unavailable=False):
    evidence = await owned(db, owner, portfolio, "attempt", evidence_id)
    if unavailable or attempt.data.get("technical_dispatch_failed"):
        status = evidence.result_json["status"]
        commentary = "unavailable"
    else:
        status, commentary = "processing", "pending"
    work = await technical_queue.work_for(db, evidence)
    result = dict(evidence.result_json)
    result.pop("attempt_cost_inr", None)
    kind = attempt.data["settings"].get("technical_model_mode") or "incumbent"
    return {**result, "id": attempt.id, "evidence_id": evidence_id, "status": status, "model_work": kind,
            "commentary_status": commentary, "jobs": jobs, "completed": completed, "recovery": technical_queue.summary(work)}


@router.post("/{portfolio}/attempts/{attempt_id}/repair-pair-evidence")
async def repair_pair_evidence(attempt_id:int, db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user),portfolio:Portfolio="india"):
    original=await owned(db,user.id,portfolio,"attempt",attempt_id)
    if original.data["card"]!="pairwise" or not original.result_json:
        raise HTTPException(409,"Select a saved Pairwise output")
    if portfolio != "india" and original.data["settings"].get("pair_protocol") != 3:
        raise HTTPException(422,"Use a new Pairwise run for this historical scorecard version")
    out = await pair_evidence.repair(db,original,user.id,user.username,**({"portfolio": portfolio} if portfolio != "india" else {}))
    if out["pair_counts"]["ready"] < out["pair_counts"]["listings"]:
        revision = await owned(db,user.id,portfolio,"revision",original.data["revision_id"],lock=True)
        latest = await owned(db,user.id,portfolio,"attempt",out["id"])
        await pair_work.register(db,latest,user.id,revision.manifest["sequence"],**({"portfolio": portfolio} if portfolio != "india" else {}))
        await db.commit()
    return out


@router.post("/{portfolio}/attempts/{attempt_id}/repair-threat-evidence")
async def repair_threat_evidence(attempt_id:int, db:AsyncSession=Depends(get_async_db), user:User=Depends(get_current_user), portfolio:Portfolio="india"):
    from copy import deepcopy
    from .threat_output import target_gaps
    original = await owned(db,user.id,portfolio,"attempt",attempt_id)
    if original.data["card"]!="threats" or not original.result_json or original.row.status == "processing":
        raise HTTPException(409,"Select a saved Threats scorecard")
    result = deepcopy(original.result_json)
    if result.get("assessment_version") != 3:
        if portfolio != "india":
            raise HTTPException(422,"Use a new Threats run for this historical scorecard version")
        result = await recover_pairs(portfolio,attempt_id,db,user)
        original = await owned(db,user.id,portfolio,"attempt",result["id"])
        result = deepcopy(result)
    wanted = target_gaps(result["rows"])
    if not wanted:
        return result
    revision_id = original.data["revision_id"]
    revision = await owned(db,user.id,portfolio,"revision",revision_id,card="threats")
    prior = await pair_evidence.attempt_packet(db,original)
    wf, parent, settings, manifest = original.row.workflow_id, original.id, dict(original.data["settings"]), revision.manifest
    owner, username = user.id,user.username
    history = await threat_recovery.saved_inputs(db,revision_id)
    await db.commit()
    if portfolio == "india":
        from .threat_sources import collect
        packet = await collect(manifest,username,wanted,previous=prior,venue_history=history)
    else:
        from .threat_us import collect
        packet = await collect(manifest,wanted,previous=prior,venue_history=history)
    identity = f"threats/evidence/{parent}/"+digest([packet["matrix"],packet.get("issuer_sources"),packet["history_gaps"],packet.get("issuer_trace")])
    if all(packet.get(k)==prior.get(k) for k in ("matrix","issuer_sources","history_gaps","targets","exposure_required","issuer_trace")):
        return result
    await owned(db,owner,portfolio,"revision",revision_id,lock=True)
    found = await storage.by_key(db,"attempt",identity,revision_id=revision_id)
    if found:
        return found.result_json
    stored = await storage.append(db,wf,"packet",identity,{"research":packet},revision_id=revision_id)
    settings.update(packet_id=stored.id,parent=parent,assignments=[])
    settings.pop("research",None)
    record = await storage.append(db,wf,"attempt",identity,{"card":"threats","settings":settings,
                                  "data_recovery":True,"recovered_from":parent},revision_id=revision_id)
    threat_coverage.annotate(result,packet)
    result.update(id=record.id,recovered_from=parent,research_notices=packet["notices"],jobs=0,completed=0,
                  attempt_cost_inr=0,attempt_elapsed_seconds=None)
    record.row.status = result["status"]
    record.row.summary_json = {**record.data,"result":result}
    await db.commit()
    return result


@router.post("/{portfolio}/attempts/{attempt_id}/recover")
async def recover_pairs(portfolio:Portfolio,attempt_id:int,db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    original=await owned(db,user.id,portfolio,"attempt",attempt_id,lock=True)
    if portfolio == "indmoney_us" and original.data["card"] == "technical" and original.result_json and original.result_json.get("scoring_version") != 3:
        revision = await owned(db, user.id, portfolio, "revision", original.data["revision_id"], card="technical")
        return await us_technical.recover(db, original, revision, user.id)
    if original.data["card"]=="rebalance" and original.result_json and (portfolio=="india" or original.result_json.get("rebalance_version")==2):
        from .rebalance_readiness import recover
        return await recover(db,original,user.id,user.username,**({"portfolio": portfolio} if portfolio != "india" else {}))
    if original.data["card"]=="threats" and original.result_json and (portfolio=="india" or original.result_json.get("assessment_version")==3):
        from .threat_replay import replay
        return await replay(db, original, user.id, portfolio)
    if original.data["card"]=="technical" and original.result_json and (portfolio=="india" or original.result_json.get("scoring_version")==3):
        from .technical_recovery import recover
        from .technical_history import closing_display
        if original.result_json.get("scoring_version")==3:
            work=await technical_queue.enqueue(db,original,original.result_json,immediate=True,**({"portfolio": portfolio} if portfolio != "india" else {}))
            if work:
                await db.commit()
                result = await technical_queue.process(db,work.id,user.id,user.username,manual=True)
                return await closing_display(db, user.id, result) if portfolio == "india" else result
        result=await recover(db, original, user.id, user.username,**({"portfolio": portfolio} if portfolio != "india" else {}))
        if result.get("scoring_version")==3 and result["id"]!=original.id:
            new=await owned(db,user.id,portfolio,"attempt",result["id"])
            work=await technical_queue.enqueue(db,new,result,**({"portfolio": portfolio} if portfolio != "india" else {}))
            if work:
                result={**result,"recovery":technical_queue.summary(work)}
            await db.commit()
        return await closing_display(db, user.id, result) if portfolio == "india" else result
    if original.data["card"]!="pairwise" or not original.result_json:
        raise HTTPException(409,"A terminal Pairwise output is required")
    rev_id=original.data["revision_id"]
    identity=f"pairwise/recover-v3/{attempt_id}"
    existing=await storage.by_key(db,"attempt",identity,workflow_id=original.row.workflow_id,revision_id=rev_id)
    if existing:
        return existing.result_json
    rev=await owned(db,user.id,portfolio,"revision",rev_id,card="pairwise")
    jobs=await observations(db,original,user.id,portfolio)
    result=project("pairwise",rev.manifest,jobs)
    packet = await pair_evidence.attempt_packet(db, original) if original.data["settings"].get("pair_protocol")==3 else None
    if packet:
        result = pair_plan.project_plan(rev.manifest, packet, original.data["settings"]["pair_mode"],
                                        result, original.result_json, packet["packets"], jobs=len(jobs))
    if not result["recovered_pairs"] or sum(r["valid"] for r in result["rows"])<=sum(r["valid"] for r in original.result_json["rows"]):
        return original.result_json
    record=await storage.append(db,original.row.workflow_id,"attempt",identity,
        {"card":"pairwise","settings":original.data["settings"],"recovered_from":attempt_id},revision_id=rev_id)
    record.row.run_id=original.row.run_id
    scored=sum(r["score"] is not None for r in result["rows"])
    status="completed" if all(r["coverage"]=="Complete" for r in result["rows"]) and not result["errors"] else "partial"
    out={**original.result_json,**result,"id":record.id,"scored":scored,"status":status,"recovered_from":attempt_id}
    record.row.status=status
    record.row.summary_json={**record.data,"result":out}
    await db.commit()
    return out


@router.get("/{portfolio}/finals/{final_id}")
async def saved_final(portfolio:Portfolio,final_id:int,db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    item=await owned(db,user.id,portfolio,"final",final_id)
    return await final_response(db, item, user.id, portfolio)


@router.get("/{portfolio}/finals/{final_id}/tight-base-chart")
async def saved_final_tight_base_chart(
    portfolio: Portfolio, final_id: int,
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .coverage import tight_base_chart_counts
    from .csv_scorecard_themes import CHANNEL_CARD

    item = await owned(db, user.id, portfolio, "final", final_id)
    revision = item.data.get("revision_id")
    attempts = (item.result_json or {}).get("attempts") or {}
    attempt_id = attempts.get(CHANNEL_CARD)
    if not revision or not attempt_id:
        return None
    counts = await tight_base_chart_counts(db, user.id, portfolio, revision, attempt_id)
    return {"output_id": attempt_id, "counts": counts}


class ProfilePreview(Request):
    investor_profile: str


@router.post("/{portfolio}/finals/{final_id}/profile-preview")
async def profile_preview(final_id: int, body: ProfilePreview, db: AsyncSession = Depends(get_async_db),
                          user: User = Depends(get_current_user), portfolio:Portfolio="india"):
    from .investor_profiles import profile_weights
    current = await board.read_board(db, user.id, portfolio)
    weights = profile_weights(body.investor_profile, current["enabled"], current.get("saved_profiles"), current.get("removed", ()))
    if weights is None:
        raise HTTPException(422, "Choose a listed investor profile")
    item = await owned(db, user.id, portfolio, "final", final_id)
    saved = item.result_json
    rev = await owned(db, user.id, portfolio, "revision", saved["revision_id"])
    outputs = {}
    for card, attempt_id in saved["attempts"].items():
        if card in weights or saved["policy"].get("aggregation") == SCORECARD_MEAN:
            attempt = await owned(db, user.id, portfolio, "attempt", attempt_id)
            outputs[card] = attempt.result_json
    config = {**saved["policy"], "weights": weights, "formula_version": VERSION,
              "investor_profile": body.investor_profile}
    return {"rows": calculate_final(rev.manifest, outputs, config)}


@router.post("/{portfolio}/revisions/{revision_id}/final")
async def finalize(portfolio:Portfolio,revision_id:int,body:Finalize,db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    out = await build_final(portfolio, revision_id, body, db, user)
    await db.commit()
    return out


@router.post("/india/finals/{final_id}/refresh-technical")
async def refresh_technical_final(final_id: int, db: AsyncSession = Depends(get_async_db),
                                  user: User = Depends(get_current_user)):
    from .coverage import available

    previous = await owned(db, user.id, "india", "final", final_id)
    saved = previous.result_json
    sequence, revision_id = saved["sequence"], saved["revision_id"]
    parent = await workflow(db, user.id, "india", sequence)
    latest = await storage.latest_final(db, user.id, "india", sequence)
    if not latest or latest.id != final_id:
        raise HTTPException(409, "A newer final is available. Reopen Final Actionables before refreshing.")
    if parent.status not in {"completed", "partial", "failed", "interrupted"}:
        raise HTTPException(409, "Wait for the workflow to finish before refreshing its Technical scores.")
    config = saved["policy"]
    if not india_technical_for_final() or not config["weights"].get("technical"):
        raise HTTPException(422, "This final does not have an active 20-session Technical weight.")

    published = await available(db, user.id, "india", sequence, technical_only=True)
    if published["revision_id"] != revision_id:
        raise HTTPException(409, "The Technical output and final must use the same Stage 2 revision.")
    technical = published["cards"].get("technical")
    if not technical or technical.get("preview"):
        raise HTTPException(422, "A finished 20-session Technical output is required.")
    source = await owned(db, user.id, "india", "attempt", technical["output_id"])
    result = source.result_json
    if (source.row.status not in {"completed", "partial"} or not result or result.get("scoring_version") != 3
            or not any(row.get("score") is not None for row in result["rows"])):
        raise HTTPException(422, "This workflow has no usable saved 20-session Technical scores.")

    if saved["attempts"].get("technical") == source.id and result.get("stage4_method") == "v3":
        return await final_response(db, previous, user.id, "india")
    request = Finalize(
        sequence=sequence, attempts={**saved["attempts"], "technical": source.id},
        weights=config["weights"], factors=config.get("factors", {}), actions=config.get("actions"),
        formula_version=config.get("formula_version"), investor_profile=config.get("investor_profile"),
        redistribute_unavailable=config.get("redistribute_unavailable", False),
        pending_cards=[card for card in saved.get("pending_cards", []) if card != "technical"],
        selected_cards=saved.get("selected_cards"),
    )
    final = await build_final("india", revision_id, request, db, user)
    stage = await db.scalar(select(Stage).where(Stage.workflow_id == parent.id, Stage.stage == "actionables"))
    if stage and (summary := stage.summary_json or {}).get("frozen_final", {}).get("schema") == final["schema"]:
        stage.summary_json = {**summary, "frozen_final": {**summary["frozen_final"], "final_id": final["id"]}}
    await db.commit()
    return final


@router.post("/{portfolio}/workflows/{sequence}/publish-saved-actionables")
async def publish_saved_actionables(portfolio: Portfolio, sequence: int,
                                    db: AsyncSession = Depends(get_async_db),
                                    user: User = Depends(get_current_user)):
    from app.domains.runs.router import _build_auto_rebalance_history
    from .screener_parameters_routes import find_request

    parent = await workflow(db, user.id, portfolio, sequence)
    if parent.status not in {"queued", "pending", "running", "processing"}:
        raise HTTPException(409, "This workflow is no longer awaiting Stage 4")
    history = (await _build_auto_rebalance_history(db, user_id=user.id, portfolio=portfolio, sequences={sequence}))[0][0]
    stages = {row.stage: row for row in history.stages}
    active = {"queued", "pending", "scheduled", "running", "processing"}
    actionables = stages.get("actionables")
    if actionables and actionables.status not in active:
        raise HTTPException(409, "Stage 4 already has a terminal receipt")
    stage = storage.Stage
    data = stage.summary_json
    own_source = await db.scalar(select(stage.id).where(
        stage.workflow_id == parent.id, storage.of_kind("revision")
    ).order_by(stage.id.desc()).limit(1))
    used_source = await db.scalar(select(data["revision_id"].as_integer()).where(
        stage.workflow_id == parent.id, storage.of_kind("attempt"),
    ).order_by(stage.id.desc()).limit(1))
    source_id = max(own_source or 0, used_source or 0)
    if not source_id:
        raise HTTPException(409, "This run has no saved Stage 2 revision")
    source = await owned(db, user.id, portfolio, "revision", source_id)
    settings = await board.read_board(db, user.id, portfolio)
    request = await find_request(db, source)
    upstream = ("sync", "swing", *CARDS)
    if request and request.data.get("resume_saved"):
        planned = set(request.data["rule_plan"]["cards"])
        if not planned or not planned <= set(request.data.get("rule_receipts", {})):
            raise HTTPException(409, "The resumed rule scorecards are still awaiting completion")
        upstream = ("sync", "swing", *(card for card in CARDS if card in settings["enabled"]))
    if any(stage not in stages or stages[stage].status in active for stage in upstream):
        raise HTTPException(409, "Upstream stages are still awaiting completion")
    rows = await db.scalars(select(stage).where(
        stage.workflow_id == parent.id, storage.of_kind("attempt", source.id),
        data["card"].as_string().in_(settings["enabled"]),
        data["settings"]["risk_only"].as_boolean().is_not(True),
    ).order_by(stage.id.desc()))
    outputs = {}
    for row in rows:
        card = row.summary_json["card"]
        if card in outputs:
            continue
        if row.status in active and not row.summary_json.get("settings", {}).get("parent"):
            raise HTTPException(409, "A scorecard is still processing")
        if row.status in {"completed", "partial", "unassessed"} and row.summary_json.get("result"):
            outputs[card] = storage.Document(row)
    previous = await storage.latest_final(db, user.id, portfolio, sequence)
    prior = previous.result_json["policy"] if previous else await saved_policy(portfolio, db, user) or {}
    request = Finalize(sequence=sequence, attempts={card: output.id for card, output in outputs.items()},
                       weights={**dict.fromkeys(CARDS, 0), **settings["weights"]},
                       factors=prior.get("factors", {}), actions=prior.get("actions"), investor_profile=settings.get("investor_profile"),
                       formula_version=VERSION if portfolio == "indmoney_us" else None,
                       redistribute_unavailable=True)
    result = await build_final(portfolio, source.id, request, db, user)
    if not any(row["final"] is not None for row in result["rows"]):
        raise HTTPException(422, "The saved scorecards have no usable listing scores")
    receipt = await db.scalar(select(stage).where(stage.workflow_id == parent.id, stage.stage == "actionables"))
    if receipt is None:
        receipt = stage(workflow_id=parent.id, stage="actionables")
        db.add(receipt)
    now = datetime.now(timezone.utc)
    from .us_merge_identity import holding_blocked

    blocked = holding_blocked(source.manifest)
    partial = blocked or any(row["status"] != "Complete" for row in result["rows"])
    receipt.status = "partial" if partial else "completed"
    receipt.started_at = receipt.started_at or now
    receipt.completed_at = now
    receipt.summary_json = {
        "run_status": "partial" if partial else "saved calculation",
        **({"identity_coverage": source.manifest.get("identity_coverage"),
            "blocker": "Existing US holding identities are not fully reconciled"} if blocked else {}),
        "frozen_final": {"schema": result["schema"], "final_id": result["id"], "workflow_sequence": sequence},
    }
    parent.status = "partial" if partial or any(row.status in {"partial", "failed"} for row in stages.values()) else "completed"
    parent.current_stage, parent.completed_at, parent.error_message = "actionables", now, None
    await db.commit()
    return result


async def build_final(portfolio, revision_id, body, db, user, *, board_version=None):
    from .market_policy import threat_stage4
    from .threat_lineage import final_source, final_threats

    w=await workflow(db,user.id,portfolio,body.sequence)
    rev=await owned(db,user.id,portfolio,"revision",revision_id)
    if rev.manifest.get("analysis_only"):
        raise HTTPException(409, "Use the immutable saved partial-analysis final; full finalization is blocked.")
    if body.pending_cards and not body.redistribute_unavailable:
        raise HTTPException(422, "Pending scorecards require progressive calculation")
    if body.redistribute_unavailable and w.status == "cancelled":
        raise HTTPException(409, "This workflow was cancelled")
    try:
        extra = set(body.weights) - set(CARDS)
        if extra:
            installed = await board.read_board(db, user.id, portfolio,
                legacy_us=portfolio == "indmoney_us" and not rev.manifest.get("us_og_rule_capture"))
            if not extra.issubset(installed["enabled"]):
                raise ValueError("Unknown custom scorecard in final weights")
        cfg=policy(body.weights,body.factors,body.actions,custom_cards=extra)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc
    if "bottom" in body.weights or body.investor_profile or body.formula_version:
        from .investor_profiles import VERSION, check_profile
        if body.investor_profile:
            try:
                current = await board.read_board(db, user.id, portfolio,
                    legacy_us=portfolio == "indmoney_us" and not rev.manifest.get("us_og_rule_capture"))
                excluded = current.get("removed", [])
                check_profile(body.investor_profile, body.weights, current.get("saved_profiles"), excluded,
                              enabled=current["enabled"], allow_legacy=not body.weights.get(CSV_CARD))
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        cfg.update(formula_version=VERSION, investor_profile=body.investor_profile)
    if uses_scorecard_mean(portfolio, rev.manifest):
        cfg["aggregation"] = SCORECARD_MEAN
    if body.redistribute_unavailable:
        if set(body.pending_cards).intersection(body.attempts):
            raise HTTPException(409, "Saved and pending scorecards must be disjoint")
        cfg["redistribute_unavailable"] = True
    selected={}
    for card,i in body.attempts.items():
        a=await owned(db,user.id,portfolio,"attempt",i)
        if a.data.get("settings", {}).get("risk_only") or a.data["card"]!=card or a.data["revision_id"]!=rev.id or not a.result_json or (
                body.redistribute_unavailable and (a.row.workflow_id != w.id or a.row.status not in {"completed", "partial", "unassessed"})):
            raise HTTPException(409,"All selected scorecard outputs must be terminal and use this Stage 2 revision")
        selected[card]=a
    if body.include_recoveries:
        from .final_recovery import recovered_outputs
        selected=await recovered_outputs(db,w.id,rev.id,selected)
    technical = selected.get("technical")
    if (portfolio == "india" and india_technical_for_final() and body.compare_with is None
            and (cfg.get("aggregation") == SCORECARD_MEAN or cfg["weights"]["technical"] > 0)
            and technical and technical.row.workflow_id == w.id
            and technical.result_json.get("scoring_version") == 3):
        selected["technical"] = await technical_attempt.use_twenty_session_scores(db, technical)
    rollout = threat_stage4(portfolio, user.id)
    threat_exclusion = None
    if threat := selected.get("threats"):
        if not final_source(threat, rev, w.id if body.redistribute_unavailable else None):
            raise HTTPException(409, "Threats score requires a terminal result with this revision's frozen cutoff")
        if not rollout.consume:
            selected.pop("threats")
            threat_exclusion = "stage4_consumption_disabled"
    pending = set(body.pending_cards)
    waiting_pairwise = None
    if cfg.get("redistribute_unavailable"):
        if "rebalance" in pending and (cfg.get("aggregation") == SCORECARD_MEAN or cfg["weights"].get("rebalance", 0) > 0):
            ready = await rebalance_progress.terminal_output(db, w.id, rev.id)
            if ready:
                selected["rebalance"] = ready
                pending.remove("rebalance")
        available = available_card_weights(cfg, {card: doc.result_json for card, doc in selected.items()})
        if ("pairwise" in pending or "pairwise" in selected) and (
                cfg.get("aggregation") == SCORECARD_MEAN or cfg["weights"].get("pairwise")) and not available.get("pairwise"):
            waiting_pairwise = selected.get("pairwise")
            if waiting_pairwise is None and "pairwise" in body.pending_cards:
                from .final_recovery import automatic_pair_root
                waiting_pairwise = await automatic_pair_root(db, w, rev.id)
        selected = {card: doc for card, doc in selected.items() if available.get(card, 0) > 0}
    attempts={card:doc.id for card,doc in selected.items()}
    outputs={card:doc.result_json for card,doc in selected.items()}
    run_ids={card:doc.row.run_id for card,doc in selected.items()}
    if not outputs:
        raise HTTPException(422,"Select at least one saved output")
    visible_cards = set(attempts).union(pending)
    selected_cards = sorted(visible_cards.union(body.selected_cards or (), body.attempts, body.pending_cards))
    cfg = pin_rebalance_policy(cfg, outputs)
    pending = sorted(pending)
    if cfg.get("aggregation") == SCORECARD_MEAN and pending:
        # Keep progressive numeric rankings visible but never make provisional
        # sizing order-eligible while selected scorecards are still pending.
        cfg["sizing_pending_cards"] = pending
    rows=calculate_final(rev.manifest,outputs,cfg)
    if body.compare_with is not None:
        return {"comparison":compare_formula(rows,outputs,body.compare_with)}
    sizing_shadow = compare_rebalance_sizing(rev.manifest, outputs, cfg)
    threats = await final_threats(
        db, w.id, rev, rows, cfg, selected.get("threats"),
        available_weight=(available_card_weights(cfg, outputs) if cfg.get("redistribute_unavailable") or cfg.get("aggregation") == SCORECARD_MEAN
                          else cfg["weights"]).get("threats", 0),
        rollout=rollout, exclusion_reason=threat_exclusion,
    )
    key=digest([rev.digest,attempts,cfg])
    if set(selected_cards) != visible_cards:
        key = digest([key, "selected_cards", selected_cards])
    if sizing_shadow:
        key = digest([key, "rebalance_sizing_shadow", sizing_shadow])
    if threats:
        key = digest([key, threats])
    if pending:
        key = digest([key, pending])
    if waiting_pairwise:
        key = digest([key, waiting_pairwise.id])
    if board_version is not None:
        key = digest([key, "board", board_version])
    item=await storage.by_key(db,"final",key,workflow_id=w.id,revision_id=rev.id)
    if item and body.include_recoveries and item.result_json["rows"] != rows:
        # A corrected calculation is a separate immutable final even when source IDs match.
        key=digest([key,rows])
        item=await storage.by_key(db,"final",key,workflow_id=w.id,revision_id=rev.id)
    if not item:
        result={"schema":"independent-scorecards-v1","portfolio":portfolio,"sequence":w.sequence,"revision_id":rev.id,
                "manifest_hash":rev.digest,"attempts":attempts,"source_runs":run_ids,"policy":cfg,
                "selected_cards":selected_cards,
                **({"identity_coverage": rev.manifest["identity_coverage"]} if "identity_coverage" in rev.manifest else {}),
                "rows":rows, **({"threats":threats} if threats else {}),
                **({"rebalance_sizing_shadow": sizing_shadow} if sizing_shadow else {})}
        if cfg.get("redistribute_unavailable"):
            result.update(pending_cards=pending, available_weights=available_card_weights(cfg, outputs))
            if waiting_pairwise:
                result["pending_pairwise_id"] = waiting_pairwise.id
        item=await storage.append(db,w.id,"final",key,{"digest":key,"result":result},revision_id=rev.id)
    return await final_response(db, item, user.id, portfolio)


@router.get("/{portfolio}/revisions/{revision_id}/{card}/prompt")
async def prompt_preview(portfolio:Portfolio,revision_id:int,card:Card,db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    rev=await owned(db,user.id,portfolio,"revision",revision_id,card=card)
    first=next(batches(rev.manifest["stocks"],card,portfolio=portfolio),([],[]))
    packet_key = {"technical":"technical-v3","pairwise":"pairwise-v3","threats":"threats-v3","rebalance":"rebalance-v2"}.get(card,"market-v2") if portfolio=="india" else {"technical":"technical-v3","pairwise":"pairwise-v3","threats":"threats-v3","rebalance":"rebalance-preflight-v1"}.get(card,"market-v2")
    packet = await storage.by_key(db,"packet",packet_key,revision_id=rev.id)
    if card == "threats":
        from .threat_workflow import enabled, _batches
        updated = await storage.by_key(db,"packet","threats-v4",revision_id=rev.id)
        if updated and enabled(portfolio):
            research = {**updated.data["research"], "threat_protocol": 1}
            previews = _batches(rev, research, threat_coverage.plan(research))
            return {"prompt": previews[0][1] if previews else "Awaiting usable sources for a risk category."}
    if packet is None and portfolio=="india" and card=="threats":
        packet = await storage.by_key(db,"packet","threats-v2",revision_id=rev.id)
    research = packet.data["research"] if packet else None
    if card=="threats" and research and research.get("exposure_required"):
        ready = threat_coverage.plan(research)
        if not ready:
            return {"prompt":"Awaiting usable sources for at least one risk category."}
        research = {**research, "targets": ready}
        first = (sorted(ready), [])
    if research is None and card == "technical" and (portfolio == "india" or shared_us(card)):
        from .technical_v3 import BENCHMARK as INDIA_BENCHMARK
        from .us_market import BENCHMARK as US_BENCHMARK

        research = {"version": 3, "technical": {}, "listings": {},
                    "benchmark_listing": INDIA_BENCHMARK if portfolio == "india" else US_BENCHMARK}
    if card == "pairwise" and (portfolio == "india" or shared_us(card)):
        keys = [stock["listing"] for stock in rev.manifest["stocks"]]
        if research and research.get("pair_protocol") == 3:
            selected, _ = pair_plan.plan(keys, research, "balanced")
        else:
            selected = pair_plan.pair_schedule(keys, "balanced")
            research = {"version": 2, "packets": {key: {"sources": {}, "features": {}} for key in keys}}
        first = next(pair_plan.assigned_batches(selected, keys=keys, mode="balanced"), ([], []))
        if not first[1]:
            return {"prompt": "Awaiting evidence for both sides of an assigned pair."}
    return {"prompt":build_prompt(rev,card,*first,research)}


@router.get("/{portfolio}/saved-policy")
async def saved_policy(portfolio:Portfolio,db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    item=await storage.latest_final(db,user.id,portfolio)
    saved = item.result_json["policy"] if item else None
    if portfolio == "india":
        current = await board.read_board(db, user.id)
        if current["version"]:
            return {**(saved or {"factors": {}}), "weights": {**dict.fromkeys(CARDS, 0), **current["weights"]}}
    else:
        from .investor_profiles import VERSION
        current = await board.read_board(db, user.id, portfolio)
        return {**(saved or {"factors": {}}), "weights": {**dict.fromkeys(CARDS, 0), **current["weights"]},
                "investor_profile": current.get("investor_profile"), "formula_version": VERSION}
    return saved


@router.get("/{portfolio}/latest-final")
async def latest_final(portfolio:Portfolio,sequence:int|None=None,db:AsyncSession=Depends(get_async_db),user:User=Depends(get_current_user)):
    item=await storage.latest_final(db,user.id,portfolio,sequence)
    return await final_response(db, item, user.id, portfolio) if item else None
