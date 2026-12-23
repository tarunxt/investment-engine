"""Snapshot-bound dashboard history/action materialization, never on the HTTP read path."""
import asyncio
import json
import logging
from datetime import UTC, datetime
from time import monotonic

from sqlalchemy.exc import SQLAlchemyError

log = logging.getLogger(__name__)
DETAIL_FRESH_SECONDS = 300
DETAIL_TTL_SECONDS = 86400 * 2
FAILED_RETRY_SECONDS = 90


def details_key(key):
    return key + ":details:v1"


def registration_key(owner, market):
    return f"distributions:registered:{owner}:{market}"


def decode(raw):
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        if isinstance(value, dict):
            return value
    except (ValueError, TypeError):
        log.warning("Invalid dashboard distribution cache record")
    return {}


def details_fresh(details, now=None):
    try:
        timestamp = datetime.fromisoformat(details["updated_at"])
        age = ((now or datetime.now(UTC)) - timestamp).total_seconds()
    except (KeyError, ValueError, TypeError):
        return False
    return (
        0 <= age < DETAIL_FRESH_SECONDS
        and details.get("history_state") == "ready"
        and details.get("action_state") == "ready"
        and details.get("bfs_state") == "ready"
    )



def details_due(details, now=None):
    """Bound repeat SQL attempts when a section repeatedly times out."""
    if details_fresh(details, now):
        return False
    try:
        age = ((now or datetime.now(UTC)) - datetime.fromisoformat(details["updated_at"])).total_seconds()
        return age < 0 or age >= FAILED_RETRY_SECONDS
    except (KeyError, ValueError, TypeError):
        return True


async def materialize_details(cache, key, owner, market, snapshot, rows, facts, *, force=False):
    """Checkpoint SQL-derived information independently of slow market providers.

    The cached revision is immutable with respect to holdings. A failed section
    retains its last successful values and original receipt timestamp, but is
    explicitly marked unavailable. No historical action query is run by the GET.
    """
    from app.infrastructure.database.session import AsyncSessionLocal
    from .distributions import MODELS, market_history, fx_history_for, published_actions, bottom_fishing_actions

    previous = decode(await cache.get(details_key(key)))
    if not force and not details_due(previous):
        return previous
    result = dict(previous)
    sections = [
        ("history", ("history", "fx_history"), lambda db: _history(db, MODELS[market], owner, market, snapshot,
                                                                      market_history, fx_history_for)),
        ("action", ("actions",), lambda db: _actions(db, owner, market, rows, facts, published_actions)),
        ("bfs", ("bfs",), lambda db: _bfs(db, owner, market, rows, bottom_fishing_actions)),
    ]
    for section, fields, load in sections:
        started = monotonic()
        try:
            # Each section gets an independent short-lived session. A statement
            # failure/timeout cannot poison the next section's transaction.
            async with asyncio.timeout(12):
                async with AsyncSessionLocal() as db:
                    values = await load(db)
            result.update(values)
            result[section + "_state"] = "ready"
            result[section + "_updated_at"] = datetime.now(UTC).isoformat()
            log.info("Dashboard distribution %s %s materialized in %.0fms", market, section,
                     (monotonic() - started) * 1000)
        except (SQLAlchemyError, TimeoutError, ValueError, TypeError, OverflowError):
            log.exception("Dashboard distribution %s %s materialization failed after %.0fms", market, section,
                          (monotonic() - started) * 1000)
            result[section + "_state"] = "unavailable"
            for field in fields:
                result.setdefault(field, {} if field != "history" else [])
    result["updated_at"] = datetime.now(UTC).isoformat()
    await cache.set(details_key(key), json.dumps(result, allow_nan=False), ex=DETAIL_TTL_SECONDS)
    return result


async def _history(db, model, owner, market, snapshot, history, fx_history):
    return {
        "history": await history(db, model, owner, market == "india"),
        "fx_history": await fx_history(db, owner, snapshot.snapshot_date, market),
    }


async def _actions(db, owner, market, rows, facts, published):
    listings = [facts.get(row["listing"], {}).get("listing") or row["listing"] for row in rows]
    return {"actions": await published(db, owner, market, listings) if listings else {}}


async def _bfs(db, owner, market, rows, bottom_fishing):
    return {"bfs": await bottom_fishing(db, owner) if market == "india" and rows else {}}
