"""Read-only US Screener 1 archive backed by the existing closing editions."""

from datetime import date, datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select

from app.domains.auth.dependencies import get_current_user
from app.domains.scorecards.us_bottom_edition import EDITION_KIND, ready
from app.domains.scorecards.us_bottom_screener import VENUE_SET
from app.domains.scorecards.us_market_sessions import completed_sessions, session_schedule
from app.infrastructure.database.session import get_async_db

from .closing_inputs import get_session
from .evidence_models import BottomFishingSessionInput
from .gpt_output import private_response

router = APIRouter(prefix="/runs/scorecards/indmoney_us/bottom-fishing/gpt-output", tags=["scorecards"])
HISTORY_LIMIT = 35


def matched_rows(report):
    return [row for row in report.get("rows", []) if row.get("exchange") in VENUE_SET]


def header(record, close):
    data = record.payload if record else {}
    report = data.get("report", {})
    coverage = report.get("query_coverage", {})
    market_as_of = data.get("market_as_of")
    matches = matched_rows(report)
    current = market_as_of and datetime.fromisoformat(market_as_of) == close and not report.get("stale")
    has_evidence = bool(matches) or coverage.get("rejected", 0) > 0
    status = "unavailable"
    if current and ready(data):
        status = "complete"
    elif current and has_evidence:
        status = "partial"
    return dict(
        id=close.date().isoformat(), revision=record.revision if record else None, mode="close",
        requested_at=close.isoformat(), market_as_of=close.isoformat(), published_at=data.get("finished_at"),
        status=status, matches=len(matches) if current else 0, listings=coverage.get("universe"),
        awaiting_evidence=coverage.get("unresolved"), source_note=data.get("error"),
    )


@router.get("")
async def list_runs(response: Response, db=Depends(get_async_db), user=Depends(get_current_user)):
    private_response(response, user)
    _, close = completed_sessions(datetime.now(timezone.utc), 1)
    closes = dict(session_schedule(close.date(), lookback_days=75))
    model = BottomFishingSessionInput
    latest = select(
        model.session, model.revision,
        func.row_number().over(
            partition_by=model.session, order_by=(model.observed_at.desc(), model.revision.desc()),
        ).label("position"),
    ).where(model.kind == EDITION_KIND, model.session.in_(closes)).subquery()
    query = select(model).join(latest, (model.session == latest.c.session) & (model.revision == latest.c.revision)).where(
        model.kind == EDITION_KIND, latest.c.position == 1,
    ).order_by(model.session.desc()).limit(HISTORY_LIMIT)
    runs = [header(record, closes[record.session]) for record in await db.scalars(query)]
    if not runs or runs[0]["id"] != close.date().isoformat():
        runs.insert(0, header(None, close))
    return runs[:HISTORY_LIMIT]


@router.get("/{session}")
async def get_run(
    session: date, response: Response, revision: Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")],
    db=Depends(get_async_db), user=Depends(get_current_user),
):
    private_response(response, user)
    close = dict(session_schedule(session)).get(session)
    if not close or close > datetime.now(timezone.utc):
        raise HTTPException(404, "US screener run unavailable")
    record = await get_session(db, session, EDITION_KIND, revision=revision)
    if record is None:
        raise HTTPException(404, "US screener run unavailable")
    summary = header(record, close)
    rows = [
        dict(company=row["name"], exchange=row["exchange"], symbol=row["symbol"], price=row["close"],
             drawdown=row.get("drawdown_percent"), day_change=row.get("day_change_percent"),
             prior_average=row.get("prior_average"))
        for row in matched_rows(record.payload["report"])
    ] if summary["status"] != "unavailable" else []
    return {"market": "us", "header": summary, "rows": rows}
