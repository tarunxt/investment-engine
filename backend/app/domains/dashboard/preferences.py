"""Per-user dashboard presentation choices, stored independently in the existing settings ledger."""
import json
from datetime import date
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, StrictStr
from sqlalchemy import select

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog, User
from app.infrastructure.database.session import get_async_db

router = APIRouter(prefix="/dashboard/preferences", tags=["dashboard"])
ACTION = "dashboard.presentation.preference"
OPTIONS = {
    "tab": {"overview", "market-review", "notifications"}, "basis": {"cost", "value"},
    "chartStyle": {"Doughnuts", "100% bars", "Tables"}, "marketScope": {"combined", "india", "us"},
    "sourceSort": {"", "0-asc", "0-desc", "1-asc", "1-desc", "2-asc", "2-desc"},
    "positions": {5, 10, 20}, "reviewView": {"Charts", "Tables", "Events"},
    "sectorRating": {"", "Strong Positive", "Positive", "Neutral", "Cautious", "Negative"},
}
FLAGS = {"cash", "numbers", "sourcesOpen", "mathOpen", "allocationHistory", "reviewHistory"}
BASKET_MAXIMUM_STOCKS = {"indiaMaximumStocks", "usMaximumStocks"}

class Preference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str
    value: StrictBool | StrictInt | StrictStr


def valid(field, value):
    if field in FLAGS:
        return type(value) is bool
    if field in BASKET_MAXIMUM_STOCKS:
        return type(value) is int and 1 <= value <= 2**53 - 1
    if field in OPTIONS:
        return value in OPTIONS[field] and type(value) is (int if field == "positions" else str)
    if field == "archiveSearch":
        return isinstance(value, str) and len(value) <= 100
    if field == "edition" and isinstance(value, str):
        try:
            return value == "" or date.fromisoformat(value).isoformat() == value
        except ValueError:
            return False
    return False


@router.get("")
async def read_preferences(response: Response, user: User = Depends(get_current_user), db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "private, no-store"
    log = ActivityLog
    query = (select(log.resource_type, log.details)
             .where(log.user_id == user.id, log.action == ACTION)
             .distinct(log.resource_type).order_by(log.resource_type, log.id.desc()))
    return {key: json.loads(raw) for key, raw in (await db.execute(query)).all()}


@router.put("")
async def save_preference(body: Preference, user: User = Depends(get_current_user), db=Depends(get_async_db)):
    if not valid(body.field, body.value):
        raise HTTPException(422, "Unsupported dashboard preference")
    db.add(ActivityLog(user_id=user.id, action=ACTION, resource_type=body.field, details=json.dumps(body.value)))
    await db.commit()
    return {"saved": True}
