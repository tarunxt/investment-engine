"""Recover exact benchmark candles carried by older owned Technical packets."""

from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import select

from app.domains.scorecards import market_archive, storage, technical_sources
from app.domains.scorecards.technical_v3 import BENCHMARK, normalise

PACKET_LIMIT = 12
LOOKBACK_DAYS = 7


def _action_source(source):
    url, instrument = source.get("action_url"), source.get("instrument")
    if not isinstance(url, str) or not isinstance(source.get("actions"), list):
        return False
    if url == f"https://api.upstox.com/v2/fundamentals/{instrument}/corporate-actions":
        return True
    try:
        query = parse_qs(urlsplit(url).query)
        start = datetime.strptime(query["from_date"][0], "%d-%m-%Y").date()
        end = datetime.strptime(query["to_date"][0], "%d-%m-%Y").date()
    except (KeyError, ValueError, IndexError):
        return False
    return start <= end and market_archive.verified_action_source(url, start, end)


def _benchmark_source(ledgers):
    sources = []
    for key, ledger in (ledgers or {}).items():
        if not isinstance(ledger, dict) or ledger.get("coverage") != "Complete":
            continue
        source = ledger.get("sources", {}).get("stock" if key == BENCHMARK else "benchmark", {})
        if (
            source.get("master") == market_archive.INDIA_MASTER
            and source.get("calendar") == technical_sources.HOLIDAYS
            and market_archive.identity_matches("india", BENCHMARK, source.get("instrument"))
            and _action_source(source)
        ):
            sources.append(source)
    if not sources or any(source != sources[0] for source in sources):
        return None
    return sources[0]


async def prior_benchmark(db, owner_id, cutoff):
    """Read immutable, venue-verified benchmark observations for this account only."""

    stage, workflow = storage.Stage, storage.Workflow
    document = stage.summary_json["research"]
    upper = cutoff.astimezone(timezone.utc).replace(tzinfo=None)
    query = (
        select(stage.id, stage.created_at, document["technical"],
               document["listings"][BENCHMARK], document["calendars"]["NSE"])
        .select_from(stage).join(workflow)
        .where(workflow.user_id == owner_id, workflow.portfolio == "india",
               storage.of_kind("packet"), stage.status == "completed",
               document["version"].as_integer() == 3,
               stage.created_at.between(upper - timedelta(days=LOOKBACK_DAYS), upper))
        .order_by(stage.id.desc()).limit(PACKET_LIMIT)
    )

    identity = None
    observations = {}
    by_vintage = {}
    rejected_days = set()
    packet_ids = set()
    earliest_day = (cutoff.astimezone(technical_sources.INDIA).date() - timedelta(days=132)).isoformat()
    for packet_id, created, ledgers, rows, calendar in await db.execute(query):
        if not isinstance(calendar, dict):
            continue
        source = _benchmark_source(ledgers)
        if source is None:
            continue
        instrument = source["instrument"]
        if identity is not None and instrument != identity:
            # The live instrument lookup must establish an unambiguous security.
            return None
        known = market_archive.utc_stamp(created)
        recorded_actions = market_archive.timestamp(source.get("action_observed_at"))
        if recorded_actions and recorded_actions > known:
            continue
        rows = technical_sources.dated_bars(rows)
        trusted = []
        for row in rows:
            day = row["as_of"][:10]
            if day < earliest_day or row["as_of"] != calendar.get(day):
                continue
            bar = market_archive.normalized_bar("india", BENCHMARK, instrument, day, row)
            if bar and bar["known_at"] <= known:
                trusted.append((day, bar, row))
        if not trusted:
            continue

        allowed_dates = sorted(day for day, close in calendar.items()
                               if (stamp := market_archive.timestamp(close)) and stamp <= known)
        normalized, _ = normalise(
            [row for _, _, row in trusted], allowed_dates, source["actions"], known.isoformat(),
        )
        for day, bar, row in trusted:
            if day not in normalized:
                continue
            identity = instrument
            packet_ids.add(packet_id)
            vintage = bar["known_at"]
            version = bar["version"]
            prior_version = by_vintage.setdefault((day, vintage), version)
            if prior_version != version:
                rejected_days.add(day)
            if day not in observations or vintage > observations[day][0]:
                observations[day] = (vintage, row)
    bars = [observations[day][1] for day in sorted(observations) if day not in rejected_days]
    if not bars:
        return None
    # Revalidate the action ledger for the current decision. Older packets prove
    # the raw price receipts, and cannot establish that no newer action exists.
    return {"instrument": identity, "bars": bars, "stock": {}, "packetIds": sorted(packet_ids)}
