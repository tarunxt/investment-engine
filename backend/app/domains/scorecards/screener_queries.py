"""Account-owned queries shared by the two Stage 2 markets."""

from ast import And, BoolOp, dump
from functools import lru_cache
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.domains.auth.dependencies import get_current_user
from app.domains.bottom_fishing import store
from app.domains.bottom_fishing.query import compile_expression
from app.infrastructure.database.session import get_async_db
from .csv_import_format import CSV_NAME, CSV_SCREENER
from .csv_scorecard_schema import US_INPUTS
from .og_setup_gate import FIELDS as SETUP_FIELDS, POLICY as SETUP_POLICY, REQUIREMENTS
from .og_chart_advice import CHANNEL_BOTTOM_PERCENT, CHANNEL_POSITION_FIELD, TIGHT_BASE, TIGHT_BASE_CHANNEL_POLICY

ScanId = Literal["csv", "trend-pullback", "tight-base", "base-reclaim"]
PLAYBOOKS = {
    "trend-pullback": ("Trend & Pullback Scan", "Established trends and controlled pullbacks."),
    "tight-base": ("Tight Base Scan", "Tight price action on contracting volume."),
    "base-reclaim": ("Base & Reclaim Scan", "Recovering shares after an extended decline."),
}
NAMES = {CSV_SCREENER: CSV_NAME, **{key: card[0] for key, card in PLAYBOOKS.items()}}
DEFAULTS = {
    CSV_SCREENER: """Market Capitalization > 300 AND
Return on capital employed > 10 AND
Debt to equity < 1 AND
Sales growth 3Years > 0 AND
Profit growth 3Years > 0 AND
Cash from operations last year > 0 AND
Current price <= Low price + 0.15 * (High price - Low price) AND
Current price <= 1.10 * Low price AND
Return over 1day > -1 AND
MACD > MACD Previous Day""",
    "trend-pullback": """Market Capitalization > 300 AND
Volume 1month average > 50000 AND
DMA 50 > DMA 200 AND
Current price >= 0.98 * DMA 50 AND
Current price <= 1.12 * DMA 50 AND
Return over 1month > 0 AND
Return over 1week < 5 AND
RSI >= 48 AND RSI <= 65 AND
MACD > MACD Previous Day""",
    "tight-base": """Market Capitalization > 300 AND
Volume 1month average > 50000 AND
Current price >= DMA 50 AND
DMA 50 >= DMA 200 AND
Return over 1week >= -3 AND Return over 1week <= 3 AND
Return over 1month >= -5 AND Return over 1month <= 8 AND
Volume 1week average < Volume 1month average AND
RSI >= 48 AND RSI <= 65""",
    "base-reclaim": """Market Capitalization > 300 AND
Volume 1month average > 50000 AND
Current price < 0.85 * High price AND
Current price > Low price AND
Current price <= 1.35 * Low price AND
Current price >= 0.95 * DMA 50 AND
Return over 1week > 0 AND
RSI >= 43 AND RSI <= 62 AND
MACD > MACD Previous Day""",
}


# Retain exact former defaults so saved built-ins can migrate without overwriting custom queries.
LEGACY_DEFAULTS = DEFAULTS.copy()
DEFAULTS["trend-pullback"] = DEFAULTS["trend-pullback"].replace("1.12 * DMA 50", "1.05 * DMA 50").replace("Return over 1week < 5", "Return over 1week >= -6 AND Return over 1week <= 3").replace("RSI >= 48 AND RSI <= 65", "RSI >= 45 AND RSI <= 62")
DEFAULTS["tight-base"] = DEFAULTS["tight-base"].replace("Current price >= DMA 50 AND\nDMA 50 >= DMA 200 AND\n", "").replace("RSI >= 48 AND RSI <= 65", "RSI >= 38 AND RSI <= 65")


class QueryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    version: int = Field(ge=0)
    query: str = Field(min_length=1, max_length=4000)
    relaxed_query: str | None = Field(default=None, min_length=1, max_length=4000)


US_FIELDS = {key: key.replace(" ", "_") for key, _, _ in US_INPUTS}
US_CHANNEL_FIELDS = (CHANNEL_POSITION_FIELD, "tight base chart fit")
US_FIELDS.update({field: field.replace(" ", "_") for field in (*US_CHANNEL_FIELDS, *SETUP_FIELDS.values())})
TIGHT_BASE_GATE = (f"Tight base chart fit = 1 AND {CHANNEL_POSITION_FIELD} >= 0 "
                   f"AND {CHANNEL_POSITION_FIELD} <= {CHANNEL_BOTTOM_PERCENT}")
US_DEFAULTS = {scan: query.replace("Market Capitalization > 300", "Market Capitalization > 300\nAND Current price >= 5")
               for scan, query in DEFAULTS.items()}

LEGACY_US_DEFAULTS = {scan: query.replace("Market Capitalization > 300", "Market Capitalization > 300\nAND Current price >= 5") for scan, query in LEGACY_DEFAULTS.items()}

US_LIQUIDITY_FILTERS = """Market Capitalization > 300 AND
Current price >= 5 AND
Volume 1month average > 50000 AND
"""
US_RELAXED = {
    "trend-pullback": US_LIQUIDITY_FILTERS + """DMA 50 > DMA 200 AND
Current price >= 0.94 * DMA 50 AND
Current price <= 1.08 * DMA 50 AND
Return over 1month > -5 AND
Return over 1week >= -8 AND Return over 1week <= 5 AND
RSI >= 40 AND RSI <= 65""",
    "tight-base": US_LIQUIDITY_FILTERS + """Return over 1week >= -5 AND Return over 1week <= 5 AND
Return over 1month >= -8 AND Return over 1month <= 12 AND
Volume 1week average <= 1.15 * Volume 1month average AND
RSI >= 35 AND RSI <= 68""",
    "base-reclaim": US_LIQUIDITY_FILTERS + """Current price <= 0.92 * High price AND
Current price > Low price AND
Current price >= 0.90 * DMA 50 AND
RSI >= 38 AND RSI <= 68 AND
(Return over 1week > 0 OR MACD > MACD Previous Day)""",
}


@lru_cache(maxsize=64)
def compile_us_query(query):
    return compile_expression(query, US_FIELDS)


def compile_us_run_query(query, channel, setup=None):
    compiled = compile_us_query(query)
    gates = ([TIGHT_BASE_GATE] if channel else []) + ([f"{SETUP_FIELDS[setup]} = 1"] if setup else [])
    return BoolOp(op=And(), values=[compiled, *(compile_us_query(gate) for gate in gates)]) if gates else compiled


def applied_us_query(query, channel, setup=None):
    gates = ([TIGHT_BASE_GATE] if channel else []) + ([f"{SETUP_FIELDS[setup]} = 1"] if setup else [])
    return " AND\n".join([f"({query})", *(f"({gate})" for gate in gates)]) if gates else query


MINIMUM_CANDIDATES = 10
PREFERRED_CANDIDATES = 25


def selection_summary(strict, relaxed, relaxed_query, watchlist=()):
    total = strict + relaxed
    return dict(target=PREFERRED_CANDIDATES, minimum_target=MINIMUM_CANDIDATES,
                strict_matches=strict, relaxed_matches=relaxed,
                shortfall=max(0, PREFERRED_CANDIDATES - total),
                minimum_shortfall=max(0, MINIMUM_CANDIDATES - total),
                relaxed_query=relaxed_query, watchlist_count=len(watchlist),
                watchlist=sorted(watchlist)[:PREFERRED_CANDIDATES])


def guarded_relaxed_query(scan, query, market):
    """Explicit fallback preserves the built-in liquidity/trend floor."""
    floor = US_LIQUIDITY_FILTERS.rstrip().removesuffix(" AND")
    if market == "india":
        floor = floor.replace("Current price >= 5 AND\n", "")
    if scan == "trend-pullback":
        floor += " AND DMA 50 > DMA 200"
    return f"({floor}) AND ({query})"


def explicit_relaxation(scan, strict, relaxed, market):
    if scan not in SETUP_FIELDS:
        raise ValueError("Only chart-verified playbook scans support a relaxed query.")
    # A custom fallback may refine the already-approved wider playbook, but
    # may not expand beyond its bounded numerical range.
    envelope = US_RELAXED[scan] if market == "us" else US_RELAXED[scan].replace("Current price >= 5 AND\n", "")
    guarded = f"({envelope}) AND ({relaxed})"
    compile_us_query(strict)
    compile_us_query(guarded)
    # The combined envelope is compiled on US captures and exported to Screener.in.
    compile_us_query(f"({strict}) OR ({guarded})")
    return guarded


def us_run_queries(queries, explicit=None):
    # Never silently widen a customized query: only an explicit saved fallback
    # or the existing built-in fallback may be used.
    explicit = explicit or {}
    return {
        "us_rule_queries": queries,
        "setup_policy": SETUP_POLICY,
        "us_relaxed_queries": {
            scan: (explicit_relaxation(scan, query, explicit[scan], "us") if scan in explicit else US_RELAXED[scan])
            for scan, query in queries.items() if scan in US_RELAXED and
            (scan in explicit or dump(compile_us_query(query)) == dump(compile_us_query(US_DEFAULTS[scan])))
        },
        **({"tight_base_policy": TIGHT_BASE_CHANNEL_POLICY} if TIGHT_BASE in queries else {}),
    }


def india_run_query(scan, query, relaxed_query=None):
    if scan not in SETUP_FIELDS:
        return {"query": query}
    details = {"query": query, "setup_policy": SETUP_POLICY}
    if relaxed_query:
        relaxed = explicit_relaxation(scan, query, relaxed_query, "india")
        details.update(query=f"({query}) OR ({relaxed})", strict_query=query, relaxed_query=relaxed)
    elif query == DEFAULTS[scan]:
        relaxed = US_RELAXED[scan].replace("Current price >= 5 AND\n", "")
        details.update(query=relaxed, strict_query=query, relaxed_query=relaxed)
    return details


def action(scan, market="india"):
    return f"screeners.{'us-equities' if market == 'us' else 'screener-in'}.query.{scan}"


async def configuration(db, owner, scan, market="india"):
    defaults = US_DEFAULTS if market == "us" else DEFAULTS
    version, data = await store.latest(db, owner, action(scan, market), {"query": defaults[scan]})
    legacy = LEGACY_US_DEFAULTS if market == "us" else LEGACY_DEFAULTS
    query = defaults[scan] if data["query"] == legacy[scan] else data["query"]
    return {"version": version, "query": query, "name": NAMES[scan],
            **({"required_query": REQUIREMENTS[scan],
                "relaxed_query": data.get("relaxed_query")} if scan in REQUIREMENTS else {})}


def register(router, market="india"):
    @router.get("/query/{scan}")
    async def read(scan: ScanId, db=Depends(get_async_db), user=Depends(get_current_user)):
        return await configuration(db, user.id, scan, market)

    @router.post("/query/{scan}")
    async def save(scan: ScanId, body: QueryUpdate, db=Depends(get_async_db), user=Depends(get_current_user)):
        await store.lock(db, user.id)
        current = await configuration(db, user.id, scan, market)
        if current["version"] != body.version:
            raise HTTPException(409, "The query changed. Reload it before saving.")
        relaxed = body.relaxed_query
        # A legacy client saving an unchanged strict query must not reset a
        # saved fallback; changing strict without sending fallback clears it.
        if "relaxed_query" not in body.model_fields_set and current["query"] == body.query:
            relaxed = current.get("relaxed_query")
        if current["query"] == body.query and current.get("relaxed_query") == relaxed:
            return current
        try:
            if market == "us":
                compile_us_query(body.query)
            if relaxed is not None:
                explicit_relaxation(scan, body.query, relaxed, market)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        entry = store.append(db, user.id, action(scan, market),
                             {"query": body.query, **({"relaxed_query": relaxed} if relaxed else {})})
        await db.flush()
        updated = {**current, "query": body.query, "version": entry.id}
        if scan in REQUIREMENTS:
            updated["relaxed_query"] = relaxed
        await db.commit()
        return updated
