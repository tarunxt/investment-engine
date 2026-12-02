"""Account-owned Screener closing results, reconciled to the existing BFS universe."""
import csv
import io
import re
from datetime import date

from pydantic import BaseModel, Field


class Import(BaseModel):
    session: date
    version: int = Field(ge=0)
    query: str = Field(min_length=1, max_length=4000)
    latest: bool
    total: int = Field(ge=0, le=5000)
    csv_text: str = Field(min_length=1, max_length=1000000)


def ledger_key(day):
    return "bottom_fishing.closing_export.v1." + day


def same_query(export, settings):
    return (bool(export) and " ".join(export["query"].split()) == " ".join(settings.get("screen_query", "").split())
            and export["latest"] == bool(settings.get("latest_results")))


def parse(body):
    reader = csv.DictReader(io.StringIO(body.csv_text.lstrip("\ufeff")), strict=True)
    headers = reader.fieldnames or []
    if not {"NSE Code", "Name"} <= set(headers) or len(set(headers)) != len(headers):
        raise ValueError("Paste the complete CSV with NSE Code and Name headers.")
    rows = {}
    for row in reader:
        symbol = (row.get("NSE Code") or "").strip().upper()
        name = (row.get("Name") or "").strip()
        if None in row or not re.fullmatch(r"[A-Z0-9&._-]{1,64}", symbol) or not name or symbol in rows:
            raise ValueError("Each result must have one unique listing code and company name.")
        rows[symbol] = name
    if len(rows) != body.total:
        raise ValueError("The CSV row count must match the total reported by Screener.")
    return dict(session=body.session.isoformat(), query=body.query, latest=body.latest,
                total=body.total, companies=rows)


def reconcile(export, master, stocks, prior, rules):
    from .discovery import INDEX_SIZES
    by_isin = {master[key]["isin"]: key for key in stocks}
    old = {(r.get("exchange"), r["symbol"], r.get("isin")): r for r in (prior or {}).get("rows", [])}
    aliases = {}
    for key, stock in master.items():
        venue, symbol = key.split(":", 1)
        if venue in {"NSE", "BSE"}:
            aliases.setdefault(symbol, set()).add(stock["isin"])
            if venue == "BSE" and stock.get("exchange_token"):
                aliases.setdefault(stock["exchange_token"], set()).add(stock["isin"])
    rows, unresolved, excluded, used = [], [], [], set()
    for code, name in export["companies"].items():
        identities = aliases.get(code, set())
        if len(identities) != 1:
            unresolved.append(code)
            continue
        isin, = identities
        key = by_isin.get(isin)
        if key is None:
            excluded.append(code)
            continue
        if key in used:
            unresolved.append(code)
            continue
        used.add(key)
        venue, symbol = key.split(":", 1)
        stock = master[key]
        row = dict(exchange=venue, symbol=symbol, isin=isin, name=name,
                   listed_on=stock.get("listed_on"), exchange_token=stock.get("exchange_token"))
        saved = old.get((venue, symbol, isin), {})
        for field in ("session_volume", "columns"):
            if field in saved:
                row[field] = saved[field]
        if venue == "BSE":
            row["universe"] = rules.check("universe", **{f"nifty_{n}_member": 0 for n in INDEX_SIZES},
                                          nse_equity=0, isin_match=1)
        rows.append(row)
    return dict(rows=rows, total=len(rows), unknown=len(unresolved), complete=not unresolved,
                external_matches_only=True,
                universe_size=len(stocks), closing_export=dict(session=export["session"], total=export["total"],
                excluded=excluded, unresolved=unresolved), missing_counts={"Listing identity": len(unresolved)} if unresolved else {},
                pending_sample={code: ["Listing identity"] for code in unresolved[:12]})
