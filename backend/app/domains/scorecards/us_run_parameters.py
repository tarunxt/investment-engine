"""Prepare the native CSV for the exact merged US workflow roster."""
import csv
import io
import json
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException
from sqlalchemy import select

from app.domains.auth.models import ActivityLog
from app.domains.dashboard.distribution_reference import us_directory, us_ticker
from app.domains.zerodha.upstox_quote_guard import redis_client
from . import screener_parameters as parameters, storage
from .csv_scorecard_schema import US_CSV_HEADERS, US_INPUTS
from .market_archive import identity_matches
from .research import NEW_YORK
from .us_bottom_screener import REQUEST_HEADERS
from .us_rule_screeners import SOURCE, collect

RESOURCE = "us-og-run-parameters"


async def queued(db, owner, base):
    from .screener_runs import ACTIVE_ACTIONS

    return await db.scalar(select(ActivityLog.id).where(ActivityLog.user_id == owner,
        ActivityLog.resource_id == base.row.workflow_id, ActivityLog.resource_type == RESOURCE,
        ActivityLog.action.in_(ACTIVE_ACTIONS)).limit(1))


def reference_rows(stocks, directory):
    for stock in stocks:
        listing, identity = stock["listing"], stock.get("identity")
        if not identity_matches("us", listing, identity):
            continue
        security, mic, share_class = json.loads(identity[3:])
        exchange, symbol = listing.split(":", 1)
        candidates = [row for row in directory.get(us_ticker(symbol), ())
                      if (row["venue"], row["symbol"]) == (exchange, symbol)]
        ref = candidates[0] if len(candidates) == 1 else {}
        yield {**ref, "venue": exchange, "symbol": symbol, "name": stock["name"],
               "identity": {"instrument": listing, "symbol": symbol, "listing_mic": mic,
                            "security_id": security, "share_class": share_class}}


async def build_csv(owner, manifest, captured):
    sources = parameters.selected_sources(manifest)
    stocks = [stock for stock, _ in parameters.roster(manifest, sources)]
    seeds = manifest["run_parameters"].get("rows", {})
    since = captured.astimezone(NEW_YORK).date()
    # The rule batch has already collected parameters for its verified matches.
    # Stage 3 only needs a new lookup for the rest of this run's holdings and Swing candidates.
    from .us_market import sessions

    latest_close = next(reversed(sessions(captured, 1).values()))
    fresh = {key: seed["values"] for key, seed in seeds.items()
             if datetime.fromisoformat(seed["as_of"]) == datetime.fromisoformat(latest_close)}
    missing = [row for row in stocks if row["listing"] not in fresh]
    other = {}
    if missing:
        async with redis_client() as cache, httpx.AsyncClient(timeout=7, headers=REQUEST_HEADERS) as client:
            directory = await us_directory(client, cache, since)
        _, other = await collect(owner, list(reference_rows(missing, directory)), captured)
    if not fresh and not any(data.get("current price") for data in other.values()):
        raise ValueError("US run parameters need verified completed-session price data.")
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(US_CSV_HEADERS)
    typed = []
    for line, stock in enumerate(stocks, 2):
        listing = stock["listing"]
        values = fresh.get(listing)
        if values is None:
            values = [other.get(listing, {}).get(key) for key, _, _ in US_INPUTS]
        row = [stock["name"], stock["symbol"], stock["exchange"], captured.isoformat(),
               *(parameters.display_value(value, field[2], "us") for field, value in zip(US_INPUTS, values, strict=True))]
        writer.writerow(row)
        typed.append((line, row))
    return out.getvalue().encode("utf-8"), *parameters.upload_rows(manifest, US_CSV_HEADERS, typed)


async def execute(sessions, owner, revision_id):
    from app.domains.runs.router import AUTO_REBALANCE_ACTIVE_STATUSES
    from .router import workflow
    from .screener_parameters_routes import base_revision, find_request, latest_for_source, save_capture

    async with sessions() as db:
        started = await storage.lookup(db, owner, "indmoney_us", "revision", revision_id)
        if not started or not started.manifest.get("us_og_rule_capture"):
            raise ValueError("The US workflow parameters revision is unavailable.")
        manifest = started.manifest
        current = await latest_for_source(db, started)
        if current.id != revision_id:
            return {"status": "completed", "revision_id": current.id}
    captured = datetime.now(timezone.utc)
    raw, as_of, rows = await build_csv(owner, manifest, captured)
    async with sessions() as db:
        parent = await workflow(db, owner, "indmoney_us", manifest["sequence"])
        base = await base_revision(db, owner, "indmoney_us", manifest["sequence"])
        if base.id != revision_id or parent.status not in AUTO_REBALANCE_ACTIVE_STATUSES or not await find_request(db, base):
            return {"status": "cancelled", "error": "This US workflow is no longer waiting for those parameters."}
        saved = await latest_for_source(db, base)
        if saved.id == revision_id:
            try:
                saved = await save_capture(db, base, f"us-workflow-{manifest['sequence']}-33-inputs.csv",
                                           raw, as_of, rows, waiting_only=True, source=SOURCE)
            except HTTPException as exc:
                raise ValueError(str(exc.detail)) from exc
        await db.commit()
        return {"status": "completed", "revision_id": saved.id}
