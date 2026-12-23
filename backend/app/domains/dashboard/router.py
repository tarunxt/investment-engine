from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from hashlib import sha256
import json

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Response
from fastapi.responses import Response as FastAPIResponse
from redis.exceptions import RedisError
from sqlalchemy import select

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import User
from app.domains.auth.sidebar_visibility import editor_settings, effective_ids
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.indmoney_us.repository import IndMoneyUsPortfolioSnapshotRepository
from app.domains.polymarket.access import user_can_access_singleton_bullpen_runtime
from app.domains.dashboard.schemas import (
    DashboardFxRate,
    DashboardLivePerformance,
    DashboardPerformanceResponse,
    DashboardPortfolioRevisions,
    DashboardSummaryResponse,
    DashboardUsPriceBatch,
    Market,
)
from app.domains.dashboard.service import build_dashboard_summary, load_dashboard_fx
from app.domains.dashboard.live_performance import read_live_performance
from app.domains.dashboard.market_reviews import router as market_review_router
from app.domains.dashboard.distributions import load_distribution
from app.domains.dashboard.pnl_benchmarks import CATALOG
from app.domains.dashboard.pnl_history import load_history
from app.domains.dashboard.pnl_schemas import PnlBackfillRequest, PnlHistory, Range
from app.domains.dashboard.portfolio_performance import load_performance
from app.domains.dashboard.us_portfolio_estimate import import_us_prices
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from app.infrastructure.database.session import get_async_db

router = APIRouter(prefix="/dashboard", tags=["dashboard"])
router.include_router(market_review_router)


@router.get("/fx", response_model=DashboardFxRate)
async def dashboard_fx(response: Response, current_user: User = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return await load_dashboard_fx()


@router.get("/summary", response_model=DashboardSummaryResponse)
async def get_dashboard_summary(
    response: Response,
    current_user: User = Depends(get_current_user),
    if_none_match: str | None = Header(default=None),
):
    summary = await build_dashboard_summary(
        current_user.id,
        include_singleton_bullpen=user_can_access_singleton_bullpen_runtime(
            current_user
        ),
    )
    etag_payload = summary.model_dump(mode="json")
    etag_payload.pop("generated_at", None)
    for section_meta in etag_payload.get("sections", {}).values():
        section_meta.pop("duration_ms", None)
    canonical_payload = json.dumps(
        etag_payload,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    etag = f'"{sha256(canonical_payload).hexdigest()}"'
    private_headers = {
        "Cache-Control": "private, no-cache, max-age=0, must-revalidate",
        "ETag": etag,
        "Vary": "Authorization, Cookie",
    }
    if if_none_match == etag:
        return FastAPIResponse(status_code=304, headers=private_headers)
    response.headers.update(private_headers)
    return summary


@router.get("/portfolio-revisions", response_model=DashboardPortfolioRevisions)
async def portfolio_revisions(response: Response, db=Depends(get_async_db),
                              current_user: User = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    allowed = effective_ids(await editor_settings(db, current_user.id))
    revisions = DashboardPortfolioRevisions()
    if allowed is None or "india-portfolio" in allowed:
        kite = ZerodhaPortfolioSnapshot
        revisions.kite_captured_at = await db.scalar(
            select(kite.captured_at).where(kite.user_id == current_user.id)
            .order_by(kite.captured_at.desc()).limit(1)
        )
    if allowed is None or "us-portfolio" in allowed:
        indmoney = IndMoneyUsPortfolioSnapshot
        # Imports can be backdated or correct a snapshot with the same capture time.
        revisions.indmoney_snapshot_id = await db.scalar(
            select(indmoney.id).where(indmoney.user_id == current_user.id)
            .order_by(indmoney.id.desc()).limit(1)
        )
    return revisions


@router.get("/distributions/{market}")
async def portfolio_distributions(market: Market, response: Response, background: BackgroundTasks, db=Depends(get_async_db),
                                  current_user: User = Depends(get_current_user), saved_only: bool = False):
    response.headers["Cache-Control"] = "private, no-store"
    await require_market_enabled(db, current_user.id, market)
    return await load_distribution(db, current_user.id, market, saved_only=saved_only, background=background)


async def require_market_enabled(db, user_id: int, market: Market):
    allowed = effective_ids(await editor_settings(db, user_id))
    if allowed is not None and ("india-portfolio" if market == "india" else "us-portfolio") not in allowed:
        raise HTTPException(403, "Portfolio is not enabled")


@router.get("/performance/{market}", response_model=DashboardPerformanceResponse)
async def portfolio_performance(market: Market, response: Response, db=Depends(get_async_db),
                                current_user: User = Depends(get_current_user), saved_only: bool = False):
    response.headers["Cache-Control"] = "private, no-store"
    await require_market_enabled(db, current_user.id, market)
    return await load_performance(db, current_user.id, market, saved_only=saved_only)


@router.get("/performance/{market}/live", response_model=DashboardLivePerformance)
async def portfolio_live_performance(market: Market, response: Response, db=Depends(get_async_db),
                                     current_user: User = Depends(get_current_user),
                                     indices: str | None = Query(default=None, max_length=180)):
    response.headers["Cache-Control"] = "private, no-store"
    await require_market_enabled(db, current_user.id, market)
    keys = None if indices is None else list(dict.fromkeys(indices.split(","))) if indices else []
    if keys is not None and not set(keys) <= CATALOG[market].keys():
        raise HTTPException(422, "Unknown benchmark for this market")
    return await read_live_performance(current_user.id, getattr(current_user, "username", None), market, keys)


@router.get("/pnl-history/{market}", response_model=PnlHistory)
async def portfolio_pnl_history(
    market: Market, response: Response, db=Depends(get_async_db), current_user: User = Depends(get_current_user),
    period: Range = "3mo", indices: str | None = Query(default=None, max_length=180),
):
    response.headers["Cache-Control"] = "private, no-store"
    await require_market_enabled(db, current_user.id, market)
    keys = None if indices is None else list(dict.fromkeys(indices.split(","))) if indices else []
    if keys is not None and not set(keys) <= CATALOG[market].keys():
        raise HTTPException(422, "Unknown benchmark for this market")
    return await load_history(db, current_user.id, market, period, keys)


@router.post("/pnl-history/{market}/backfill", status_code=202)
async def backfill_history(
    market: Market, body: PnlBackfillRequest, db=Depends(get_async_db), current_user: User = Depends(get_current_user),
):
    from .models import DashboardPnlBackfill
    from .pnl_backfill import request_backfill
    from .tasks import backfill_portfolio_pnl

    await require_market_enabled(db, current_user.id, market)
    now = datetime.now(UTC)
    try:
        queued, status = await request_backfill(db, current_user.id, market, body.start, body.end, now, automatic=body.automatic)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await db.commit()
    if queued:
        try:
            await asyncio.to_thread(backfill_portfolio_pnl.apply_async,
                                    args=(current_user.id, market, now.isoformat()), expires=480, retry=False)
        except Exception as exc:
            from sqlalchemy import update
            model = DashboardPnlBackfill
            await db.execute(update(model).where(model.user_id == current_user.id, model.market == market,
                model.requested_at == now, model.status == "queued").values(status="failed"))
            await db.commit()
            raise HTTPException(503, "Could not queue the historical portfolio calculation") from exc
    return {"status": status}


@router.post("/performance/us/prices")
async def save_portfolio_prices(
    request: DashboardUsPriceBatch, response: Response, db=Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "private, no-store"
    await require_market_enabled(db, current_user.id, "us")
    snapshot = await IndMoneyUsPortfolioSnapshotRepository(db).get_latest_by_user(current_user.id)
    if snapshot is None or snapshot.id != request.snapshot_id:
        raise HTTPException(409, "Reload the dashboard to use your latest INDmoney snapshot.")
    try:
        saved = await import_us_prices(current_user.id, snapshot, request.prices, datetime.now(UTC))
    except (RedisError, OSError, RuntimeError) as exc:
        raise HTTPException(503, "Saved US prices are temporarily unavailable.") from exc
    return {"saved": saved}
