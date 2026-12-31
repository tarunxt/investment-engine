"""Store source files and immutable CSV analyses in the existing account ledger."""

import asyncio
import base64
import binascii
import json
from collections import Counter
from datetime import datetime, timezone
from time import perf_counter
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing import store
from app.infrastructure.database.session import get_async_db
from .csv_import_format import MARKETS, MAX_BYTES, Mapping, benchmark_context, columns_for, definitions, infer_source, normalize, read_csv, timestamp
from .csv_import_identity import ListingIndex, directory_for
from .screener_library import CSV_SCREENER, Strategy, read_library, read_us_library

router = APIRouter(prefix="/runs/scorecards/{portfolio}/csv-screeners", tags=["equity-csv-screeners"])
Portfolio = Literal["india", "indmoney_us"]
EMPTY = {"active": None, "output": None}


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=0)


class CsvFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=240)
    content: str = Field(min_length=1, max_length=4 * ((MAX_BYTES + 2) // 3))


class Upload(Change, CsvFile):
    pass


def decode_upload(body: CsvFile):
    filename = body.filename.replace("\\", "/").split("/")[-1].strip()
    if not filename.lower().endswith(".csv") or any(ord(char) < 32 for char in filename):
        raise HTTPException(422, "Choose a file with a .csv extension.")
    try:
        return filename, base64.b64decode(body.content, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise HTTPException(422, "The CSV upload could not be decoded.") from exc


class Remap(Change):
    mapping: Mapping


class Reuse(Change):
    upload_id: int = Field(gt=0)


def market_for(portfolio):
    return "india" if portfolio == "india" else "us"


def kind(market, strategy, event):
    return f"screeners.csv.v1.{market}.{strategy}.{event}"


def records(owner, market, strategy, event):
    return select(ActivityLog).where(ActivityLog.user_id == owner, ActivityLog.action == kind(market, strategy, event))


async def find(db, owner, market, strategy, event, record_id):
    record = await db.scalar(records(owner, market, strategy, event).where(ActivityLog.id == record_id))
    if not record:
        raise HTTPException(404, "This CSV import is unavailable in this strategy.")
    return json.loads(record.details)


def add(db, owner, market, strategy, event, data, upload_id=None):
    record = ActivityLog(user_id=owner, resource_type=CSV_SCREENER, resource_id=upload_id,
                         action=kind(market, strategy, event), details=json.dumps(data, ensure_ascii=False, allow_nan=False))
    db.add(record)
    return record


async def state(db, owner, market, strategy):
    return await store.latest(db, owner, kind(market, strategy, "state"), EMPTY)


async def assigned(db, owner, market, strategy):
    _, library = await (read_us_library if market == "us" else read_library)(db, owner)
    return CSV_SCREENER in library["assigned"].get(strategy, ())


async def check_change(db, owner, market, strategy, version):
    if not await assigned(db, owner, market, strategy):
        raise HTTPException(409, "Add CSV Screener to this strategy first.")
    current, saved = await state(db, owner, market, strategy)
    if current != version:
        raise HTTPException(409, "The CSV import changed. Reload it and try again.")
    return saved


async def show(db, owner, market, version, saved):
    from .gpt_csv_output import latest_upload

    identities, metrics = definitions(market)
    return {"version": version, **saved, "market": MARKETS[market], "fields": [*identities, *metrics],
            "portfolio_csv": await latest_upload(db, owner, market)}


async def save_state(db, owner, market, strategy, active, output, *, commit=True):
    data = {"active": active, "output": output}
    record = add(db, owner, market, strategy, "state", data)
    await db.flush()
    result = await show(db, owner, market, record.id, data)
    if commit:
        await db.commit()
    return result


def analyze(parsed, listings, warnings, market, mapping, source, stamp, *, resolutions=None):
    headers, body, parsing_warnings = parsed
    columns = columns_for(headers, market, mapping.columns)
    index = ListingIndex(listings, market) if resolutions is None else None
    directory_unavailable = bool(warnings)
    identity_columns = {col["field"]: col["index"] for col in columns if col["kind"] == "identity"}
    parameter_columns = [col for col in columns if col["kind"] == "parameter"]
    warnings = [*parsing_warnings, *warnings]
    if not identity_columns.keys() & {"name", "symbol", "nse", "bse", "isin"}:
        warnings.append("Map at least one ticker, company name or other stock identifier in Column Mapping.")
    if not mapping.as_of and "as_of" not in identity_columns:
        warnings.append("Supply a data date to let Scorecards check the freshness of compatible parameters.")
    default_date = timestamp(mapping.as_of, market)
    result, winners = [], {}
    for position, (line, cells) in enumerate(body):
        raw = cells + [""] * (len(columns) - len(cells))
        ids = {field: raw[index] for field, index in identity_columns.items()}
        date_text = ids.get("as_of", "").strip()
        row_date = timestamp(date_text, market) if date_text else default_date
        row_warning = ""
        if (date_text and not row_date) or (row_date and row_date > stamp):
            row_date = None
            row_warning = "Invalid or future data date."
        security, reported, reason = index.resolve(ids) if index is not None else resolutions[position]
        normalized = [normalize(raw[col["index"]], col, market) for col in parameter_columns]
        sector = next((value for col, (value, _) in zip(parameter_columns, normalized)
                       if col["field"] == "sector" and isinstance(value, str)), None)
        periods = {field: period.isoformat() for field in ("annual_period", "quarter_period", "balance_period")
                   if (period := timestamp(ids.get(field), market)) and row_date and period <= row_date}
        imported = {"as_of": row_date.isoformat() if row_date else None, "periods": periods,
                    "reporting_basis": ids.get("reporting_basis"),
                    "benchmarks": benchmark_context(market, sector),
                    "reported_listing": f"{reported['exchange']}:{reported['symbol']}" if reported else None,
                    "line": line, "values": [value for value, _ in normalized], "units": [unit for _, unit in normalized]}
        row = {"line": line, "raw": raw, "status": "unmatched", "reason": reason, "warning": row_warning,
               "reported_symbol": ids.get("symbol") or ids.get("nse") or ids.get("bse") or ids.get("isin"),
               "reported_exchange": ids.get("exchange"), "imported": imported}
        result.append(row)
        if security is None:
            continue
        row["security"] = security
        listing = f"{security['exchange']}:{security['symbol']}"
        rank = (imported["reported_listing"] == listing, sum(value is not None for value in imported["values"]))
        previous = winners.get(listing)
        if previous and rank <= previous[0]:
            row.update(status="duplicate", reason=f"Same security as row {previous[1]['line']}.")
        else:
            if previous:
                previous[1].update(status="duplicate", reason=f"Same security as row {line}.")
            row.update(status="valid", reason=None)
            winners[listing] = (rank, row)
    counts = Counter(row["status"] for row in result)
    observed = {row["imported"]["as_of"] for row in result}
    return {"columns": columns, "mapping": mapping.model_dump(mode="json"), "rows": result, "warnings": warnings,
            "directory_unavailable": directory_unavailable,
            "summary": {"source": source, "data_as_of": default_date.isoformat() if default_date else
                        next(iter(observed)) if len(observed) == 1 else None,
                        "records": len(result), "valid": counts["valid"], "duplicate": counts["duplicate"],
                        "unmatched": counts["unmatched"], "parameters": len(parameter_columns)}}


async def prepare(raw, owner, market, filename, mapping):
    stamp = datetime.now(timezone.utc)
    try:
        parsed = await asyncio.to_thread(read_csv, raw)
        columns_for(parsed[0], market, mapping.columns)
        if mapping.as_of and (not (date := timestamp(mapping.as_of, market)) or date > stamp):
            raise ValueError("Enter a valid data date and time at or before now.")
        if mapping.source and mapping.source not in (*MARKETS[market]["sources"], "CSV upload"):
            raise ValueError("Choose a data source offered for this market.")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if market == "us":
        from .csv_import_identity import requested_csv_symbols
        requested = requested_csv_symbols(columns_for(parsed[0], market, mapping.columns), parsed[1])
        listings, warnings = await directory_for(market, owner, stamp, requested_symbols=requested)
    else:
        listings, warnings = await directory_for(market, owner, stamp)
    source = mapping.source or infer_source(filename, parsed[0], market)
    return await asyncio.to_thread(analyze, parsed, listings, warnings, market, mapping, source, stamp)


async def save_analysis(db, owner, market, strategy, upload_id, info, data):
    data["summary"].update(info, upload_id=upload_id)
    record = add(db, owner, market, strategy, "analysis", data, upload_id)
    await db.flush()
    return {**data["summary"], "id": record.id}


async def freeze_portfolio_csv(db, owner, market, strategy, saved=None, *, source=None, scan=CSV_SCREENER,
                               workflow_only=False):
    """Pin a portfolio file. Corrections reuse parsed identities and leave the active file alone."""
    from .gpt_csv_output import archived_file, latest_upload, scan_scope
    from . import tight_base_refresh

    started = perf_counter()
    if scan == CSV_SCREENER and not await assigned(db, owner, market, strategy):
        return None
    scope = scan_scope(scan)
    if scan != CSV_SCREENER:
        strategy = scan
    if workflow_only and source is None:
        return None
    if source is None:
        source = await latest_upload(db, owner, market, scope=scope)
    if source is None:
        return None
    upload_id = source["id"]
    previous = await db.scalar(records(owner, market, strategy, "analysis").where(ActivityLog.resource_id == upload_id)
                               .order_by(ActivityLog.id.desc()).limit(1))
    existing = json.loads(previous.details) if previous else None
    evidence_id = source.get("tight_base_evidence_id") or source.get("chart_evidence_id")
    usable = existing and not existing.get("directory_unavailable")
    if workflow_only and not usable:
        return None
    previous_evidence = (existing or {}).get("summary", {})
    if usable and (previous_evidence.get("tight_base_evidence_id") or previous_evidence.get("chart_evidence_id")) == evidence_id:
        active = {**existing["summary"], "id": previous.id}
    else:
        file = await archived_file(db, owner, market, upload_id, scope=scope)
        raw = base64.b64decode(file["content"])
        mapping = Mapping.model_validate(existing["mapping"]) if existing else Mapping()
        resolutions = file.get("resolutions")
        if usable:
            data = existing
        elif resolutions is not None and not file.get("directory_warnings") and not existing:
            parsed = await asyncio.to_thread(read_csv, raw, allow_empty=file.get("verified_empty", False))
            data = await asyncio.to_thread(analyze, parsed, [], [], market, mapping, source["source"],
                                           datetime.now(timezone.utc), resolutions=resolutions)
        else:
            # Older portfolio files predate saved listing identities.
            data = await prepare(raw, owner, market, source["filename"], mapping)
        info = {"filename": source["filename"], "uploaded_at": source["uploaded_at"], "portfolio_upload_id": upload_id}
        if file.get("verified_empty"):
            info["data_as_of"] = source["data_as_of"]
        if source.get("query"):
            info.update(query=source["query"], request_id=source["request_id"])
        if "tight_base_charts" in file:
            data["tight_base_charts"] = file["tight_base_charts"]
            info.update({key: source[key] for key in ("tight_base_policy", "tight_base_coverage", "required_query")})
            info["valid"] = source["tight_base_coverage"]["qualified"]
            if evidence_id:
                revision = await tight_base_refresh.revision(db, owner, upload_id, evidence_id, scan=scan)
                if not revision:
                    raise HTTPException(409, "The verified Tight Base chart revision is unavailable.")
                data["tight_base_charts"] = revision["charts"]
                info["tight_base_evidence_id"] = evidence_id
            elif usable:
                data["summary"].pop("tight_base_evidence_id", None)
        if source.get("setup_policy"):
            info.update({key: source[key] for key in ("setup_policy", "setup_coverage", "required_query", "selection") if key in source})
            if "setup_charts" in file:
                data["setup_charts"] = file["setup_charts"]
                info["valid"] = source["setup_coverage"]["qualified"]
                if evidence_id:
                    revision = await tight_base_refresh.revision(db, owner, upload_id, evidence_id, scan=scan)
                    if not revision:
                        raise HTTPException(409, "The verified screener chart revision is unavailable.")
                    data["setup_charts"] = revision["charts"]
                    info["chart_evidence_id"] = evidence_id
        active = await save_analysis(db, owner, market, strategy, upload_id, info, data)
    if workflow_only:
        return active
    if saved is None:
        _, saved = await state(db, owner, market, strategy)
    if saved["active"] == active and saved["output"] and saved["output"]["id"] == active["id"]:
        return saved["output"]
    receipt = {**active, "run_at": datetime.now(timezone.utc).isoformat(),
               "duration_seconds": source.get("duration_seconds", round(perf_counter() - started))}
    await save_state(db, owner, market, strategy, active, receipt, commit=False)
    return receipt


@router.get("/{strategy}")
async def read(portfolio: Portfolio, strategy: Strategy, db=Depends(get_async_db), user=Depends(get_current_user)):
    market = market_for(portfolio)
    return await show(db, user.id, market, *await state(db, user.id, market, strategy))


@router.get("/{strategy}/history")
async def history(portfolio: Portfolio, strategy: Strategy, before: int | None = Query(None, gt=0),
                  db=Depends(get_async_db), user=Depends(get_current_user)):
    query = records(user.id, market_for(portfolio), strategy, "upload")
    if before:
        query = query.where(ActivityLog.id < before)
    entries = (await db.scalars(query.order_by(ActivityLog.id.desc()).limit(21))).all()
    return {"items": [{"id": record.id, **json.loads(record.details)} for record in entries[:20]],
            "next_before": entries[19].id if len(entries) > 20 else None}


@router.get("/{strategy}/history/{upload_id}")
async def last_analysis(portfolio: Portfolio, strategy: Strategy, upload_id: int,
                        db=Depends(get_async_db), user=Depends(get_current_user)):
    market = market_for(portfolio)
    record = await db.scalar(records(user.id, market, strategy, "analysis").where(ActivityLog.resource_id == upload_id)
                             .order_by(ActivityLog.id.desc()).limit(1))
    if not record:
        raise HTTPException(404, "This CSV import is unavailable in this strategy.")
    return {**json.loads(record.details)["summary"], "id": record.id}


@router.get("/{strategy}/analyses/{analysis_id}")
async def details(portfolio: Portfolio, strategy: Strategy, analysis_id: int, offset: int = Query(0, ge=0),
                  view: Literal["preview", "output"] = "preview", db=Depends(get_async_db), user=Depends(get_current_user)):
    data = await find(db, user.id, market_for(portfolio), strategy, "analysis", analysis_id)
    rows = data.pop("rows")
    if view == "output":
        rows = [row for row in rows if row["status"] == "valid"]
    return {**data, "rows": rows[offset:offset + 15], "total": len(rows), "offset": offset}


@router.post("/{strategy}/upload", status_code=201)
async def upload(portfolio: Portfolio, strategy: Strategy, body: Upload, db=Depends(get_async_db), user=Depends(get_current_user)):
    market, owner = market_for(portfolio), user.id
    await check_change(db, owner, market, strategy, body.version)
    filename, raw = decode_upload(body)
    await db.rollback()  # Release the read transaction before consulting listing sources.
    data = await prepare(raw, owner, market, filename, Mapping())
    await store.lock(db, owner)
    await check_change(db, owner, market, strategy, body.version)
    info = {"filename": filename, "uploaded_at": datetime.now(timezone.utc).isoformat()}
    receipt = add(db, owner, market, strategy, "upload", info)
    await db.flush()
    add(db, owner, market, strategy, "raw", {"content": body.content}, receipt.id)
    summary = await save_analysis(db, owner, market, strategy, receipt.id, info, data)
    return await save_state(db, owner, market, strategy, summary, None)


@router.post("/{strategy}/mapping")
async def remap(portfolio: Portfolio, strategy: Strategy, body: Remap, db=Depends(get_async_db), user=Depends(get_current_user)):
    market, owner = market_for(portfolio), user.id
    saved = await check_change(db, owner, market, strategy, body.version)
    if not (active := saved["active"]):
        raise HTTPException(409, "Upload a CSV before mapping columns.")
    if portfolio_upload_id := active.get("portfolio_upload_id"):
        from .gpt_csv_output import archived_file

        raw_file = await archived_file(db, owner, market, portfolio_upload_id)
    else:
        receipt = await db.scalar(records(owner, market, strategy, "raw").where(ActivityLog.resource_id == active["upload_id"]))
        raw_file = json.loads(receipt.details)
    raw = base64.b64decode(raw_file["content"])
    await db.rollback()
    data = await prepare(raw, owner, market, active["filename"], body.mapping)
    await store.lock(db, owner)
    await check_change(db, owner, market, strategy, body.version)
    info = {key: active[key] for key in ("filename", "uploaded_at", "portfolio_upload_id") if key in active}
    summary = await save_analysis(db, owner, market, strategy, active["upload_id"], info, data)
    return await save_state(db, owner, market, strategy, summary, None)


@router.post("/{strategy}/reuse")
async def reuse(portfolio: Portfolio, strategy: Strategy, body: Reuse, db=Depends(get_async_db), user=Depends(get_current_user)):
    market, owner = market_for(portfolio), user.id
    await store.lock(db, owner)
    saved = await check_change(db, owner, market, strategy, body.version)
    active = await last_analysis(portfolio, strategy, body.upload_id, db, user)
    return await save_state(db, owner, market, strategy, active, saved["output"] if active == saved["active"] else None)


@router.post("/{strategy}/run")
async def run(portfolio: Portfolio, strategy: Strategy, body: Change, db=Depends(get_async_db), user=Depends(get_current_user)):
    started = perf_counter()
    market, owner = market_for(portfolio), user.id
    await store.lock(db, owner)
    saved = await check_change(db, owner, market, strategy, body.version)
    if await freeze_portfolio_csv(db, owner, market, strategy, saved):
        result = await read(portfolio, strategy, db, user)
        await db.commit()
        return result
    active = saved["active"]
    if not active or not active["valid"]:
        raise HTTPException(422, "Upload a CSV with at least one verified stock before running the screener.")
    output = {**active, "run_at": datetime.now(timezone.utc).isoformat(),
              "duration_seconds": round(perf_counter() - started)}
    return await save_state(db, owner, market, strategy, active, output)


@router.post("/{strategy}/clear")
async def clear(portfolio: Portfolio, strategy: Strategy, body: Change, db=Depends(get_async_db), user=Depends(get_current_user)):
    market, owner = market_for(portfolio), user.id
    await store.lock(db, owner)
    await check_change(db, owner, market, strategy, body.version)
    return await save_state(db, owner, market, strategy, None, None)


async def current(db, owner, market, strategy, *, preview=False):
    if not await assigned(db, owner, market, strategy):
        return None
    _, saved = await state(db, owner, market, strategy)
    selected = saved["active" if preview else "output"]
    return selected if selected and (selected["valid"] or selected.get("portfolio_upload_id")) else None


async def output(db, owner, market, strategy, analysis_id):
    data = await find(db, owner, market, strategy, "analysis", analysis_id)
    columns = [col for col in data["columns"] if col["kind"] == "parameter"]
    matched = [{**row["security"], "csv": row["imported"]} for row in data["rows"] if row["status"] == "valid"]
    policy = data["summary"].get("tight_base_policy")
    if policy:
        from .og_advice_sources import india_listing

        charts = data.get("tight_base_charts", {})
        matched = [{**row, "tight_base_chart": charts[listing]}
                   for row in matched if (listing := india_listing(row)) in charts]
    if data["summary"].get("setup_policy"):
        from .og_advice_sources import india_listing
        charts = data.get("tight_base_charts", data.get("setup_charts", {}))
        matched = [{**row, "setup_chart": charts[listing]["setup_chart"], "match_tier": charts[listing].get("match_tier", "strict")}
                   for row in matched if (listing := india_listing(row)) in charts]
    unmatched = [{"line": row["line"], "reason": row["reason"], "exchange": row["reported_exchange"],
                  "symbol": row["reported_symbol"]} for row in data["rows"] if row["status"] == "unmatched"]
    return {"rows": matched, "jobs": [], "csv": {**data["summary"], "columns": columns}, "unmatched": unmatched,
            **({"tight_base_policy": policy} if policy else {})}

