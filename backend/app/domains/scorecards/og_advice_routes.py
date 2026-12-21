"""Owner-scoped access to OG basket and screener advisories."""

import asyncio
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog
from app.domains.runs.final_us_positions import resolve_listing
from app.infrastructure.database.session import get_async_db
from . import storage
from .csv_imports import records
from .market_archive import timestamp
from .og_advice_sources import basket_chart_reviews, captured_setup_fit
from .universe import utc

router = APIRouter(tags=["og-chart-advice"])
Listing = Annotated[str, Query(min_length=3, max_length=80, pattern=r"^[A-Z]+:[A-Z0-9&_.-]+$")]
Setup = Literal["trend-pullback", "tight-base", "base-reclaim"]
Portfolio = Literal["india", "indmoney_us"]


@router.get("/{portfolio}/basket-chart-review")
async def basket_chart_review(
    portfolio: Portfolio, sequence: Annotated[int, Query(gt=0)],
    revision_id: Annotated[int, Query(gt=0)], response: Response,
    final_id: Annotated[int | None, Query(gt=0)] = None,
    db=Depends(get_async_db), user=Depends(get_current_user),
):
    response.headers["Cache-Control"] = "private, no-store"
    revision = await storage.lookup(db, user.id, portfolio, "revision", revision_id, sequence=sequence)
    if revision is None or revision.manifest.get("strategy") != "og":
        raise HTTPException(404, "The saved basket revision is unavailable.")
    final_at = None
    if final_id is not None:
        final = await storage.lookup(db, user.id, portfolio, "final", final_id, sequence=sequence)
        if final is None or final.data.get("revision_id") != revision.id:
            raise HTTPException(404, "The saved final is unavailable for this revision.")
        final_at = utc(final.row.created_at)
    events = None
    if portfolio == "india" and (cutoff := final_at or timestamp(revision.manifest.get("as_of"))):
        stage = storage.Stage
        events = await db.scalar(select(stage.summary_json["research"]["calendar_events"]).where(
            stage.workflow_id == revision.row.workflow_id,
            stage.stage == storage.stage_key("packet", "technical-v3", revision.id),
            # TimestampMixin stores naive UTC; asyncpg cannot bind aware
            # datetime values to a timestamp without time zone. Preserve the
            # aware cutoff for market/calendar logic, normalize only this bind.
            stage.created_at <= utc(cutoff).replace(tzinfo=None),
        ))
    return await basket_chart_reviews(db, portfolio, revision.manifest, final_at, calendar_events=events)


@router.get("/indmoney_us/screeners/capture/{scan}/chart-fit")
async def us_setup_fit(
    scan: Setup, listing: Listing, record: Annotated[int, Query(gt=0)], response: Response,
    db=Depends(get_async_db), user=Depends(get_current_user),
):
    from .screener_runs import FINISHED
    from .us_rule_screeners import RESOURCE

    response.headers["Cache-Control"] = "private, no-store"
    saved = await db.scalar(select(ActivityLog).where(ActivityLog.id == record,
        ActivityLog.user_id == user.id, ActivityLog.resource_type == RESOURCE, ActivityLog.action == FINISHED))
    data = json.loads(saved.details) if saved else {}
    captured = (data.get("report") or {}).get("scans", {}).get(scan) or {}
    candidate = next((row for row in captured.get("rows", ())
                      if (row.get("identity") or {}).get("instrument") == listing), None)
    if candidate is None:
        raise HTTPException(404, "This listing was not found in the saved scan.")
    if chart := candidate.get("setup_chart") or candidate.get("tight_base_chart"):
        return {**chart, "listing": listing, "capture": record, "match_tier": candidate.get("match_tier"),
                "known_at": data.get("finished_at")}
    if scan == "trend-pullback":
        return {"capture": record, "status": "Unverified", "reasons": ["This capture predates the verified trend-pullback gate."], "metrics": {}}
    identity = resolve_listing(tuple(listing.split(":", 1)), [candidate["identity"]])[1]
    return await captured_setup_fit(db, "us", scan, listing, identity, captured.get("market_as_of"),
                                   data.get("finished_at"), capture=record, tier=candidate.get("match_tier"))


@router.get("/india/gpt-output-2/{record}/chart-fit")
async def india_setup_fit(
    scan: Setup, listing: Listing, record: int, response: Response,
    db=Depends(get_async_db), user=Depends(get_current_user), chart_revision: int | None = None,
):
    from .gpt_csv_output import archived_file, scan_scope
    from .tight_base_refresh import selected_revision

    response.headers["Cache-Control"] = "private, no-store"
    scope = scan_scope(scan)
    saved = await db.scalar(records(user.id, "india", scope, "upload").where(ActivityLog.id == record))
    if saved is None:
        raise HTTPException(404, "The saved Screener.in capture is unavailable.")
    metadata = json.loads(saved.details)
    contents = await archived_file(db, user.id, "india", record, scope=scope)
    charts = contents.get("tight_base_charts", contents.get("setup_charts"))
    if charts is not None:
        revised = await selected_revision(db, user.id, record, chart_revision, scan=scan)
        chart = (revised["charts"] if revised else charts).get(listing)
        if not chart:
            raise HTTPException(404, "This listing did not qualify for the saved chart filter.")
        return {**chart, **chart.get("setup_chart", {}), "capture": record}
    if scan == "trend-pullback":
        if listing not in contents.get("charts", ()):
            raise HTTPException(404, "This listing was not found in the saved scan.")
        return {"capture": record, "status": "Unverified", "reasons": ["This capture predates the verified trend-pullback gate."], "metrics": {}}
    identity = None
    for chart, (verified, reported, _) in zip(contents.get("charts", ()), contents.get("resolutions", ())):
        if chart == listing and verified:
            exact = reported or verified
            if f"{exact.get('exchange')}:{exact.get('symbol')}" == listing:
                identity = exact.get("isin")
                break
    if listing not in contents.get("charts", ()):
        raise HTTPException(404, "This listing was not found in the saved scan.")
    return await captured_setup_fit(db, "india", scan, listing, identity, metadata.get("data_as_of"),
                                   metadata.get("uploaded_at"), capture=record)


async def saved_chart_replay(db, market, scan, identities, cutoff, known_at):
    """Only the existing archive; no provider requests, broker actions or model jobs."""
    from .og_advice_sources import archived_windows
    from .og_setup_replay import replay

    cutoff, known_at = timestamp(cutoff), timestamp(known_at)
    if not cutoff or not known_at:
        raise HTTPException(409, "The capture does not contain verified decision timestamps.")
    total = len(identities)
    # Bound the query and response even for an unusually large custom scan.
    identities = {key: identities[key] for key in sorted(identities)[:100]}
    if market == "india":
        from app.domains.bottom_fishing.archive_readiness import archive_scope
        from .research import INDIA

        schedules, _, _, _ = await archive_scope(db, cutoff.astimezone(INDIA).date(), cutoff, None, None, 252)
        windows = await archived_windows(db, market, identities, cutoff, known_at, schedules=schedules, gaps={})
    else:
        from .us_market import sessions

        windows = await archived_windows(db, market, identities, cutoff, known_at,
                                         schedules={"us": sessions(cutoff, 252)},
                                         allowed_feeds={"yahoo-venue-chart", "nasdaq-history", "alpaca-sip"})
    result = await asyncio.to_thread(replay, {key: item["bars"] for key, item in windows.items()}, (scan,))
    return {**result, "source_listings": total, "sampled_listings": len(identities),
            "archive_listings": len(windows), "capture_as_of": cutoff.isoformat()}


@router.get("/indmoney_us/screeners/capture/{scan}/chart-replay")
async def us_chart_replay(scan: Setup, record: Annotated[int, Query(gt=0)], response: Response,
                          db=Depends(get_async_db), user=Depends(get_current_user)):
    from .screener_runs import FINISHED
    from .us_rule_screeners import RESOURCE

    response.headers["Cache-Control"] = "private, no-store"
    saved = await db.scalar(select(ActivityLog).where(ActivityLog.id == record,
        ActivityLog.user_id == user.id, ActivityLog.resource_type == RESOURCE, ActivityLog.action == FINISHED))
    data = json.loads(saved.details) if saved else {}
    captured = (data.get("report") or {}).get("scans", {}).get(scan)
    if captured is None:
        raise HTTPException(404, "The saved scan is unavailable.")
    identities = {}
    for row in captured["rows"]:
        identity = row.get("identity") or {}
        if listing := identity.get("instrument"):
            resolved = resolve_listing(tuple(listing.split(":", 1)), [identity])[1]
            if resolved:
                identities[listing] = resolved
    return await saved_chart_replay(db, "us", scan, identities, captured.get("market_as_of"), data.get("finished_at"))


@router.get("/india/gpt-output-2/{record}/chart-replay")
async def india_chart_replay(scan: Setup, record: int, response: Response,
                             db=Depends(get_async_db), user=Depends(get_current_user)):
    from .gpt_csv_output import archived_file, scan_scope
    from .og_advice_sources import india_listing

    response.headers["Cache-Control"] = "private, no-store"
    scope = scan_scope(scan)
    saved = await db.scalar(records(user.id, "india", scope, "upload").where(ActivityLog.id == record))
    if saved is None:
        raise HTTPException(404, "The saved scan is unavailable.")
    metadata = json.loads(saved.details)
    contents = await archived_file(db, user.id, "india", record, scope=scope)
    identities = {india_listing(security): security["isin"] for security, _, _ in contents.get("resolutions", ())
                  if security and security.get("isin")}
    return await saved_chart_replay(db, "india", scan, identities, metadata.get("data_as_of"),
                                    metadata.get("chart_checked_at") or metadata.get("uploaded_at"))
