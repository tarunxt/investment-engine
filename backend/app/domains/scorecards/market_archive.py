"""Point-in-time lookup and ingestion for normalized public daily evidence."""
import asyncio
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import logging
import math
import re
from urllib.parse import parse_qs, unquote, urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError

from app.domains.dashboard.distribution_reference import us_ticker
from app.infrastructure.database.session import AsyncSessionLocal
from .market_archive_models import MarketActionWindow, MarketDailyBar, MarketInstrumentIdentity

log = logging.getLogger(__name__)
US_BENCHMARK = "NYSEARCA:SPY"
INDIA_MASTER = "https://assets.upstox.com/market-quote/instruments/exchange/complete.json.gz"
INDIA_EQUITY_SERIES = frozenset({"EQ", "BE", "BZ", "SM", "ST", "SZ"})
OHLCV = ("open", "high", "low", "close", "volume")
US_MIC = {"NASDAQ": "XNAS", "NYSE": "XNYS", "NYSEARCA": "ARCX", "NYSEAMERICAN": "XASE"}
US_FEEDS = {("provider-split-adjusted", "yahoo-venue-chart"), ("nasdaq-continuous", "nasdaq-history")}


def timestamp(value):
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(value)
        return stamp.astimezone(timezone.utc) if stamp.utcoffset() is not None else None
    except (ValueError, TypeError, OverflowError):
        return None


def utc_stamp(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def identity_matches(market, listing, identity):
    if not isinstance(listing, str) or not isinstance(identity, str) or len(listing) > 80 or len(identity) > 512:
        return False
    venue, _, symbol = listing.partition(":")
    if not symbol:
        return False
    if market == "india":
        return venue in {"NSE", "BSE"} and bool(re.fullmatch(r"IN[A-Z0-9]{9}[0-9]", identity))
    if market != "us" or venue not in US_MIC:
        return False
    if identity == US_BENCHMARK == listing:
        return True
    if not identity.startswith("us:"):
        return False
    try:
        parts = json.loads(identity[3:])
        if not isinstance(parts, list):
            return False
        security, mic, share_class = parts
        return (mic == US_MIC[venue] and isinstance(security, str) and bool(security.strip())
                and isinstance(share_class, str) and bool(share_class.strip()))
    except (TypeError, ValueError):
        return False


def india_bar_url(venue, day):
    stamp = day.replace("-", "")
    if venue == "NSE":
        return f"https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{stamp}_F_0000.csv.zip"
    return f"https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{stamp}_F_0000.CSV.ZIP"


def bse_bar_csv_url(day):
    return india_bar_url("BSE", day).removesuffix(".ZIP")


def india_bar_sources(venue, day):
    archive = india_bar_url(venue, day)
    if venue == "NSE":
        return archive.replace("nsearchives.nseindia.com", "archives.nseindia.com"), archive
    return (archive, bse_bar_csv_url(day)) if venue == "BSE" else (archive,)


def us_source(listing, source, basis, feed):
    if not all(isinstance(value, str) for value in (source, basis, feed)) or len(source) > 2048 or (basis, feed) not in US_FEEDS:
        return False
    try:
        url = urlsplit(source)
        if url.scheme != "https" or url.netloc != url.hostname or url.fragment:
            return False
        _, symbol = listing.split(":", 1)
        path = unquote(url.path)
        query = set(parse_qs(url.query, keep_blank_values=True))
        if feed == "yahoo-venue-chart":
            return (url.hostname in {"query1.finance.yahoo.com", "query2.finance.yahoo.com"}
                    and path == f"/v8/finance/chart/{us_ticker(symbol)}"
                    and query <= {"period1", "period2", "interval", "events"})
        return (url.hostname == "api.nasdaq.com" and path == f"/api/quote/{symbol}/historical"
                and query <= {"assetclass", "fromdate", "todate", "limit"})
    except ValueError:
        return False


def version(fields):
    payload = json.dumps(fields, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)
    return sha256(payload.encode()).hexdigest()


def normalized_bar(market, listing, identity, day, row):
    if not identity_matches(market, listing, identity) or not isinstance(row, dict) or row.get("kind") != "daily_bar":
        return None
    venue = listing.partition(":")[0]
    source, basis = row.get("url"), row.get("basis")
    if market == "india":
        if basis != "venue-raw" or row.get("isin") != identity or source not in india_bar_sources(venue, day):
            return None
        feed = f"{venue.lower()}-bhavcopy"
    else:
        feed = row.get("feed")
        if row.get("listing") != listing or row.get("security_identity") != identity or not us_source(listing, source, basis, feed):
            return None
    try:
        session = date.fromisoformat(day)
        close = timestamp(row["as_of"])
        received = timestamp(row["received_at"])
        if (not close or not received or received < close or session.isoformat() != day
                or not row["as_of"].startswith(day + "T")):
            return None
        # A published file timestamp can be reused on a corrected exchange bar.
        # Keep it as provenance and use the actual receipt for archive eligibility.
        published = timestamp(row.get("published_at")) if market == "india" else None
        if published and not close <= published <= received:
            published = None
        if any(isinstance(row[field], bool) for field in OHLCV[:4]):
            return None
        prices = tuple(float(row[field]) for field in OHLCV[:4])
        op, hi, lo, cl = prices
        if not all(math.isfinite(value) for value in prices) or not 0 < lo <= min(op, cl) <= max(op, cl) <= hi:
            return None
        volume = row["volume"]
        if volume is not None and (type(volume) is not int or not 0 <= volume < 2**63):
            return None
        if market == "us" and volume is None:
            return None
    except (KeyError, ValueError, TypeError, OverflowError):
        return None
    return {
        "version": version([market, listing, identity, day, row["as_of"], received.isoformat(),
                            published.isoformat() if published else None, source, basis, feed, prices, volume]),
        "market": market, "listing": listing, "security_identity": identity, "session": session,
        "close_at": close, "received_at": received, "published_at": published, "known_at": received, "source": source,
        "basis": basis, "feed": feed, **dict(zip(OHLCV, (*prices, volume))),
    }


async def _write(db, model, values):
    if not values:
        return 0
    dialect = db.get_bind().dialect.name
    build = {"postgresql": pg_insert, "sqlite": sqlite_insert}[dialect]
    inserted = 0
    # PostgreSQL's larger batch reduces round trips while remaining well below
    # the asyncpg bind-parameter limit for every archive model.
    batch_size = 500 if dialect == "postgresql" else 200
    for start in range(0, len(values), batch_size):
        statement = build(model.__table__).values(values[start:start + batch_size]).on_conflict_do_nothing(index_elements=["version"])
        result = await db.execute(statement)
        inserted += max(0, result.rowcount or 0)
    return inserted


async def store_bars(db, market, identities, histories):
    """Append verified public candle versions; caller owns the transaction."""
    values = []
    for listing, history in histories.items():
        if listing in identities:
            for day, row in history.items():
                if item := normalized_bar(market, listing, identities[listing], day, row):
                    values.append(item)
    return await _write(db, MarketDailyBar, values)


async def store_india_identities(db, listings, master, observed_at):
    observed = timestamp(observed_at)
    if not observed:
        return 0
    nse_isins = {entry["isin"] for key, entry in master.items() if key.startswith("NSE:")}
    values = []
    for key in listings & master.keys():
        metadata = master[key]
        identity = metadata.get("isin")
        if not identity_matches("india", key, identity):
            continue
        details = {field: value for field in ("series", "name", "listed_on", "exchange_token")
                   if type(value := metadata.get(field)) in (str, int)}
        tick = metadata.get("tick")
        if type(tick) in (int, float) and math.isfinite(tick) and tick > 0:
            details["tick"] = tick
        details["nse_listed"] = identity in nse_isins
        values.append({
            "version": version([key, identity, details, observed.isoformat()]),
            "listing": key, "security_identity": identity,
            "observed_at": observed, "source": INDIA_MASTER, "details": details,
        })
    return await _write(db, MarketInstrumentIdentity, values)


async def read_india_identities(db, listings, known_at, max_age_seconds):
    """Fallback to the same plausible master freshness as the live in-memory cache."""
    known = timestamp(known_at)
    if not listings or not known:
        return {}
    table = MarketInstrumentIdentity.__table__
    column = table.c
    available = await db.execute(select(table).where(
        column.listing.in_(list(listings)), column.source == INDIA_MASTER,
        column.observed_at.between(known - timedelta(seconds=max_age_seconds), known),
    ).order_by(column.observed_at.desc(), column.version))
    result = {}
    for row in available:
        if identity_matches("india", row.listing, row.security_identity):
            result.setdefault(row.listing, {**row.details, "isin": row.security_identity,
                                           "observed_at": utc_stamp(row.observed_at).isoformat()})
    return result


def restored_bar(row, close, *, include_feed=False):
    result = {"kind": "daily_bar", "as_of": close, "url": row.source, "basis": row.basis,
              "received_at": utc_stamp(row.received_at).isoformat(),
              **{field: getattr(row, field) for field in OHLCV}}
    if row.market == "india":
        result["isin"] = row.security_identity
        if include_feed:
            result["feed"] = row.feed
        result["published_at"] = utc_stamp(row.published_at).isoformat() if row.published_at else None
    else:
        result.update(listing=row.listing, security_identity=row.security_identity, feed=row.feed)
    return result


async def read_bars(db, market, identities, schedule, known_at, *, include_feed=False):
    """Return the latest knowable version per exact listing and completed session."""
    exact = [(key, identity) for key, identity in identities.items() if identity_matches(market, key, identity)]
    known = timestamp(known_at)
    if not exact or not schedule or not known:
        return {}
    closes = {date.fromisoformat(day): (close, stamp) for day, close in schedule.items() if (stamp := timestamp(close))}
    if not closes:
        return {}
    result = {}
    table = MarketDailyBar.__table__
    bar = table.c
    for start in range(0, len(exact), 100):
        condition = and_(bar.market == market, tuple_(bar.listing, bar.security_identity).in_(exact[start:start + 100]),
                         bar.session.between(min(closes), max(closes)), bar.known_at <= known,
                         bar.close_at.in_([value[1] for value in closes.values()]))
        vintage = (bar.known_at.desc(), bar.received_at.desc(), bar.version)
        if db.get_bind().dialect.name == "postgresql":
            # DISTINCT ON can use the listing/session archive index and avoids a
            # window rank for every historical revision. Keep the exact tie-break.
            query = select(table).where(condition).distinct(bar.listing, bar.session).order_by(
                bar.listing, bar.session, *vintage)
        else:
            ranked = select(table, func.row_number().over(
                partition_by=(bar.listing, bar.session), order_by=vintage,
            ).label("vintage_rank")).where(condition).subquery()
            query = select(ranked).where(ranked.c.vintage_rank == 1)
        for row in await db.execute(query):
            effective = closes.get(row.session)
            if effective and effective[1] == utc_stamp(row.close_at):
                restored = restored_bar(row, effective[0], include_feed=include_feed)
                result.setdefault(row.listing, {}).setdefault(row.session.isoformat(), restored)
    return result


async def read_us_coherent_captures(db, identities, schedule, known_at, *, capture_limit=3):
    """Read a bounded set of broad adjusted captures, never stitch their days.

    A newest-per-session read can mix a recent short chart refresh with an
    older, fully observed historical pull. Rank by distinct session coverage
    first, then receipt time, and retain only a few independent vintages per
    listing. The caller still validates every required session and prefers
    the newest *complete* eligible capture for its exact outcome window.
    """
    exact = [(key, identity) for key, identity in identities.items() if identity_matches("us", key, identity)]
    known = timestamp(known_at)
    closes = {date.fromisoformat(day): (close, stamp) for day, close in schedule.items() if (stamp := timestamp(close))}
    if not exact or not closes or not known or type(capture_limit) is not int or not 1 <= capture_limit <= 4:
        return {}
    table = MarketDailyBar.__table__
    bar = table.c
    result = {}
    for start in range(0, len(exact), 50):
        condition = and_(bar.market == "us", tuple_(bar.listing, bar.security_identity).in_(exact[start:start + 50]),
                         bar.session.between(min(closes), max(closes)), bar.known_at <= known,
                         bar.close_at.in_([value[1] for value in closes.values()]),
                         bar.basis == "provider-split-adjusted", bar.feed == "yahoo-venue-chart", bar.volume > 0)
        # Reuse one filtered CTE rather than the same expanding bind in
        # multiple SELECTs (which SQLAlchemy cannot compile on SQLite).
        eligible = select(table).where(condition).cte("eligible_us_bars")
        candidate = eligible.c
        captures = select(candidate.listing, candidate.security_identity, candidate.received_at,
                          func.count(func.distinct(candidate.session)).label("coverage")).group_by(
                              candidate.listing, candidate.security_identity, candidate.received_at).subquery()
        ranked = select(captures, func.row_number().over(
            partition_by=(captures.c.listing, captures.c.security_identity),
            order_by=(captures.c.coverage.desc(), captures.c.received_at.desc()),
        ).label("capture_rank")).subquery()
        selected = select(ranked).where(ranked.c.capture_rank <= capture_limit).subquery()
        rows = await db.execute(select(eligible).join(selected, and_(candidate.listing == selected.c.listing,
            candidate.security_identity == selected.c.security_identity,
            candidate.received_at == selected.c.received_at)).order_by(
                candidate.listing, candidate.received_at.desc(), candidate.session, candidate.version))
        for row in rows:
            expected = closes.get(row.session)
            if not expected or expected[1] != utc_stamp(row.close_at):
                continue
            history = result.setdefault(row.listing, {}).setdefault(utc_stamp(row.received_at), {})
            day = row.session.isoformat()
            restored = restored_bar(row, expected[0])
            if day in history and history[day] != restored:
                # Two different observations with one capture timestamp are
                # ambiguous. The complete-window validator must reject it.
                history[day] = None
            elif day not in history:
                history[day] = restored
    return {listing: [history for _, history in sorted(captures.items(), reverse=True)]
            for listing, captures in result.items()}


def nse_action_url(start, end):
    return ("https://www.nseindia.in/api/corporates-corporateActions?index=equities"
            f"&from_date={start:%d-%m-%Y}&to_date={end:%d-%m-%Y}")


def verified_action_source(url, start, end):
    if not isinstance(url, str) or len(url) > 2048:
        return False
    try:
        source = urlsplit(url)
        return (source.scheme == "https" and source.netloc in {"www.nseindia.com", "www.nseindia.in"} and not source.fragment
                and source.path == "/api/corporates-corporateActions"
                and parse_qs(source.query, keep_blank_values=True) == {
                    "index": ["equities"], "from_date": [start.strftime("%d-%m-%Y")],
                    "to_date": [end.strftime("%d-%m-%Y")]})
    except ValueError:
        return False


async def store_action_windows(db, identities, start_day, end_day, actions, source, observed_at):
    """Persist a verified public NSE market-wide result, including empty per-ISIN windows."""
    start, end = date.fromisoformat(start_day), date.fromisoformat(end_day)
    observed = timestamp(observed_at)
    if (not observed or start > end or end > observed.astimezone(ZoneInfo("Asia/Kolkata")).date()
            or not verified_action_source(source, start, end)):
        return 0
    exact = {identity for key, identity in identities.items() if identity_matches("india", key, identity)}
    values = []
    for identity in exact & actions.keys():
        events = sorted((event for event in actions[identity] if start_day <= event["date"] <= end_day),
                        key=lambda event: (event["date"], event["kind"]))
        values.append({
            "version": version([identity, start_day, end_day, events, source, observed.isoformat()]),
            "security_identity": identity, "start_day": start, "end_day": end, "observed_at": observed,
            "source": source, "actions": events,
        })
    return await _write(db, MarketActionWindow, values)


def combine_action_receipts(receipts, start, end, *, missing=None):
    """Use the latest verified receipt for each day and require uninterrupted coverage."""
    remaining = {(start + timedelta(days=offset)).isoformat() for offset in range((end - start).days + 1)}
    actions, sources = [], {}
    for row in receipts:
        first, last = row.start_day.isoformat(), row.end_day.isoformat()
        covered = {day for day in remaining if first <= day <= last}
        if not covered:
            continue
        sources.setdefault(row.source, utc_stamp(row.observed_at).isoformat())
        actions.extend(event for event in row.actions if event["date"] in covered)
        remaining.difference_update(covered)
        if not remaining:
            return {"actions": sorted(actions, key=lambda event: (event["date"], event["kind"])),
                    "url": next(iter(sources)), "observed_at": max(sources.values()), "sources": list(sources)}
    if missing is not None:
        missing.update(remaining)
    return None


async def read_action_windows(db, identities, windows, known_at, *, combine=False, missing_days=None):
    known = timestamp(known_at)
    requested = {key: (identity, date.fromisoformat(windows[key][0]), date.fromisoformat(windows[key][1]))
                 for key, identity in identities.items()
                 if key in windows and identity_matches("india", key, identity)}
    if not requested or not known:
        return {}
    table = MarketActionWindow.__table__
    window = table.c
    exact = list({identity for identity, _, _ in requested.values()})
    lower = min((start if combine else end) for _, start, end in requested.values())
    upper = max((end if combine else start) for _, start, end in requested.values())
    observed = {}
    for start in range(0, len(exact), 200):
        query = select(table).where(
            window.security_identity.in_(exact[start:start + 200]), window.observed_at <= known,
            window.start_day <= upper, window.end_day >= lower,
        ).order_by(window.observed_at.desc(), window.version)
        for row in await db.execute(query):
            observed.setdefault(row.security_identity, []).append(row)
    result = {}
    for key, (identity, start, end) in requested.items():
        receipts = [row for row in observed.get(identity, ()) if verified_action_source(row.source, row.start_day, row.end_day)]
        if combine:
            missing = set() if missing_days is not None else None
            if assembled := combine_action_receipts(receipts, start, end, missing=missing):
                result[key] = assembled
            elif missing:
                missing_days[key] = missing
            continue
        for row in receipts:
            if row.start_day <= start <= end <= row.end_day:
                result[key] = {"actions": [event for event in row.actions if start.isoformat() <= event["date"] <= end.isoformat()],
                               "url": row.source, "observed_at": utc_stamp(row.observed_at).isoformat()}
                break
    return result


async def read_cached(reader, *args, timeout=2):
    try:
        async with asyncio.timeout(timeout), AsyncSessionLocal() as db:
            return await reader(db, *args)
    except (SQLAlchemyError, OSError, TimeoutError, ValueError, TypeError, KeyError, OverflowError):
        log.warning("Public market evidence archive read unavailable", exc_info=True)
        return {}


async def write_cached(writer, *args, timeout=4):
    try:
        async with asyncio.timeout(timeout), AsyncSessionLocal.begin() as db:
            return await writer(db, *args)
    except (SQLAlchemyError, OSError, TimeoutError, ValueError, TypeError, KeyError, OverflowError):
        log.warning("Public market evidence archive write unavailable", exc_info=True)
        return 0

