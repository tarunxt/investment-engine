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
from app.domains.scorecards.csv_import_identity import ListingIndex, directory_for
from app.domains.scorecards.csv_imports import CsvFile, Portfolio, add, decode_upload, kind, market_for, records
from app.infrastructure.database.session import get_async_db
from . import portfolio_csv_holdings as holdings
from .universe import utc

router = APIRouter(prefix="/runs/scorecards/{portfolio}/gpt-output-2", tags=["portfolio-screener-output"])
SCOPE = "gpt-output-2"
HOLDINGS_SCOPE = "gpt-output-2-holdings"
HISTORY_LIMIT = 35


class PublishedCsv(CsvFile):
    duration_seconds: int | None = Field(default=None, ge=0)


def resolve_rows(columns, body, listings, market):
    directory = ListingIndex(listings, market)
    identifiers = {column["field"]: column["index"] for column in columns if column["kind"] == "identity"}
    return [directory.resolve({field: cells[index] for field, index in identifiers.items() if index < len(cells)})
            for _, cells in body]


async def latest_upload(db, owner, market, *, scope=SCOPE):
    upload_id, summary = await store.latest(db, owner, kind(market, scope, "upload"), {})
    return {**summary, "id": upload_id} if upload_id else None


async def archived_file(db, owner, market, upload_id, *, scope=SCOPE):
    query = records(owner, market, scope, "raw").where(ActivityLog.resource_id == upload_id)
    record = await db.scalar(query)
    if record is None:
        raise HTTPException(404, "This CSV upload is unavailable in this portfolio.")
    return json.loads(record.details)


@router.get("")
async def history(portfolio: Portfolio, response: Response, db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    query = records(user.id, market_for(portfolio), SCOPE, "upload")
    entries = await db.scalars(query.order_by(ActivityLog.id.desc()).limit(HISTORY_LIMIT))
    return [{**json.loads(entry.details), "id": entry.id} for entry in entries]


async def load_upload(db, owner, market, upload_id, *, scope=SCOPE):
    data = await archived_file(db, owner, market, upload_id, scope=scope)
    headers, rows, warnings = await asyncio.to_thread(read_csv, base64.b64decode(data["content"]))
    return data, headers, rows, warnings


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
                  db=Depends(get_async_db), user=Depends(get_current_user), feed: Literal["fresh", "holdings"] = "fresh"):
    response.headers["Cache-Control"] = "private, no-store"
    market = market_for(portfolio)
    scope = HOLDINGS_SCOPE if feed == "holdings" else SCOPE
    data, headers, body, warnings = await load_upload(db, user.id, market, upload_id, scope=scope)
    resolutions = data.get("resolutions", ())
    return {"columns": [header or f"Column {index + 1}" for index, header in enumerate(headers)],
            "name_column": data["name_column"], "warnings": [*warnings, *data["warnings"]],
            "rows": [{"line": line, "cells": cells + [""] * (len(headers) - len(cells)), "listing": chart,
                      "identity": holdings.source_key(resolutions[index][0], market) if index < len(resolutions) else chart}
                     for index, ((line, cells), chart) in enumerate(zip(body, data["charts"], strict=True))]}


@router.post("", status_code=201)
async def publish(portfolio: Portfolio, body: PublishedCsv, response: Response,
                  db=Depends(get_async_db), user=Depends(get_current_user), feed: Literal["fresh", "holdings"] = "fresh"):
    started = perf_counter()
    response.headers["Cache-Control"] = "private, no-store"
    market, owner = market_for(portfolio), user.id
    scope = HOLDINGS_SCOPE if feed == "holdings" else SCOPE
    filename, raw = decode_upload(body)
    try:
        headers, rows, _ = await asyncio.to_thread(read_csv, raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    as_of = digest = None
    if scope == HOLDINGS_SCOPE or filename.startswith(csv_scorecard_schema.EDITION_PREFIX) or tuple(headers) == csv_scorecard_schema.headers_for(market):
        if tuple(headers) != csv_scorecard_schema.headers_for(market) or any(len(cells) != len(headers) for _, cells in rows):
            raise HTTPException(422, "Use the 33 input columns and four metadata columns for this market.")
        dates = {timestamp(cells[3], market) for _, cells in rows}
        if len(dates) != 1 or None in dates or next(iter(dates)) > datetime.now(timezone.utc):
            raise HTTPException(422, "Use one valid capture timestamp at or before now for the entire CSV.")
        as_of, = dates
        digest = sha256(raw).hexdigest()

    columns = columns_for(headers, market, {})
    labels = {column["field"]: column["index"] for column in columns if column["kind"] == "identity"}
    name_column = next((labels[key] for key in ("name", "symbol", "nse", "bse", "isin") if key in labels), None)
    listings, directory_warnings, warnings = [], [], []
    if name_column is not None:
        await db.rollback()
        listings, directory_warnings = await directory_for(market, owner, datetime.now(timezone.utc))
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
        latest = await latest_upload(db, owner, market, scope=scope)
        if scope == HOLDINGS_SCOPE:
            active = holdings.broker_holdings(await holdings.latest_snapshot(db, owner, market), market)
            keys = [holdings.matched_key(security, active, market, reported) for security, reported, _ in resolutions]
            if None in keys or len(keys) != len(set(keys)):
                raise HTTPException(422, "Each row must identify one distinct active holding in the latest Stage 1 snapshot.")
        if latest and latest.get("content_sha256") == digest:
            await db.commit()
            return latest
        if latest and latest.get("data_as_of") and datetime.fromisoformat(latest["data_as_of"]) > as_of:
            raise HTTPException(409, "A newer 33-input snapshot is already published.")
        summary.update(data_as_of=as_of.isoformat(), parameters=len(csv_scorecard_schema.INPUTS), content_sha256=digest)
    record = add(db, owner, market, scope, "upload", summary)
    await db.flush()
    add(db, owner, market, scope, "raw", {
        "content": body.content, "name_column": name_column, "charts": charts, "warnings": warnings,
        "resolutions": resolutions, "directory_warnings": directory_warnings,
    }, record.id)
    result = {**summary, "id": record.id}
    await db.commit()
    return result
