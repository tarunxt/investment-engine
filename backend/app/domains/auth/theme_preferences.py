"""Owner-only appearance preference. No profile, broker or workflow mutations."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import User, UserProfile
from app.infrastructure.database.session import get_async_db

router = APIRouter(tags=["auth"])
ThemePreference = Literal["light", "dark", "system"]


class ThemePreferenceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    theme_preference: ThemePreference


@router.put("/profile/theme", response_model=ThemePreferenceUpdate)
async def save_theme(
    request: ThemePreferenceUpdate,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Serialize changes to the caller's existing profile; no target ID accepted."""
    result = await db.execute(
        select(UserProfile).where(UserProfile.user_id == current_user.id).with_for_update()
        .execution_options(populate_existing=True)
    )
    profile = result.scalar_one_or_none()
    if profile is None:
        raise HTTPException(404, "User profile not found")
    if profile.theme_preference != request.theme_preference:
        profile.theme_preference = request.theme_preference
        await db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return request
