"""Bounded coherent captures anchored to the required protection ending window."""
from datetime import date

from sqlalchemy import and_, exists, func, select, tuple_

from . import market_archive
from .market_archive_models import MarketDailyBar

CAPTURE_POLICY = "protective-history-capture-v1"


async def witnessed_captures(db, identities, schedule, cutoff, known_at, witnesses):
    """Later research only, with an exact archived validator receipt per bar.

    The trusted collector validates exact venue/currency and rejects any
    provider split after the frozen cutoff before issuing these witnesses.
    Never infer a witness from a later bar's presence in the shared archive.
    """
    result = {}
    for witness in witnesses:
        listing, identity = witness.get("listing"), witness.get("identity")
        received = market_archive.timestamp(witness.get("received_at"))
        versions = witness.get("versions", [])
        if (identities.get(listing) != identity or witness.get("validator") != "us_market.chart_records/v1"
                or market_archive.timestamp(witness.get("input_cutoff")) != market_archive.timestamp(cutoff)
                or not received or not market_archive.timestamp(cutoff) < received <= market_archive.timestamp(known_at)
                or not 60 <= len(versions) <= 80 or len(set(versions)) != len(versions)):
            continue
        column = MarketDailyBar.__table__.c
        records = (await db.execute(select(MarketDailyBar.__table__).where(
            column.version.in_(versions), column.market == "us", column.listing == listing,
            column.security_identity == identity, column.received_at == received,
            column.basis == "provider-split-adjusted", column.feed == "yahoo-venue-chart",
            column.known_at <= market_archive.timestamp(known_at),
        ))).all()
        if {row.version for row in records} != set(versions):
            continue
        history = {}
        for row in records:
            day = row.session.isoformat()
            if day not in schedule or market_archive.utc_stamp(row.close_at) != market_archive.timestamp(schedule[day]):
                break
            restored = market_archive.restored_bar(row, schedule[day])
            if day in history:
                history[day] = None
            else:
                history[day] = restored
        else:
            result.setdefault(listing, []).append(history)
    return result


async def read_captures(db, identities, schedule, known_at):
    """Read at most four exact captures having both 60-session endpoints.

    Rank by recency only AFTER requiring the final and 60th-prior session.
    Broad older captures without the final close must not crowd out a valid
    newer suffix. Query the two indexed endpoint dates first, avoiding a scan
    and rank of every historical vintage in the full 80-session range.
    The caller still requires every intermediate session and valid OHLCV.
    """
    known = market_archive.timestamp(known_at)
    exact = [(key,value) for key,value in identities.items()
             if market_archive.identity_matches("us",key,value)]
    if not exact or len(schedule) < 60 or not known:
        return {}
    days = list(schedule)
    first, last = map(date.fromisoformat, (days[-60], days[-1]))
    table = MarketDailyBar.__table__
    end, start = table.alias("protective_end"), table.alias("protective_start")
    finishes, begins = end.c, start.c
    anchor = exists(select(begins.version).where(
        begins.market == "us", begins.listing == finishes.listing,
        begins.security_identity == finishes.security_identity,
        begins.received_at == finishes.received_at, begins.session == first,
        begins.close_at == market_archive.timestamp(schedule[days[-60]]),
        begins.known_at <= known, begins.basis == "provider-split-adjusted",
        begins.feed == "yahoo-venue-chart", begins.volume > 0,
    ))
    eligible = select(finishes.listing, finishes.security_identity, finishes.received_at).where(
        finishes.market == "us", tuple_(finishes.listing, finishes.security_identity).in_(exact),
        finishes.session == last, finishes.close_at == market_archive.timestamp(schedule[days[-1]]),
        finishes.known_at <= known, finishes.received_at <= known,
        finishes.basis == "provider-split-adjusted", finishes.feed == "yahoo-venue-chart",
        finishes.volume > 0, anchor,
    ).distinct().subquery()
    ranked = select(eligible,func.row_number().over(
        partition_by=(eligible.c.listing,eligible.c.security_identity),
        order_by=eligible.c.received_at.desc()).label("position")).subquery()
    candidates = (await db.execute(select(ranked).where(ranked.c.position <= 4))).all()
    if not candidates:
        return {}
    captures = [(row.listing,row.security_identity,row.received_at) for row in candidates]
    column = table.c
    records = await db.execute(select(table).where(
        column.market == "us", tuple_(column.listing,column.security_identity,column.received_at).in_(captures),
        column.session.between(date.fromisoformat(days[0]),last), column.known_at <= known,
        column.basis == "provider-split-adjusted", column.feed == "yahoo-venue-chart",
    ).order_by(column.listing,column.received_at.desc(),column.session,column.version))
    result = {}
    for row in records:
        day = row.session.isoformat()
        if day not in schedule or market_archive.utc_stamp(row.close_at) != market_archive.timestamp(schedule[day]):
            continue
        capture = result.setdefault(row.listing,{}).setdefault(row.received_at,{})
        restored = market_archive.restored_bar(row,schedule[day])
        if day in capture and capture[day] != restored:
            capture[day] = None  # Conflicting duplicate never silently wins.
        elif day not in capture:
            capture[day] = restored
    return {key:[history for _,history in sorted(versions.items(),reverse=True)]
            for key,versions in result.items()}
