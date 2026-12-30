"""Private CSV snapshots for the portfolio's second GPT screener output."""

import asyncio
import base64
import json
from datetime import datetime, timezone
from hashlib import sha256
from time import perf_counter
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing import store
from app.domains.scorecards import csv_scorecard_schema
from app.domains.scorecards.csv_import_format import columns_for, infer_source, read_csv, timestamp
from app.domains.scorecards.csv_import_identity import ListingIndex, directory_for, official_nse_recovery
from app.domains.scorecards.csv_imports import CsvFile, Portfolio, add, decode_upload, kind, market_for, records
from app.infrastructure.database.session import get_async_db
from . import portfolio_csv_holdings as holdings
from . import tight_base_refresh
from .universe import utc
from .screener_queries import ScanId
from .csv_import_format import CSV_SCREENER
from .og_chart_advice import TIGHT_BASE, TIGHT_BASE_CHANNEL_POLICY
from .og_setup_gate import POLICY as SETUP_POLICY, REQUIREMENTS

router = APIRouter(prefix="/runs/scorecards/{portfolio}/gpt-output-2", tags=["portfolio-screener-output"])
SCOPE = "gpt-output-2"
HOLDINGS_SCOPE = "gpt-output-2-holdings"
HISTORY_LIMIT = 35


class PublishedCsv(CsvFile):
    duration_seconds: int | None = Field(default=None, ge=0)
    request_id: int | None = Field(default=None, gt=0)
    empty_as_of: str | None = Field(default=None, max_length=40)


def scan_scope(scan):
    if scan == TIGHT_BASE:
        return tight_base_refresh.SCOPE
    return SCOPE if scan == CSV_SCREENER else f"{SCOPE}-{scan}"


def feed_scope(market, feed, scan):
    if scan != CSV_SCREENER and (market != "india" or feed != "fresh"):
        raise HTTPException(404, "This Screener.in scan is available for India only.")
    return HOLDINGS_SCOPE if feed == "holdings" else scan_scope(scan)


def resolve_rows(columns, body, listings, market):
    directory = ListingIndex(listings, market)
    identifiers = {column["field"]: column["index"] for column in columns if column["kind"] == "identity"}
    return [directory.resolve({field: cells[index] for field, index in identifiers.items() if index < len(cells)})
            for _, cells in body]


async def latest_upload(db, owner, market, *, scope=SCOPE, request_id=None):
    if request_id is not None:
        query = records(owner, market, scope, "upload").where(ActivityLog.resource_id == request_id)
        entry = await db.scalar(query.order_by(ActivityLog.id.desc()).limit(1))
        return {**json.loads(entry.details), "id": entry.id} if entry else None
    upload_id, summary = await store.latest(db, owner, kind(market, scope, "upload"), {})
    return {**summary, "id": upload_id} if upload_id else None


async def archived_file(db, owner, market, upload_id, *, scope=SCOPE):
    query = records(owner, market, scope, "raw").where(ActivityLog.resource_id == upload_id)
    record = await db.scalar(query)
    if record is None:
        raise HTTPException(404, "This CSV upload is unavailable in this portfolio.")
    return json.loads(record.details)


@router.get("")
async def history(portfolio: Portfolio, response: Response, db=Depends(get_async_db), user=Depends(get_current_user),
                  scan: ScanId = CSV_SCREENER):
    response.headers["Cache-Control"] = "private, no-store"
    market = market_for(portfolio)
    query = records(user.id, market, feed_scope(market, "fresh", scan), "upload")
    entries = await db.scalars(query.order_by(ActivityLog.id.desc()).limit(HISTORY_LIMIT))
    uploads = [{**json.loads(entry.details), "id": entry.id} for entry in entries]
    if uploads and scan != CSV_SCREENER:
        uploads[0] = await tight_base_refresh.with_latest_evidence(db, user.id, uploads[0])
    return uploads


async def load_upload(db, owner, market, upload_id, *, scope=SCOPE):
    data = await archived_file(db, owner, market, upload_id, scope=scope)
    headers, rows, warnings = await asyncio.to_thread(read_csv, base64.b64decode(data["content"]),
                                                        allow_empty=data.get("verified_empty", False))
    return data, headers, rows, warnings


def same_upload(latest, digest, request_id, as_of):
    return (latest and latest.get("content_sha256") == digest and latest.get("request_id") == request_id
            and latest.get("data_as_of") == as_of.isoformat())


@router.get("/holdings")
async def current_portfolio(portfolio: Portfolio, response: Response,
                            db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    market, owner = market_for(portfolio), user.id
    snapshot = await holdings.latest_snapshot(db, owner, market)
    active = holdings.broker_holdings(snapshot, market)
    latest = await latest_upload(db, owner, market, scope=HOLDINGS_SCOPE)
    headers = csv_scorecard_schema.headers_for(market)
    matched = {}
    fresh = await latest_upload(db, owner, market) if active else None
    for upload, scope in ((fresh, SCOPE), (latest, HOLDINGS_SCOPE)):
        if not upload or not active:
            continue
        file, recorded_headers, rows, _ = await load_upload(db, owner, market, upload["id"], scope=scope)
        if tuple(recorded_headers) != headers:
            continue
        for (_, cells), (security, reported, _) in zip(rows, file["resolutions"], strict=True):
            key = holdings.matched_key(security, active, market, reported)
            if key is not None and any(cell.strip() for cell in cells[4:]):
                matched[key] = (cells, holdings.source_key(reported or security, "us"))
    rows = []
    for line, (key, item) in enumerate(active.items(), 2):
        cells, listing = matched.get(key, (item["cells"] + [""] * (len(headers) - 4), item["listing"]))
        rows.append({"line": line, "listing": listing, "identity": key, "cells": cells, "holding": True})
    warnings = [] if snapshot else ["No complete broker holdings snapshot is available."]
    if active and len(matched) < len(active):
        warnings.append(f"33-input data is pending for {len(active)-len(matched)} of {len(active)} holdings.")
    return {"columns": list(headers), "name_column": 0, "rows": rows, "warnings": warnings, "upload": latest,
            "holdings_as_of": utc(snapshot.captured_at).isoformat() if snapshot else None}


@router.get("/fresh-scan-requests")
async def fresh_scan_requests(portfolio: Portfolio, response: Response, db=Depends(get_async_db),
                              user=Depends(get_current_user)):
    from .fresh_scan import pending

    response.headers["Cache-Control"] = "private, no-store"
    return await pending(db, user.id) if market_for(portfolio) == "india" else []


@router.get("/{upload_id}")
async def dataset(upload_id: int, portfolio: Portfolio, response: Response,
                  db=Depends(get_async_db), user=Depends(get_current_user), feed: Literal["fresh", "holdings"] = "fresh",
                  scan: ScanId = CSV_SCREENER, view: Literal["qualified", "source"] = "qualified",
                  chart_revision: int | None = None):
    response.headers["Cache-Control"] = "private, no-store"
    market = market_for(portfolio)
    scope = feed_scope(market, feed, scan)
    data, headers, body, warnings = await load_upload(db, user.id, market, upload_id, scope=scope)
    resolutions = data.get("resolutions", ())
    capture = {}
    qualified = data.get("tight_base_charts", data.get("setup_charts"))
    if market == "india" and scan != CSV_SCREENER:
        summary = await db.scalar(records(user.id, market, scope, "upload").where(ActivityLog.id == upload_id)
                                  .with_only_columns(ActivityLog.details))
        if summary:
            values = {**json.loads(summary), "scan": scan}
            if qualified is not None:
                revised = await tight_base_refresh.selected_revision(db, user.id, upload_id, chart_revision, scan=scan)
                if revised:
                    qualified = revised["charts"]
                    values.update(chart_checked_at=revised["checked_at"], chart_revision=revised["id"])
                    if scan == TIGHT_BASE:
                        values["tight_base_coverage"] = revised["coverage"]
                    if values.get("setup_policy"):
                        values.update(setup_coverage=revised["coverage"], selection=revised["coverage"].get("selection"))
                if chart_revision is not None and tight_base_refresh.repairable(values):
                    latest = await tight_base_refresh.with_latest_evidence(db, user.id, {**values, "id": upload_id})
                    recovered = latest.get("tight_base_evidence_id") or latest.get("chart_evidence_id")
                    if recovered and recovered != chart_revision:
                        values["recovered_chart_revision"] = recovered
                if tight_base_refresh.repairable(values) and "recovered_chart_revision" not in values:
                    if progress := await tight_base_refresh.progress_summary(db, user.id, scope, upload_id):
                        if not revised or progress["checked_at"] > revised["checked_at"]:
                            values["chart_recovery"] = progress
            capture = {"capture": {"id": upload_id, "source": values.get("source"),
                                   "data_as_of": values.get("data_as_of"), "query": values.get("query"),
                                   **({field: values[field] for field in ("required_query", "tight_base_coverage",
                                                                         "chart_checked_at", "chart_revision",
                                                                         "recovered_chart_revision", "chart_recovery",
                                                                         "setup_policy", "setup_coverage", "selection")
                                       if field in values}
                                      if qualified is not None else {})}}
    from .og_advice_sources import india_listing

    selected, seen = [], set()
    for index, ((line, cells), chart) in enumerate(zip(body, data["charts"], strict=True)):
        if qualified is not None and view == "qualified":
            chart = india_listing(resolutions[index][0])
            if chart not in qualified or chart in seen:
                continue
            seen.add(chart)
        resolution = resolutions[index] if index < len(resolutions) else None
        issue = resolution[2] if qualified is not None and view == "source" and resolution else None
        selected.append({"line": line, "cells": cells + [""] * (len(headers) - len(cells)), "listing": chart,
                         "identity": holdings.source_key(resolution[0], market) if resolution else chart,
                         **({"listing_issue": issue} if issue else {}),
                         **({"setup_chart": qualified[chart].get("setup_chart"), "match_tier": qualified[chart].get("match_tier")}
                            if qualified is not None and chart in qualified and qualified[chart].get("setup_chart") else {})})
    return {"columns": [header or f"Column {index + 1}" for index, header in enumerate(headers)],
            **capture,
            "name_column": data["name_column"], "warnings": [*warnings, *data["warnings"]],
            "rows": selected}


@router.post("/{upload_id}/recheck-tight-base")
async def recheck_tight_base(portfolio: Portfolio, upload_id: int, response: Response,
                             db=Depends(get_async_db), user=Depends(get_current_user)):
    return await recheck_chart_capture(portfolio, upload_id, response, db, user, TIGHT_BASE)


@router.post("/{upload_id}/recheck-charts")
async def recheck_charts(portfolio: Portfolio, upload_id: int, response: Response, scan: ScanId,
                         db=Depends(get_async_db), user=Depends(get_current_user)):
    if scan not in REQUIREMENTS:
        raise HTTPException(404, "Select a rule scan with chart evidence.")
    return await recheck_chart_capture(portfolio, upload_id, response, db, user, scan)


async def recheck_chart_capture(portfolio, upload_id, response, db, user, scan):
    response.headers["Cache-Control"] = "private, no-store"
    market, owner = market_for(portfolio), user.id
    scope = feed_scope(market, "fresh", scan)
    summary = await db.scalar(records(owner, market, scope, "upload").where(ActivityLog.id == upload_id)
                              .with_only_columns(ActivityLog.details))
    if not summary:
        raise HTTPException(404, "This screener capture is unavailable in this portfolio.")
    saved = {**json.loads(summary), "id": upload_id, "scan": scan}
    if not tight_base_refresh.coverage_for(saved):
        raise HTTPException(409, "This capture predates verified chart filtering.")
    data = await archived_file(db, owner, market, upload_id, scope=scope)
    return await tight_base_refresh.recheck(db, owner, saved, data, requested=True)


@router.post("", status_code=201)
async def publish(portfolio: Portfolio, body: PublishedCsv, response: Response,
                  db=Depends(get_async_db), user=Depends(get_current_user), feed: Literal["fresh", "holdings"] = "fresh",
                  scan: ScanId = CSV_SCREENER):
    started = perf_counter()
    response.headers["Cache-Control"] = "private, no-store"
    market, owner = market_for(portfolio), user.id
    scope = feed_scope(market, feed, scan)
    request_id = getattr(body, "request_id", None)
    empty_as_of = getattr(body, "empty_as_of", None)
    if ((request_id is not None and (market != "india" or feed != "fresh"))
            or (scan != CSV_SCREENER and request_id is None)
            or (empty_as_of and request_id is None)):
        raise HTTPException(422, "Select the pending India scan request for this capture.")
    filename, raw = decode_upload(body)
    if request_id and not filename.startswith(csv_scorecard_schema.EDITION_PREFIX):
        raise HTTPException(422, "Use the Screener.in capture filename for the requested scan.")
    try:
        headers, rows, _ = await asyncio.to_thread(read_csv, raw, allow_empty=bool(empty_as_of))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if empty_as_of and rows:
        raise HTTPException(422, "A zero-match CSV must contain only the header.")
    as_of = digest = None
    tight_base_charts = setup_charts = None
    chart_recovery = None
    resolved_receipts = []
    if scope == HOLDINGS_SCOPE or filename.startswith(csv_scorecard_schema.EDITION_PREFIX) or tuple(headers) == csv_scorecard_schema.headers_for(market):
        if tuple(headers) != csv_scorecard_schema.headers_for(market) or any(len(cells) != len(headers) for _, cells in rows):
            raise HTTPException(422, "Use the 33 input columns and four metadata columns for this market.")
        dates = ({timestamp(cells[3], market) for _, cells in rows} if rows
                 else {timestamp(empty_as_of, market)})
        if len(dates) != 1 or None in dates or next(iter(dates)) > datetime.now(timezone.utc):
            raise HTTPException(422, "Use one valid capture timestamp at or before now for the entire CSV.")
        as_of, = dates
        digest = sha256(raw).hexdigest()

    columns = columns_for(headers, market, {})
    labels = {column["field"]: column["index"] for column in columns if column["kind"] == "identity"}
    name_column = next((labels[key] for key in ("name", "symbol", "nse", "bse", "isin") if key in labels), None)
    listings, directory_warnings, warnings = [], [], []
    identity_diagnostics = {}
    if name_column is not None and rows:
        await db.rollback()
        if market == "us":
            from .csv_import_identity import requested_csv_symbols
            listings, directory_warnings = await directory_for(market, owner, datetime.now(timezone.utc),
                                                               requested_symbols=requested_csv_symbols(columns, rows))
        else:
            listings, directory_warnings = await directory_for(market, owner, datetime.now(timezone.utc),
                **({"identity_diagnostics": identity_diagnostics} if request_id is not None else {}))
    resolutions = await asyncio.to_thread(resolve_rows, columns, rows, listings, market)
    recovery_receipt = None
    if request_id and market == "india" and as_of is not None and "nse" in labels and not directory_warnings:
        nse_column = labels["nse"]
        requested = {cells[nse_column].strip().upper() for (_, cells), (security, _, issue) in zip(rows, resolutions, strict=True)
                     if security is None and issue and "identifier could not be verified" in issue
                     and nse_column < len(cells)}
        recovered, recovery_receipt = await official_nse_recovery(
            listings, requested, as_of, excluded=identity_diagnostics)
        if recovered:
            listings = [*listings, *recovered]
            resolutions = await asyncio.to_thread(resolve_rows, columns, rows, listings, market)
    charts = [f"{listing['exchange']}:{listing['symbol']}" if (listing := reported or security) else None
              for security, reported, _ in resolutions]
    if directory_warnings and None in charts:
        warnings.append("Some TradingView links could not be checked because the listing directory was unavailable.")
    if (unlinked := charts.count(None)):
        warnings.append(f"No verified TradingView listing for {unlinked} of {len(rows)} records.")

    summary = {"filename": filename, "uploaded_at": datetime.now(timezone.utc).isoformat(),
               "source": infer_source(filename, headers, market), "records": len(rows),
               "parameters": sum(column["kind"] == "parameter" for column in columns)}
    if not directory_warnings:
        summary["valid"] = len({(security["exchange"], security["symbol"]) for security, _, _ in resolutions if security})
    duration_seconds = getattr(body, "duration_seconds", None)
    summary["duration_seconds"] = duration_seconds if duration_seconds is not None else round(perf_counter() - started)
    if as_of is not None:
        await store.lock(db, owner)
        latest = await latest_upload(db, owner, market, scope=scope, request_id=request_id)
        if same_upload(latest, digest, request_id, as_of):
            await db.commit()
            return latest
        if request_id:
            from . import fresh_scan

            request = await fresh_scan.validate_publication(db, owner, scan, request_id, as_of, details=True)
            query = request.get("query")
            summary.update(request_id=request_id, scan=scan, query=query)
            if request.get("retry_of_request_id"):
                summary.update(retry_of_request_id=request["retry_of_request_id"],
                               workflow_sequence=request["workflow_sequence"])
            setup = scan if request.get("setup_policy") == SETUP_POLICY and scan in REQUIREMENTS else None
            if scan == TIGHT_BASE or setup:
                from .india_chart_recovery import ChartRecovery
                from .india_setup_selection import select as select_setup
                from .og_advice_sources import india_tight_base_assessment
                from .screener_queries import TIGHT_BASE_GATE

                # Let the relay capture the remaining queries while the recovery
                # worker fetches missing charts for this saved CSV.
                await db.commit()
                chart_recovery = ChartRecovery()
                qualified, coverage = await india_tight_base_assessment(
                    db, resolutions, as_of, recover=True, allow_network=False,
                    directory_unavailable=bool(directory_warnings), owner=owner, setup=setup, recovery=chart_recovery,
                    resolved_receipts=resolved_receipts)
                if setup:
                    qualified, coverage = select_setup(scan, qualified, coverage, headers, rows, resolutions, request)
                    summary.update(setup_policy=SETUP_POLICY, setup_coverage=coverage, required_query=REQUIREMENTS[scan],
                                   **({"selection": coverage["selection"]} if "selection" in coverage else {}))
                if scan == TIGHT_BASE:
                    tight_base_charts = qualified
                else:
                    setup_charts = qualified
                await db.commit()
                await store.lock(db, owner)
                latest = await latest_upload(db, owner, market, scope=scope, request_id=request_id)
                if same_upload(latest, digest, request_id, as_of):
                    await db.commit()
                    return latest
                await fresh_scan.validate_publication(db, owner, scan, request_id, as_of)
                summary.update(valid=coverage["qualified"], chart_checked_at=datetime.now(timezone.utc).isoformat())
                if scan == TIGHT_BASE:
                    summary.update(tight_base_policy=TIGHT_BASE_CHANNEL_POLICY, tight_base_coverage=coverage,
                                   required_query=REQUIREMENTS[scan] if setup else TIGHT_BASE_GATE)
                if setup:
                    summary.update({key: request[key] for key in ("strict_query", "relaxed_query") if key in request})
        if scope == HOLDINGS_SCOPE:
            active = holdings.broker_holdings(await holdings.latest_snapshot(db, owner, market), market)
            keys = [holdings.matched_key(security, active, market, reported) for security, reported, _ in resolutions]
            if None in keys or len(keys) != len(set(keys)):
                raise HTTPException(422, "Each row must identify one distinct active holding in the latest Stage 1 snapshot.")
        if latest and latest.get("data_as_of") and datetime.fromisoformat(latest["data_as_of"]) > as_of:
            raise HTTPException(409, "A newer 33-input snapshot is already published.")
        summary.update(data_as_of=as_of.isoformat(), parameters=len(csv_scorecard_schema.INPUTS), content_sha256=digest)
    pending_charts = chart_recovery is not None and tight_base_refresh.repairable(summary)
    if pending_charts:
        summary["chart_recovery_pending"] = True
    record = add(db, owner, market, scope, "upload", summary, request_id)
    await db.flush()
    if request_id and summary.get("retry_of_request_id"):
        from . import storage

        recovery = await storage.lookup(db, owner, "india", fresh_scan.RECOVERY_KIND, request_id)
        fresh_scan.record_upload(db, recovery, {**summary, "id": record.id})
    add(db, owner, market, scope, "raw", {
        "content": body.content, "name_column": name_column, "charts": charts, "warnings": warnings,
        "resolutions": resolutions, "directory_warnings": directory_warnings, "verified_empty": not rows,
        **({"tight_base_charts": tight_base_charts} if tight_base_charts is not None else {}),
        **({"setup_charts": setup_charts} if setup_charts is not None else {}),
    }, record.id)
    if request_id is not None:
        from sqlalchemy import select
        from app.domains.runs.models import AutoRebalanceWorkflow, AutoRebalanceWorkflowStage
        from app.domains.runs.workflow_events import record as log_event, record_listing_batches
        from .chart_receipts import identity_receipts

        workflow_id = await db.scalar(select(AutoRebalanceWorkflow.id).join(
            AutoRebalanceWorkflowStage, AutoRebalanceWorkflowStage.workflow_id == AutoRebalanceWorkflow.id
        ).where(AutoRebalanceWorkflowStage.id == request_id,
                AutoRebalanceWorkflow.user_id == owner, AutoRebalanceWorkflow.portfolio == "india"))
        if workflow_id is not None:
            log_event(db, workflow_id, "screener.capture_saved", scan,
                request_id=request_id, capture_id=record.id, capture_at=summary.get("data_as_of"),
                content_sha256=summary.get("content_sha256"), rows=len(rows),
                resolved=sum(security is not None for security, _, _ in resolutions),
                unresolved=sum(security is None for security, _, _ in resolutions),
                status="partial" if any(security is None for security, _, _ in resolutions) else "completed",
                duration_seconds=summary.get("duration_seconds"))
            record_listing_batches(db, workflow_id, "screener.identity_receipt", scan,
                capture_id=record.id, request_id=request_id,
                listings=list(identity_receipts(rows, resolutions, labels, identity_diagnostics)))
            record_listing_batches(db, workflow_id, "chart.listing_outcome", scan,
                request_id=request_id, capture_id=record.id, listings=resolved_receipts)
            if recovery_receipt is not None:
                log_event(db, workflow_id, "screener.identity_fallback", scan, request_id=request_id,
                          capture_id=record.id, **recovery_receipt)
    if pending_charts:
        outcome = tight_base_refresh.result(qualified, coverage, summary["chart_checked_at"])
        tight_base_refresh.save_progress(db, owner, scope, record.id, chart_recovery, outcome, qualified)
    result = {**summary, "id": record.id}
    await db.commit()
    return result

