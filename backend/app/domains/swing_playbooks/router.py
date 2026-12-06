from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import User, UserRole
from app.infrastructure.database.session import get_async_db

from .models import SwingPlaybooksRun
from .schemas import Bootstrap, Capabilities, RunDetail, RunHistory, Settings, Start
from .service import (
    create_run, dispatch_analysis, project, read_settings, recent_runs, run_fields, save_settings,
)

def private_response(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(
    prefix="/swing-playbooks", tags=["swing-playbooks"], dependencies=[Depends(private_response)],
)


@router.get("", response_model=Bootstrap)
async def bootstrap(
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    settings = await read_settings(db, user.id)
    rows = await recent_runs(db, user.id, 1, detail=True)
    latest = project(rows[0], detail=True) if rows else None
    return {"settings": settings, "latestRun": latest, "capabilities": Capabilities()}


@router.put("/settings", response_model=Settings)
async def update_settings(
    settings: Settings, db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    if user.role == UserRole.VIEWER:
        raise HTTPException(403, "This account has read-only access.")
    return await save_settings(db, user.id, settings)


@router.post("/runs", response_model=RunDetail, status_code=status.HTTP_202_ACCEPTED)
async def start_run(
    request: Start,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    if user.role == UserRole.VIEWER:
        raise HTTPException(403, "This account has read-only access.")
    row, created = await create_run(db, user.id, request.settingsRevision, datetime.now(UTC))
    if created:
        background.add_task(dispatch_analysis, row.id)
    return project(row, detail=True)


@router.get("/runs", response_model=RunHistory)
async def run_history(
    limit: int = Query(20, ge=1, le=50),
    db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    rows = await recent_runs(db, user.id, limit)
    return {"runs": [project(row, detail=False) for row in rows]}


@router.get("/runs/{run_id}", response_model=RunDetail)
async def run_detail(
    run_id: str = Path(pattern=r"^[a-f0-9]{32}$"),
    db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    row = await db.scalar(select(SwingPlaybooksRun).where(
        SwingPlaybooksRun.id == run_id, SwingPlaybooksRun.owner_id == user.id,
    ).options(run_fields(True)))
    if row is None:
        raise HTTPException(404, "Swing Playbooks run not found.")
    return project(row, detail=True)
