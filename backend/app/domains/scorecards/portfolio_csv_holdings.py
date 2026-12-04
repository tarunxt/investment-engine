"""Match a private, uploaded research CSV to the broker's recorded holdings."""

from sqlalchemy import select

from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from . import csv_scorecard_schema
from .csv_import_format import columns_for, normalize
from .universe import finite


async def latest_snapshot(db, owner, market):
    model = ZerodhaPortfolioSnapshot if market == "india" else IndMoneyUsPortfolioSnapshot
    query = select(model).where(model.user_id == owner)
    if market == "us":
        query = query.where(model.parse_status == "parsed")
    snapshot = await db.scalar(query.order_by(model.captured_at.desc(), model.id.desc()).limit(1))
    if not snapshot or len(snapshot.holdings) != snapshot.holdings_count:
        return None
    if market == "us" and snapshot.reported_holdings_count not in (None, snapshot.holdings_count):
        return None
    return snapshot


def broker_holdings(snapshot, market):
    holdings = {}
    for row in snapshot.holdings if snapshot else ():
        if market == "india":
            settled, unsettled = finite(row.get("quantity")), finite(row.get("t1_quantity", 0))
            if not (settled or unsettled):
                continue
            exchange, symbol = row.get("exchange", ""), row.get("tradingsymbol", "")
        else:
            if not finite(row.get("quantity")):
                continue
            exchange, _, symbol = str(row.get("symbol") or "").upper().rpartition(":")
        if not symbol:
            continue
        exchange, symbol = exchange.upper(), symbol.upper()
        key = row.get("isin") if market == "india" else None
        listing = f"{exchange}:{symbol}" if exchange else None
        cells = [row.get("company_name") or row.get("name") or symbol,
                 symbol if exchange == "NSE" or market == "us" else "",
                 exchange if market == "us" else symbol if exchange == "BSE" else "", ""]
        holdings.setdefault(key or listing or symbol, {
            "name": cells[0], "listing": listing, "symbol": symbol, "cells": cells,
        })
    return holdings


def source_key(security, market):
    if not security:
        return None
    if market == "india" and security.get("isin"):
        return security["isin"]
    return f"{security['exchange']}:{security['symbol']}"


def matched_key(security, holdings, market, reported=None):
    key = source_key(security, market)
    if key in holdings:
        return key
    if not security:
        return None
    for candidate in (security, reported):
        if candidate and (listing := f"{candidate['exchange']}:{candidate['symbol']}") in holdings:
            return listing
    # An IndMoney snapshot can contain bare symbols. The upload must resolve them in the listing directory.
    if market == "us" and security["symbol"] in holdings:
        return security["symbol"]
    return None


async def attach(db, owner, manifest):
    """Pin the holdings evidence to the same immutable revision as the CSV Screener run."""
    from .gpt_csv_output import HOLDINGS_SCOPE, latest_upload, load_upload

    market = manifest["market"]
    holdings = {row.get("isin") or row["listing"]: row for row in manifest["stocks"]
                if row["origin"] in ("holding", "both") and (row.get("units") or 0) > 0}
    if not holdings:
        return
    saved = await latest_upload(db, owner, market, scope=HOLDINGS_SCOPE)
    manifest["portfolio_csv_holdings"] = {"snapshot_id": manifest["snapshot_id"], "eligible": len(holdings)}
    if not saved:
        return
    file, headers, rows, _ = await load_upload(db, owner, market, saved["id"], scope=HOLDINGS_SCOPE)
    reference = f"holdings-csv:{saved['id']}"
    parameters = columns_for(headers, market, {})[len(csv_scorecard_schema.METADATA):]
    receipts = {}
    for (line, cells), (security, reported, _) in zip(rows, file["resolutions"], strict=True):
        key = matched_key(security, holdings, market, reported)
        if key is None:
            continue
        stock = holdings[key]
        values = [normalize(cells[column["index"]], column, market) for column in parameters]
        receipts[stock["listing"]] = {
            "line": line, "as_of": saved["data_as_of"], "reported_listing": source_key(reported, "us"),
            "values": [value for value, _ in values], "units": [unit for _, unit in values],
        }
    manifest["portfolio_csv_holdings"].update(
        reference=reference, rows=receipts, csv={**saved, "portfolio_upload_id": saved["id"], "columns": parameters},
    )
