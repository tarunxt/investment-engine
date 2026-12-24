"""Read and create owner-scoped risk-monitor snapshots without touching orders."""

import asyncio
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
import logging

import httpx
from sqlalchemy import select

from app.core.config import settings
from app.core.recovery import TRANSPORT_PREFIX, recovery_mode
from app.domains.indmoney_us.alpaca_quotes import read_verified_listings
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.scorecards import market_archive as archive, technical_sources, us_market
from app.domains.scorecards.threat_sources import holiday_rows
from app.domains.scorecards.universe import add_us_holding_directory
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from app.domains.zerodha.upstox_quote_guard import redis_client

from .risk_evidence import INDIAN_NOTICE_HOSTS, event_from_notice, market_notices, read_held_reviews, snapshot_holdings_with_gaps
from .risk_models import PortfolioRiskSnapshot
from .risk_policy import POLICY, candidate_risk_windows, check_due

log = logging.getLogger(__name__)
CAPTURE_MODELS = {"india": ZerodhaPortfolioSnapshot, "us": IndMoneyUsPortfolioSnapshot}
RECOVERY_ACCOUNT_LIMIT = 4
RECOVERY_ADMISSION_KEY = TRANSPORT_PREFIX + "portfolio-risk-window"


def capture_key(snapshot, market):
    return str(snapshot.id if market == "us" else snapshot.snapshot_date)


async def latest_risk(db, owner, market, key, captured_at):
    """Bind results to the exact selected snapshot. Return both windows independently."""
    stmt = select(PortfolioRiskSnapshot).where(
        PortfolioRiskSnapshot.user_id == owner, PortfolioRiskSnapshot.market == market,
        PortfolioRiskSnapshot.capture_key == key, PortfolioRiskSnapshot.captured_at == captured_at,
    ).order_by(PortfolioRiskSnapshot.cutoff.desc(), PortfolioRiskSnapshot.version).limit(5)
    records = (await db.scalars(stmt)).all()
    preopen = next((item for item in records if item.kind == "preopen"), None)
    recent = records[0] if records else None

    def response(record, key):
        if record is None:
            return None
        return {
            "cutoff": archive.utc_stamp(record.cutoff), "version": record.version, "session_date": record.session_date,
            "rows": record.payload[key], "coverage": record.payload["coverage"][key],
        }

    return {"overnight": response(preopen, "overnight"), "held": response(recent, "held")}


def eligible_captures(check, *, contained=False):
    model = CAPTURE_MODELS[check.market]
    # Use captures actually received by this account by the cutoff. The local
    # date displayed by a broker is not proof of receipt or lot ownership.
    at = check.scheduled
    naive = at.astimezone(UTC).replace(tzinfo=None)
    query = (select(model).where(
        model.captured_at.between(at - timedelta(days=8), at), model.created_at <= naive, model.updated_at <= naive,
    ).order_by(model.user_id, model.captured_at.desc(), model.id.desc()).distinct(model.user_id))
    if not contained:
        return query
    seen = select(PortfolioRiskSnapshot.version).where(
        PortfolioRiskSnapshot.user_id == model.user_id, PortfolioRiskSnapshot.market == check.market,
        PortfolioRiskSnapshot.session_date == at.date(), PortfolioRiskSnapshot.slot == check.slot,
    )
    if check.market == "us":
        query = query.where(model.parse_status == "parsed")
    return query.where(~seen.exists()).limit(RECOVERY_ACCOUNT_LIMIT)


def valid_capture(snapshot, market):
    rows = snapshot.holdings
    if not isinstance(rows, list) or len(rows) != snapshot.holdings_count:
        return False
    if market == "india":
        return True
    return snapshot.parse_status == "parsed" and snapshot.reported_holdings_count in (None, len(rows))


async def capture_risk(db, snapshot, check, cutoff, holidays):
    market, owner = check.market, snapshot.user_id
    if not valid_capture(snapshot, market):
        return False
    scope = (owner, market, check.scheduled.date(), check.slot)
    seen = (await db.scalar(select(PortfolioRiskSnapshot.version).where(
        PortfolioRiskSnapshot.user_id == owner, PortfolioRiskSnapshot.market == market,
        PortfolioRiskSnapshot.session_date == scope[2], PortfolioRiskSnapshot.slot == scope[3],
    )))
    if seen:
        return False
    directory = None
    if market == "us":
        directory = read_verified_listings(owner)["listings"]
        try:
            await asyncio.wait_for(add_us_holding_directory(owner, [raw for raw in snapshot.holdings if isinstance(raw, dict)], directory, cutoff), 5)
        except (TimeoutError, OSError, RuntimeError, ValueError, httpx.HTTPError):
            log.warning("Owner's portfolio risk listing directory unavailable", exc_info=True)
    holdings, gaps = snapshot_holdings_with_gaps(snapshot, market, directory)
    reviews = await read_held_reviews(db, market, holdings, cutoff, holidays) if settings.portfolio_held_risk_enabled else []
    if settings.portfolio_held_risk_enabled:
        reviews.extend(gaps)
    events, coverage, source_records = [], set(), {}
    if check.kind == "preopen" and settings.portfolio_overnight_risk_enabled:
        try:
            notices, coverage = await asyncio.wait_for(market_notices(market, holdings, cutoff), 20)
        except TimeoutError:
            log.warning("Portfolio risk public news timed out for %s", market)
            notices = []
        # A delayed queue or feed response must not turn an after-open document
        # into pre-open knowledge. Retain an explicit unavailable result.
        completed = datetime.now(UTC)
        if completed < check.open_at:
            if market == "us":
                schedule = us_market.sessions(cutoff, 1)
                previous = {venue: schedule for venue in ("NASDAQ", "NYSE", "NYSEARCA", "NYSEAMERICAN")}
                hosts = {"www.sec.gov"}
            else:
                previous = {venue: technical_sources.session_calendar(cutoff, venue, holidays, 1)
                            for venue in ("NSE", "BSE")}
                hosts = INDIAN_NOTICE_HOSTS
            for listing, notice, received in notices:
                schedule = previous.get(listing.split(":", 1)[0]) or {}
                after = archive.timestamp(next(reversed(schedule.values()), None))
                if after and (event := event_from_notice(listing, notice, after, received, completed, hosts=hosts)):
                    execution = check.open_at
                    if market == "india":
                        venue = listing.split(":", 1)[0]
                        day = check.scheduled.date().isoformat()
                        venue_closes = technical_sources.session_calendar(
                            check.close_at.replace(hour=23, minute=59), venue, holidays, 1,
                        )
                        override = technical_sources.verified_calendar_events(holidays).get(day, {})
                        if day not in venue_closes or any(
                            row["exchange"] == venue for row in override.get("open_exchanges", ())
                        ):
                            execution = None
                    event["earliest_execution_at"] = execution.isoformat() if execution else None
                    source_records[(listing, event["source_url"])] = event
            events = sorted(source_records.values(), key=lambda row: (row["listing"], row["published_at"]))
        else:
            coverage.clear()
        cutoff = min(completed, check.open_at - timedelta(microseconds=1))
    payload = {
        "policy": POLICY, "holdings": [asdict(item) for item in holdings],
        "overnight": events, "held": reviews,
        "coverage": {
            "overnight": {"checked": len(coverage), "holdings": snapshot.holdings_count, "gaps": gaps},
            "held": {"checked": sum(row["status"] != "Unverified" for row in reviews), "holdings": snapshot.holdings_count, "gaps": gaps},
        },
    }
    values = {
        "version": archive.version([list(map(str, scope)), cutoff.isoformat(), payload]), "user_id": owner,
        "market": market, "capture_key": capture_key(snapshot, market), "captured_at": snapshot.captured_at,
        "cutoff": cutoff, "session_date": scope[2], "slot": scope[3], "kind": check.kind, "payload": payload,
    }
    # Another worker can finish the same window. Preserve its original stored
    # evidence rather than replace the decision with data that arrived later.
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    insert = {"postgresql": pg_insert, "sqlite": sqlite_insert}[db.get_bind().dialect.name]
    result = await db.execute(insert(PortfolioRiskSnapshot).values(values).on_conflict_do_nothing(
        index_elements=["user_id", "market", "session_date", "slot"],
    ))
    await db.commit()
    return bool(result.rowcount)


async def scheduled_inputs(now):
    from app.domains.scorecards.research import INDIA

    india = now.astimezone(INDIA)
    # Avoid calling the Indian calendar provider throughout the day.
    if (india.hour == 8 and india.minute >= 55) or 16 <= india.hour <= 20 and india.minute < 10:
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
            async with asyncio.timeout(8):
                holidays = await holiday_rows(client, now)
    else:
        holidays = []
    return [(check, holidays if market == "india" else [])
            for market in CAPTURE_MODELS if (check := check_due(market, now, holidays))]


async def run_scheduled():
    import app.models  # noqa: F401
    from app.infrastructure.database.session import AsyncSessionLocal, async_engine

    if not (settings.portfolio_overnight_risk_enabled or settings.portfolio_held_risk_enabled):
        return 0
    count = 0
    try:
        now = datetime.now(UTC)
        contained = recovery_mode()
        if contained:
            if not candidate_risk_windows(now):
                return 0
            # Reserve before the calendar or any issuer request. This spans
            # the worker time limit and survives interrupted workers.
            async with redis_client() as cache:
                if not await cache.set(RECOVERY_ADMISSION_KEY, "1", nx=True, ex=85):
                    return 0
        for check, holidays in await scheduled_inputs(now):
            if check.kind == "close" and not settings.portfolio_held_risk_enabled:
                continue
            key = f"portfolio-risk:v1:{check.market}:{check.scheduled.isoformat()}"
            async with redis_client() as cache:
                if not await cache.set(key, "1", nx=True, ex=80):
                    continue
            # The checked holdings must already have been in the saved
            # portfolio when the scheduled decision window opened.
            async with AsyncSessionLocal() as db:
                captures = (await db.scalars(eligible_captures(check, contained=contained))).all()
            # Separate sessions let public evidence fan out across a small
            # batch without mixing SQLAlchemy transactions or account data.
            gate = asyncio.Semaphore(4)
            async def examine(snapshot):
                async with gate:
                    at = datetime.now(UTC)
                    if check.open_at and at >= check.open_at:
                        return False
                    try:
                        async with AsyncSessionLocal() as db:
                            return await capture_risk(db, snapshot, check, at, holidays)
                    except Exception:
                        log.exception("Portfolio risk check failed for %s snapshot %s", check.market, snapshot.id)
                        return False
            count += sum(await asyncio.gather(*(examine(snapshot) for snapshot in captures)))
        return count
    finally:
        await async_engine.dispose()
