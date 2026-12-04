"""Private CSV snapshots for the portfolio's second GPT screener output."""

import asyncio
import base64
import json
from datetime import datetime, timezone
from hashlib import sha256

from fastapi import APIRouter, Depends, HTTPException, Response

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing import store
from app.domains.scorecards import csv_scorecard_schema
from app.domains.scorecards.csv_import_format import columns_for, infer_source, read_csv, timestamp
from app.domains.scorecards.csv_import_identity import ListingIndex, directory_for
from app.domains.scorecards.csv_imports import CsvFile, Portfolio, add, decode_upload, kind, market_for, records
from app.infrastructure.database.session import get_async_db

router = APIRouter(prefix="/runs/scorecards/{portfolio}/gpt-output-2", tags=["portfolio-screener-output"])
SCOPE = "gpt-output-2"
HISTORY_LIMIT = 35


def resolve_rows(columns, body, listings, market):
    directory = ListingIndex(listings, market)
    identifiers = {column["field"]: column["index"] for column in columns if column["kind"] == "identity"}
    return [directory.resolve({field: cells[index] for field, index in identifiers.items() if index < len(cells)})
            for _, cells in body]


async def latest_upload(db, owner, market):
    upload_id, summary = await store.latest(db, owner, kind(market, SCOPE, "upload"), {})
    return {**summary, "id": upload_id} if upload_id else None


async def archived_file(db, owner, market, upload_id):
    query = records(owner, market, SCOPE, "raw").where(ActivityLog.resource_id == upload_id)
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


@router.get("/{upload_id}")
async def dataset(upload_id: int, portfolio: Portfolio, response: Response,
                  db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    data = await archived_file(db, user.id, market_for(portfolio), upload_id)
    headers, body, warnings = await asyncio.to_thread(read_csv, base64.b64decode(data["content"]))
    return {"columns": [header or f"Column {index + 1}" for index, header in enumerate(headers)],
            "name_column": data["name_column"], "warnings": [*warnings, *data["warnings"]],
            "rows": [{"line": line, "cells": cells + [""] * (len(headers) - len(cells)), "listing": chart}
                     for (line, cells), chart in zip(body, data["charts"], strict=True)]}


@router.post("", status_code=201)
async def publish(portfolio: Portfolio, body: CsvFile, response: Response,
                  db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    market, owner = market_for(portfolio), user.id
    filename, raw = decode_upload(body)
    try:
        headers, rows, _ = await asyncio.to_thread(read_csv, raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    as_of = digest = None
    if market == "india" and filename.startswith(csv_scorecard_schema.EDITION_PREFIX):
        if tuple(headers) != csv_scorecard_schema.CSV_HEADERS or any(len(cells) != len(headers) for _, cells in rows):
            raise HTTPException(422, "The Screener.in edition needs all 33 input columns and its four metadata columns.")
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
               "source": infer_source(filename, headers, market), "records": len(rows)}
    if as_of is not None:
        await store.lock(db, owner)
        latest = await latest_upload(db, owner, market)
        if latest and latest.get("content_sha256") == digest:
            await db.commit()
            return latest
        if latest and latest.get("data_as_of") and datetime.fromisoformat(latest["data_as_of"]) > as_of:
            raise HTTPException(409, "A newer 33-input Screener.in snapshot is already published.")
        summary.update(data_as_of=as_of.isoformat(), parameters=len(csv_scorecard_schema.INPUTS), content_sha256=digest)
    record = add(db, owner, market, SCOPE, "upload", summary)
    await db.flush()
    add(db, owner, market, SCOPE, "raw", {
        "content": body.content, "name_column": name_column, "charts": charts, "warnings": warnings,
        "resolutions": resolutions, "directory_warnings": directory_warnings,
    }, record.id)
    result = {**summary, "id": record.id}
    await db.commit()
    return result
