"""Point-in-time inputs for the independent Swing Playbooks strategy."""

import asyncio
import base64
import csv
import io
import json
import math
import re
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
from statistics import mean, median

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing.market import INDEX, INDEX_FALLBACK, archive_download
from app.domains.scorecards import csv_scorecard, csv_scorecard_schema, gpt_csv_output, technical_history, technical_sources
from app.domains.scorecards.csv_import_format import columns_for, normalize, timestamp as csv_timestamp
from app.domains.scorecards.csv_imports import records
from app.domains.scorecards.screener_parameters import actual_number, metric_columns
from app.domains.scorecards.technical_v3 import BENCHMARK, normalise
from app.domains.scorecards.universe import utc
from app.domains.zerodha.cash_evidence import read_equity_delivery_receipt
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from app.domains.zerodha.portfolio import kite_holding_values
from app.domains.zerodha.repository import ZerodhaCredentialRepository
from app.domains.zerodha.service import KiteError, ZerodhaService, service_for_user

from .benchmark import prior_benchmark

MARKET = "india"
SESSIONS = 65
MIN_SESSIONS = 61
MAX_LISTINGS = 500
QUOTE_MINUTES = 10
LISTING = re.compile(r"(?:NSE|BSE):[A-Z0-9&_.-]{1,64}")
ISIN = re.compile(r"IN[A-Z0-9]{10}")
BROKER = ZerodhaService()
BUSINESS_FACTORS = {
    "profitability": "capital_efficiency", "leverage": "balance_sheet", "earnings": "quarterly",
    "cash_flow": "cash_flow", "growth": "growth", "valuation": "valuation",
}


def number(value):
    try:
        return value if type(value) in (int, float) and math.isfinite(value) else None
    except OverflowError:
        return None


def positive(value):
    amount = number(value)
    return amount if amount is not None and amount > 0 else None


def timestamp(value, *, assume_zone=None):
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=assume_zone) if assume_zone else None


def key_fields(listing):
    market, instrument = listing.split(":", 1)
    return {"market": market, "instrument": instrument}


def identity(listing, isin, name=None):
    if not isinstance(listing, str) or not LISTING.fullmatch(listing):
        return None
    fields = key_fields(listing)
    verified_isin = isin if isinstance(isin, str) and ISIN.fullmatch(isin) else None
    return {**fields, "symbol": fields["instrument"], "name": name or fields["instrument"],
            "issuer": verified_isin, "isin": verified_isin}


def resolution_listing(row):
    return f"{row.get('exchange', '')}:{row.get('symbol', '')}" if isinstance(row, dict) else None


async def portfolio_snapshot(db, owner, cutoff, issues):
    table = ZerodhaPortfolioSnapshot
    snapshot = await db.scalar(select(table).where(table.user_id == owner, table.captured_at <= cutoff)
                               .order_by(table.captured_at.desc(), table.id.desc()).limit(1))
    if not snapshot or not isinstance(snapshot.holdings, list) or len(snapshot.holdings) != snapshot.holdings_count:
        issues.append("Complete owned Zerodha holdings snapshot unavailable.")
        return {}, []
    captured = utc(snapshot.captured_at)
    cash = await read_equity_delivery_receipt(db, owner, snapshot.id, captured, cutoff)
    if cash is None:
        issues.append("Fresh Kite cash-only delivery receipt unavailable. General margin cannot size the basket.")
    positions_complete = (isinstance(snapshot.net_positions, list)
                          and len(snapshot.net_positions) == snapshot.net_positions_count
                          and all(isinstance(row, dict) and number(row.get("quantity")) == 0
                                  for row in snapshot.net_positions))
    if not positions_complete:
        issues.append("Non-flat or unverified Kite net positions require exposure reconciliation.")
    holdings = [row for row in snapshot.holdings if isinstance(row, dict)]
    if len(holdings) != snapshot.holdings_count:
        issues.append("One or more Kite holdings are malformed.")
    portfolio = {"source": "Zerodha owned portfolio snapshot", "asOf": captured.isoformat(),
                 "snapshotId": snapshot.id, "verified": positions_complete and len(holdings) == snapshot.holdings_count,
                 "availableCash": cash["amount"] if cash else None, "cashEvidence": cash}
    return portfolio, holdings


async def import_revision(db, owner, cutoff, scope, issues):
    statement = records(owner, MARKET, scope, "upload").where(
        ActivityLog.created_at <= cutoff.astimezone(timezone.utc).replace(tzinfo=None)
    ).order_by(ActivityLog.id.desc()).limit(gpt_csv_output.HISTORY_LIMIT)
    entries = (await db.scalars(statement)).all()
    candidate = None
    for entry in entries:
        try:
            candidate = await validate_revision(db, owner, cutoff, scope, entry)
        except (HTTPException, ValueError, TypeError, KeyError, AttributeError):
            continue
        break
    if candidate is None:
        if entries:
            issues.append(f"No fresh, intact, canonical 33-field CSV revision in the {scope} publication history.")
        return []
    entry, archive, headers, rows, captured, published, content_hash, legacy = candidate
    resolutions = archive.get("resolutions")
    if resolutions is None or archive.get("directory_warnings"):
        listings, warnings = await gpt_csv_output.directory_for(MARKET, owner, datetime.now(timezone.utc))
        if warnings:
            issues.append(f"The market directory is unavailable for {scope} publication #{entry.id}.")
        if listings:
            resolutions = await asyncio.to_thread(
                gpt_csv_output.resolve_rows, columns_for(headers, MARKET, {}), rows, listings, MARKET,
            )
    if not isinstance(resolutions, list) or len(resolutions) != len(rows):
        issues.append(f"{scope} publication #{entry.id} has no verified listing mapping.")
        return []
    if entry.id != entries[0].id:
        issues.append(f"Using canonical {scope} publication #{entry.id}; newer uploads did not pass validation.")
    result = []
    parameters = metric_columns(MARKET)
    fields = csv_scorecard_schema.INPUTS
    invalid = 0
    for (line, cells), resolution in zip(rows, resolutions, strict=True):
        if not isinstance(resolution, (list, tuple)) or len(resolution) != 3:
            invalid += 1
            continue
        security, reported, _ = resolution
        ident = reported or security
        key = resolution_listing(ident)
        if not key or len(cells) != len(headers):
            invalid += 1
            continue
        meta = identity(key, ident.get("isin"), ident.get("name"))
        if not meta or not meta["isin"] or not isinstance(security, dict) or security.get("isin") != meta["isin"]:
            invalid += 1
            continue
        raw = {}
        values = {}
        for (field, header, measure), column in zip(fields, parameters, strict=True):
            value, unit = normalize(cells[column["index"]], column, MARKET)
            applicable = actual_number(value, unit, measure, MARKET)
            raw[field] = {"label": header, "unit": unit if applicable else None, "value": value if applicable else None}
            values[field] = (value / 100 if measure == "%" else value) if applicable else None
        result.append((key, meta, values, {"asOf": captured.isoformat(),
                      "source": "Screener.in 33-field owner publication", "verified": True,
                      "uploadId": entry.id, "scope": scope, "publishedAt": published.isoformat(), "line": line,
                      "contentSha256": content_hash, "metadataBasis": "Archive validated" if legacy else "At publication",
                      "reportedListing": resolution_listing(reported),
                      "rawInputs": raw}))
    if invalid:
        issues.append(f"{scope} has {invalid} rows without a verified exact security identity.")
    return result


async def validate_revision(db, owner, cutoff, scope, entry):
    summary = json.loads(entry.details)
    capture_hint = timestamp(summary.get("data_as_of"))
    if summary.get("data_as_of") is not None and (capture_hint is None or not cutoff - timedelta(days=4) <= capture_hint <= cutoff):
        raise ValueError("Invalid or stale published capture timestamp")
    published = timestamp(summary["uploaded_at"]) if summary.get("uploaded_at") is not None else utc(entry.created_at)
    if published is None or not cutoff - timedelta(days=4) <= published <= cutoff:
        raise ValueError("Publication receipt outside the eligibility window")
    archive, headers, rows, _ = await gpt_csv_output.load_upload(db, owner, MARKET, entry.id, scope=scope)
    if tuple(headers) != csv_scorecard_schema.CSV_HEADERS or not rows or any(len(cells) != len(headers) for _, cells in rows):
        raise ValueError("Non-canonical 33-field CSV")
    captures = {csv_timestamp(cells[3], MARKET) for _, cells in rows}
    if len(captures) != 1 or None in captures:
        raise ValueError("Capture timestamp varies or is invalid")
    captured, = captures
    if not cutoff - timedelta(days=4) <= captured <= published or capture_hint is not None and captured != capture_hint:
        raise ValueError("Captured data disagree with the publication timestamp")
    content = base64.b64decode(archive["content"], validate=True)
    content_hash = sha256(content).hexdigest()
    if summary.get("content_sha256") is not None and summary["content_sha256"] != content_hash:
        raise ValueError("Archived file does not match its published hash")
    legacy = any(summary.get(key) is None for key in ("data_as_of", "content_sha256", "uploaded_at"))
    return entry, archive, headers, rows, captured, published, content_hash, legacy


def parse_industries(content):
    groups = {}
    conflicts = set()
    active = set()
    for row in csv.DictReader(io.StringIO(content.decode("utf-8-sig"))):
        isin = (row.get("ISIN Code") or "").strip()
        listing = f"NSE:{(row.get('Symbol') or '').strip()}"
        group = (row.get("Industry") or "").strip()
        if row.get("Series") != "EQ" or not ISIN.fullmatch(isin) or not LISTING.fullmatch(listing):
            continue
        active.add((listing, isin))
        if group and isin in groups and groups[isin] != group:
            conflicts.add(isin)
        if group:
            groups[isin] = group
    if len(active) < 450:
        raise ValueError("Nifty 500 constituent feed incomplete")
    return {isin: group for isin, group in groups.items() if isin not in conflicts}, active


async def industries(cutoff):
    cache_key = f"swing-playbooks:nifty500-risk-groups:{cutoff.astimezone(technical_sources.INDIA).date()}"
    try:
        cache = technical_sources.redis_client()
    except RuntimeError:
        cache = None
    try:
        if cache is not None:
            try:
                cached = await cache.get(cache_key)
                if cached:
                    groups, active, observed = json.loads(cached)
                    return groups, {tuple(item) for item in active}, observed
            except (technical_sources.RedisError, ValueError, TypeError):
                pass
        async with httpx.AsyncClient(timeout=7) as client:
            data = await archive_download(client, INDEX, INDEX_FALLBACK)
        groups, active = await asyncio.to_thread(parse_industries, data)
        observed = datetime.now(timezone.utc).isoformat()
        if cache is not None:
            try:
                await cache.set(cache_key, json.dumps([groups, sorted(active), observed]), ex=21600)
            except technical_sources.RedisError:
                pass
        return groups, active, observed
    except (*technical_sources.ERRORS, TimeoutError):
        return {}, set(), None
    finally:
        if cache is not None:
            await cache.aclose()


def verified_bars(records, calendar, lineage, cutoff):
    isin = lineage.get("instrument")
    if not isin or not lineage.get("action_url") or not isinstance(lineage.get("actions"), list):
        return [], None
    sessions = list(calendar)[-MIN_SESSIONS:]
    normalized = {}
    venue_records = []
    for row in technical_sources.dated_bars(records):
        day = row["as_of"][:10]
        if (day in sessions and row.get("basis") == "venue-raw" and row.get("isin") == isin
                and technical_sources.eligible_vintage(row, cutoff)):
            venue_records.append(row)
            normalized.setdefault(day, row)
    adjusted, faults = normalise(venue_records, sessions, lineage["actions"], cutoff.isoformat())
    bars = []
    missing = []
    for day in sessions:
        vals = adjusted.get(day)
        if vals is None or not positive(vals[4]):
            missing.append(day)
            continue
        event = normalized[day]
        bars.append(dict(zip(("open", "high", "low", "close", "volume"), vals, strict=True),
                         asOf=calendar[day], completed=True, source=event["url"],
                         publishedAt=event.get("published_at"), receivedAt=event.get("received_at")))
    if not bars:
        return [], None
    return bars, {"asOf": bars[-1]["asOf"], "source": "NSE/BSE exchange archives, adjusted to current share basis",
                  "verified": True, "bars": bars, "expectedSessions": sessions,
                  "missingSessions": missing,
                  "faults": faults, "instrumentIsin": isin,
                  "historyHash": lineage.get("history_hash"), "actionSource": lineage["action_url"],
                  "calendarSource": lineage.get("calendar"), "instrumentSource": lineage.get("master")}


def scale(value, zero, full):
    return 100 * max(0.0, min(1.0, (value - zero) / (full - zero)))


def tick_price(value, tick, *, upward=False):
    if not positive(tick):
        return None
    rounding = math.ceil if upward else math.floor
    return round(rounding(value / tick + (-1e-9 if upward else 1e-9)) * tick, 8)


def base_window(high, low, atr, last):
    """Test 15–60 prior sessions for a ceiling touched on independent dates."""
    for size in range(15, 61):
        highs, lows = high[-size-1:-1], low[-size-1:-1]
        ceiling, floor = max(highs), min(lows)
        width = ceiling - floor
        tolerance = max(.35 * atr, .10 * width)
        positions = [i for i, value in enumerate(highs) if ceiling - value <= tolerance]
        touches = 0
        previous = -2
        for i in positions:
            if i - previous >= 2:
                previous = i
                touches += 1
        if touches >= 2 and 0 < width <= .25 * last:
            return size, touches, ceiling, floor
    return 0, 0, max(high[-21:-1]), min(low[-21:-1])


def signal_and_factors(bars, reference, tick):
    """Derive playbook shapes, stops and transparent factor scores from daily observations."""
    if len(bars) != MIN_SESSIONS or [bar["asOf"] for bar in bars] != [bar["asOf"] for bar in reference]:
        return None, {}
    close, high, low, volume = ([bar[key] for bar in bars] for key in ("close", "high", "low", "volume"))
    benchmark = [bar["close"] for bar in reference]
    last, prior = close[-1], close[-2]
    atr = mean(max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
               for i in range(len(close) - 14, len(close)))
    typical_volume = median(volume[-21:-1])
    baseline_range = mean((bar["high"] - bar["low"]) / bar["close"] for bar in bars[-25:-10])
    if not atr or not typical_volume or not baseline_range:
        return None, {}
    context_return = close[-29] / close[0] - 1
    relative20 = last / close[-21] - benchmark[-1] / benchmark[-21]
    relative60 = last / close[0] - benchmark[-1] / benchmark[0]
    old_relative = close[-21] / close[-41] - benchmark[-21] / benchmark[-41]
    sma50, prior_sma50 = mean(close[-50:]), mean(close[-55:-5])
    base_sessions, touches, base_high, base_low = base_window(high, low, atr, last)
    recent_swing_low, prior_swing_low = min(low[-6:-1]), min(low[-16:-6])
    range_width = base_high - base_low
    compression = mean((bar["high"] - bar["low"]) / bar["close"] for bar in bars[-10:]) / baseline_range
    base_candidate = bool(base_sessions and compression < .8)
    higher_low = recent_swing_low > prior_swing_low + .15 * atr
    prior_impulse = close[-6] / close[-16] - 1
    paused = prior >= base_high * .95 and recent_swing_low >= base_high - 3 * atr
    established = context_return >= .08 and sma50 > prior_sma50 and relative20 > 0 and relative60 > 0
    failed_breakdown = min(low[-4:]) < prior_swing_low - .15 * atr and last > prior_swing_low
    support_holds = higher_low or failed_breakdown
    easing = last / close[-6] > close[-6] / close[-11]
    reversal = context_return <= -.08 and support_holds and (relative20 > 0 or easing)
    momentum = established and (higher_low or paused)
    baseline_trigger, support = base_high, base_low
    pattern = "Range contraction" if base_candidate else "No qualifying shape"
    if reversal:
        baseline_trigger = max(high[-8:-1])
        support = min(low[-4:]) if failed_breakdown else recent_swing_low
        pattern = "Failed breakdown" if failed_breakdown else "Higher low"
    elif momentum:
        baseline_trigger = max(high[-11:-1])
        support = recent_swing_low
        pattern = "Higher low" if higher_low else "Bull flag" if prior_impulse >= .06 else "Pause near highs"
    trigger = tick_price(baseline_trigger, tick, upward=True)
    stop = tick_price(support - .25 * atr, tick)
    ceiling = tick_price(baseline_trigger + atr, tick)
    planned = max(last, trigger) if trigger else None
    volume_ratio = volume[-1] / typical_volume
    retained_high = max(high[:-1])
    target = (retained_high if retained_high > baseline_trigger else baseline_trigger + range_width)
    initial_risk = planned - stop if planned is not None and stop is not None else None
    signal = {"trigger": trigger, "entryCeiling": ceiling, "stop": stop, "plannedPrice": planned,
              "pattern": pattern, "supportHolds": support_holds, "downsideEases": easing,
              "baseSessions": base_sessions if base_candidate else 0, "ceilingTouches": touches,
              "volumeConfirmation": volume_ratio >= 1.5, "breakoutVolumeRatio": volume_ratio,
              "targetReference": target, "targetBasis": "Prior 60-session high" if retained_high > baseline_trigger
              else "Prior range height projected from trigger", "atr": atr, "compressionRatio": compression}
    factors = {
        "trend_strength": mean((scale((last - sma50) / atr, 0, 4), scale((sma50 - prior_sma50) / atr, 0, 2))),
        "relative_strength": mean((scale(relative20, 0, .10), scale(relative60, 0, .25))),
        "pullback_quality": mean((scale((recent_swing_low - prior_swing_low) / atr, -.5, 1),
                                  scale((base_high - prior) / atr, 3, 0))),
        "volume_support": scale(volume_ratio, .6, 1.8),
        "compression": scale(compression, 1, .45),
        "base_structure": mean((scale(touches, 1, 4), scale(range_width / last, .25, .04))),
        "volume_dryup": scale(median(volume[-11:-1]) / median(volume[-26:-11]), 1.1, .5),
        "participation": scale(volume_ratio, .8, 2),
        "reversal_structure": scale(1 if failed_breakdown else .75 if higher_low else 0, 0, 1),
        "easing_downside": scale(last / close[-6] - close[-6] / close[-11], 0, .15),
        "relative_improvement": scale(relative20 - old_relative, 0, .18),
        "reclaim_demand": scale((last - bars[-1]["open"]) / atr * min(volume_ratio, 2), 0, 1.8),
        "upside_vs_risk": scale((target - planned) / initial_risk, 1, 3) if positive(initial_risk) else None,
        "stop_quality": scale(initial_risk / atr, 4, 1) if positive(initial_risk) else None,
        "turnover": median(bar["close"] * bar["volume"] for bar in bars[-20:]),
    }
    return signal, factors


def combine_factors(values, technical):
    parts = csv_scorecard.factor_parts(values, 50_000_000)
    business = {}
    for name, factor in BUSINESS_FACTORS.items():
        components = parts[factor]
        if (all(values[key] is not None for component in components for key in component["keys"])
                and all("Uses 50 points" not in (component.get("decision") or "") for component in components)):
            business[name] = sum(component["score"] * component["share"] for component in components)
    return {**technical, **business, "market_cap": values["market capitalization"],
            "return_on_capital": values["return on capital employed"],
            "debt_to_equity": values["debt to equity"], "interest_coverage": values["interest coverage ratio"],
            "revenue_growth": values["yoy quarterly sales growth"],
            "earnings_growth": values["yoy quarterly profit growth"], "price_to_earnings": values["price to earning"],
            "promoter_pledge": values["pledged percentage"]}


def quote_rows(raw, candidates, now, market_close):
    quotes = []
    for key, meta in candidates.items():
        row = raw.get(key) if isinstance(raw, dict) else None
        if not isinstance(row, dict):
            continue
        depth = row.get("depth")
        sells = depth.get("sell") if isinstance(depth, dict) else None
        ask = sells[0] if isinstance(sells, list) and sells and isinstance(sells[0], dict) else {}
        price, qty = positive(ask.get("price")), positive(ask.get("quantity"))
        observed = timestamp(row.get("timestamp"), assume_zone=technical_sources.INDIA)
        traded = timestamp(row.get("last_trade_time"), assume_zone=technical_sources.INDIA)
        if (price is None or qty is None or int(qty) != qty or not observed or not traded
                or not now - timedelta(minutes=QUOTE_MINUTES) <= traded <= observed <= now):
            continue
        quotes.append({**key_fields(key), "verified": True, "asOf": observed.isoformat(),
                       "source": "Zerodha authenticated Kite /quote exact-venue best ask",
                       "lastTradeAt": traded.isoformat(), "price": price, "availableQuantity": int(qty),
                       "lotSize": meta["lotSize"], "tickSize": meta["tickSize"], "marketOpen": True,
                       "marketClosesAt": market_close.isoformat()})
    return quotes


async def execution_quotes(db, owner, listings, events, issues):
    now = datetime.now(timezone.utc)
    local = now.astimezone(technical_sources.INDIA)
    close = local.replace(hour=23, minute=59)
    trading_date = local.date().isoformat()
    if (local.weekday() >= 5 or not time(9, 15) <= local.time() < time(15, 30)
            or trading_date not in technical_sources.session_calendar(close, "NSE", events, 1)
            or technical_sources.verified_calendar_events(events).get(trading_date, {}).get("open_exchanges")):
        issues.append("Executable quotes are collected only during a verified regular cash-equity session.")
        return [], now
    candidates = {key: row for key, row in listings.items() if row.get("lotSize") and row.get("tickSize")}
    if not candidates:
        issues.append("No candidate has verified execution lot and tick information.")
        return [], now
    token = await ZerodhaCredentialRepository(db).get_plaintext_token(owner)
    if not token:
        issues.append("Kite broker connection unavailable for executable price verification.")
        return [], now
    try:
        raw = await service_for_user(owner, BROKER).get_quotes(token, sorted(candidates))
    except (KiteError, httpx.HTTPError, TimeoutError):
        issues.append("Kite executable quote read did not return a usable response.")
        return [], datetime.now(timezone.utc)
    now = datetime.now(timezone.utc)
    market_close = local.replace(hour=15, minute=30, second=0, microsecond=0)
    result = quote_rows(raw, candidates, now, market_close) if now < market_close else []
    if len(result) != len(candidates):
        issues.append(f"Live exchange ask, depth or trade time unavailable for {len(candidates) - len(result)} candidates.")
    return result, now


async def collect_inputs(
    db: AsyncSession, *, owner_id: int, username: str, cutoff: datetime, settings: dict,
) -> dict:
    """Freeze the screener universe, raw inputs and broker evidence at an owned run cutoff."""
    cutoff = utc(cutoff)
    issues = []
    portfolio, holdings = await portfolio_snapshot(db, owner_id, cutoff, issues)
    fresh = await import_revision(db, owner_id, cutoff, gpt_csv_output.SCOPE, issues)
    holdings_feed = await import_revision(db, owner_id, cutoff, gpt_csv_output.HOLDINGS_SCOPE, issues)
    if not fresh:
        issues.append("No verified fresh candidate publication. Only owned holdings can be shown.")
    listing_rows = {}
    holding_rows = []
    for row in holdings:
        key = f"{row.get('exchange', '')}:{row.get('tradingsymbol', '')}"
        valuation = kite_holding_values(row)
        quantity = valuation["quantity"]
        if quantity == 0:
            continue
        meta = identity(key, row.get("isin"), row.get("company_name"))
        if meta is None:
            portfolio["verified"] = False
            issues.append("A current holding has no exact NSE/BSE listing.")
            continue
        listing_rows[key] = meta
        stop = positive(settings.get("holdingStops", {}).get(key))
        price = positive(row.get("last_price"))
        risk = quantity * (price - stop) if positive(quantity) and price and stop and price > stop else None
        stop_status = ("Missing configured stop" if stop is None else "Missing verified holding price" if price is None
                       else "Stop breached" if price <= stop else "Stop below holding price")
        holding_rows.append((key, {"quantity": quantity, "marketValue": valuation["market_value"], "openRisk": risk,
                                  "stop": stop, "stopStatus": stop_status, "marketPrice": price, "strategy": None}))
    holding_keys = set(listing_rows)
    csv_rows = []
    seen_csv = {}
    candidates = fresh + [row for row in holdings_feed if row[0] in holding_keys]
    for key, meta, values, provenance in candidates:
        previous = listing_rows.get(key)
        if previous and previous["isin"] != meta["isin"]:
            issues.append(f"{key} has conflicting broker and publication security identities.")
            continue
        if previous is None and len(listing_rows) >= MAX_LISTINGS:
            continue
        listing_rows.setdefault(key, meta)
        key_at = (key, provenance["asOf"])
        if key_at in seen_csv and seen_csv[key_at] == values:
            continue
        seen_csv[key_at] = values
        csv_rows.append((key, values, provenance))
    if len(holding_keys) > MAX_LISTINGS:
        issues.append("Held universe exceeds the bounded Kite quote batch. Execution data omitted.")
    if len(set(row[0] for row in fresh) | holding_keys) > MAX_LISTINGS:
        issues.append("Daily candidate processing is bounded to 500 listings, with holdings retained first.")
    manifest = {"owner_id": owner_id, "market": MARKET, "as_of": cutoff.isoformat(),
                "stocks": [{"listing": key, "isin": row["isin"], "name": row["name"]}
                           for key, row in listing_rows.items()]}
    prior = await technical_history.prior_bars(db, manifest, listing_rows) if listing_rows else {}
    inherited_benchmark = await prior_benchmark(db, owner_id, cutoff) if listing_rows else None
    if inherited_benchmark:
        prior[BENCHMARK] = inherited_benchmark
    market_data, taxonomy = {}, ({}, set(), None)
    if listing_rows:
        try:
            market_data, taxonomy = await asyncio.gather(
                technical_sources.collect(manifest, username, {"prior_bars": prior}, sessions=SESSIONS, durable=True),
                industries(cutoff),
            )
        except (*technical_sources.ERRORS, TimeoutError):
            issues.append("Exchange history or adjustment evidence unavailable.")
    groups, constituents, classified_at = taxonomy
    if not groups:
        issues.append("NSE industry concentration reference unavailable.")
    issues.extend(market_data.get("notices", ()))
    calendars = market_data.get("calendars", {})
    ledgers = market_data.get("technical", {})
    records_by_listing = market_data.get("listings", {})
    benchmark_lineage = next((source for row in ledgers.values()
                              if (source := row.get("sources", {}).get("benchmark", {})).get("instrument")), {})
    nse_calendar = calendars.get("NSE", {})
    benchmark_records = records_by_listing.get(BENCHMARK, [])
    reference, benchmark = verified_bars(benchmark_records, nse_calendar, benchmark_lineage, cutoff)
    if len(reference) < MIN_SESSIONS:
        issues.append(f"Benchmark {BENCHMARK} lacks {MIN_SESSIONS} aligned, published exchange sessions.")
    signals, prices, technical_features = [], [], {}
    for key, meta in listing_rows.items():
        ledger = ledgers.get(key, {})
        stock_source = ledger.get("sources", {}).get("stock", {})
        same_security = meta["isin"] and stock_source.get("instrument") == meta["isin"]
        meta["tickSize"] = positive(stock_source.get("tick")) if same_security else None
        # The NSE normal-market lot is one dematerialised share. Require exact
        # ordinary EQ membership rather than assuming it for SME/BSE instruments.
        meta["lotSize"] = 1 if same_security and (key, meta["isin"]) in constituents else None
        meta["sector"] = groups.get(meta["isin"]) if same_security else None
        if meta["sector"]:
            meta["sectorSource"] = "NSE Nifty 500 published industry classification"
            meta["sectorObservedAt"] = classified_at
        calendar = calendars.get(meta["market"], {})
        stock, price_packet = verified_bars(records_by_listing.get(key, []), calendar, stock_source, cutoff)
        if not same_security or not price_packet:
            continue
        prices.append({**key_fields(key), **price_packet})
        signal, factors = signal_and_factors(stock, reference, meta["tickSize"])
        if signal is not None:
            signals.append({**key_fields(key), **signal, "verified": True,
                            "asOf": price_packet["asOf"], "source": "Swing Playbooks daily exchange-bar rules"})
            technical_features[key] = factors
    portfolio["holdings"] = [{**listing_rows[key], **row} for key, row in holding_rows]
    if any(row["openRisk"] is None for row in portfolio["holdings"]):
        issues.append("A current holding has a missing or breached protective stop, or an unusable valuation.")
    imported = [{**key_fields(key), **provenance, "values": combine_factors(values, technical_features.get(key, {}))}
                for key, values, provenance in csv_rows]
    if len(listing_rows) <= MAX_LISTINGS:
        quotes, execution_at = await execution_quotes(db, owner_id, listing_rows, market_data.get("calendar_events"), issues)
    else:
        quotes, execution_at = [], datetime.now(timezone.utc)
    market_session = next(reversed(nse_calendar), None)
    publications = {row[3]["uploadId"]: {field: row[3][field] for field in (
        "uploadId", "scope", "contentSha256", "publishedAt", "asOf", "metadataBasis",
    )} for row in fresh + holdings_feed}
    lineage = {
        "universe": "Owned Zerodha holdings and verified Screener.in candidate publication",
        "decisionSession": market_session, "listingsAttempted": len(listing_rows), "signalsProduced": len(signals),
        "publications": list(publications.values()), "freshRows": len(fresh), "holdingsFeedRows": len(holdings_feed),
        "rawInputColumns": len(csv_scorecard_schema.INPUTS),
        "exchangeBarListings": len(prices), "sourcePolicy": "Venue archive, exact ISIN, pre-cutoff vintage and corporate-action reconciliation",
        "benchmarkListing": BENCHMARK, "benchmarkSessions": len(reference),
        "benchmarkSource": benchmark.get("source") if benchmark else None,
        "benchmarkRawRecords": len(benchmark_records),
        "benchmarkRecordsKnownAtCutoff": sum(technical_sources.eligible_vintage(record, cutoff)
                                               for record in benchmark_records),
        "benchmarkIdentityVerified": bool(benchmark_lineage.get("instrument")),
        "benchmarkActionSource": benchmark_lineage.get("action_url"),
        "benchmarkInheritedSessions": len(inherited_benchmark["bars"]) if inherited_benchmark else 0,
        "benchmarkPriorPackets": inherited_benchmark["packetIds"] if inherited_benchmark else [],
        "industryClassifiedAt": classified_at, "classifiedListings": sum(bool(row["sector"]) for row in listing_rows.values()),
        "portfolioSnapshotId": portfolio.get("snapshotId"), "portfolioCapturedAt": portfolio.get("asOf"),
        "cashReceiptAt": (portfolio.get("cashEvidence") or {}).get("as_of"),
        "holdingsWithRisk": sum(row["openRisk"] is not None for row in portfolio["holdings"]),
        "executableQuotes": len(quotes), "quoteObservedAt": execution_at.isoformat(),
        "marketClosesAt": quotes[0]["marketClosesAt"] if quotes else None,
        "archive": [{"metric": metric, "value": value}
                    for metric, value in market_data.get("market_archive", {}).items()],
    }
    return {"marketScope": "zerodha-india", "cutoff": cutoff.isoformat(), "executionAsOf": execution_at.isoformat(),
            "benchmark": benchmark, "dailySession": market_session, "portfolio": portfolio,
            "settings": settings, "sourceIssues": list(dict.fromkeys(issues)), "universe": list(listing_rows.values()),
            "sourceLineage": lineage,
            "prices": prices, "signals": signals, "csvRecords": imported, "quotes": quotes, "evidence": []}
