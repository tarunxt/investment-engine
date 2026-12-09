from __future__ import annotations

from hashlib import sha256
import json

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.responses import Response as FastAPIResponse
from sqlalchemy import select

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import User
from app.domains.auth.sidebar_visibility import editor_settings, effective_ids
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.polymarket.access import user_can_access_singleton_bullpen_runtime
from app.domains.dashboard.schemas import (
    DashboardFxRate,
    DashboardPerformanceResponse,
    DashboardPortfolioRevisions,
    DashboardSummaryResponse,
    Market,
)
from app.domains.dashboard.service import build_dashboard_summary, load_dashboard_fx
from app.domains.dashboard.market_reviews import router as market_review_router
from app.domains.dashboard.distributions import load_distribution
from app.domains.dashboard.portfolio_performance import load_performance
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
async def portfolio_distributions(market: Market, response: Response, db=Depends(get_async_db),
                                  current_user: User = Depends(get_current_user), saved_only: bool = False):
    response.headers["Cache-Control"] = "private, no-store"
    await require_market_enabled(db, current_user.id, market)
    return await load_distribution(db, current_user.id, market, saved_only=saved_only)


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
