"""Explicit bounded recovery using existing free official/history routes only."""
import asyncio
from collections import defaultdict
from datetime import datetime, timezone

import httpx

from app.domains.zerodha.upstox_quote_guard import redis_client
from . import market_archive, technical_sources, us_market
from .india_tight_base_archive import recover_bar_file
from .og_advice_sources import archive_schedule
from .protective_history import read_history

MAX_REQUESTS = 8


async def repair(db, market, identities, cutoff, *, max_requests=MAX_REQUESTS):
    if type(max_requests) is not int or not 1 <= max_requests <= MAX_REQUESTS:
        raise ValueError("Recovery is bounded to 1-8 shared session files or US captures")
    at = datetime.now(timezone.utc)
    decision = market_archive.timestamp(cutoff)
    if not decision or decision > at:
        raise ValueError("Verified past input cutoff required")
    events = (await technical_sources.read_verified_calendar_events(decision, db=db, known_at=at,
               sessions=80, future_days=0, use_cache=False) if market == "india" else None)
    schedules = {venue: archive_schedule(market, venue, decision, events)
                 for venue in {key.partition(":")[0] for key in identities}}
    observations, diagnostics = await read_history(db, market, identities, decision, at, schedules=schedules)
    pending = {key: identity for key, identity in identities.items()
               if key not in observations and market_archive.identity_matches(market, key, identity)}
    report = {"requests": [], "max_requests": max_requests, "pending": sorted(pending), "capture_witnesses": []}
    if not pending:
        return report
    async with redis_client() as cache, httpx.AsyncClient(timeout=5, follow_redirects=False,
            headers={"User-Agent":us_market.AGENT}) as client:
        if market == "india":
            needed = defaultdict(dict)
            for listing, identity in pending.items():
                venue = listing.partition(":")[0]
                final = set(list(schedules[venue])[-60:])
                for day in final.intersection(diagnostics[listing].get("missing_sessions", [])):
                    needed[venue, day][listing] = identity
            for (venue, day), exact in sorted(needed.items(), key=lambda item: (-len(item[1]), item[0]))[:max_requests]:
                schedule = schedules[venue]
                rows, failure = await recover_bar_file(client, cache, venue, day, schedule[day], exact)
                observed = datetime.now(timezone.utc)
                # A reparse correcting an old close label is a NEW normalized
                # observation, never backdated into the original decision.
                histories = {key:{day:{**row,"received_at":observed.isoformat()}} for key,row in rows.items()}
                written = await market_archive.store_bars(db, market, exact, histories)
                report["requests"].append({"venue":venue,"session":day,"completed_at":schedule[day],
                    "observed_at":observed.isoformat(), "exact_identities":exact, "bars_written":written,
                    "failure":failure, "source_receipts":{key:row["received_at"] for key,row in rows.items()}})
        else:
            for listing, identity in list(pending.items())[:max_requests]:
                fingerprint = market_archive.version([listing, identity, decision.isoformat()])
                if not await cache.set("protective:history:v1:"+fingerprint, "1", nx=True, ex=300):
                    report["requests"].append({"listing":listing,"failure":"Bounded recovery already attempted; retry after 300 seconds"})
                    continue
                telemetry = defaultdict(int)
                try:
                    async with asyncio.timeout(12):
                        rows = await us_market.history(client, listing, decision, schedules[listing.partition(":")[0]],
                                                       allow_nasdaq=False, telemetry=telemetry)
                except (TimeoutError, *us_market.ERRORS) as exc:
                    report["requests"].append({"listing":listing,"failure":type(exc).__name__,"telemetry":dict(telemetry)})
                    continue
                observed = datetime.now(timezone.utc)
                normalized = {day:{**row,"received_at":observed.isoformat(),"security_identity":identity}
                              for day,row in rows.items()}
                written = await market_archive.store_bars(db, "us", {listing:identity}, {listing:normalized})
                versions = [bar["version"] for day,row in normalized.items()
                            if (bar := market_archive.normalized_bar("us",listing,identity,day,row))]
                if 60 <= len(versions) <= 80:
                    report["capture_witnesses"].append({"listing":listing,"identity":identity,
                        "input_cutoff":decision.isoformat(),"received_at":observed.isoformat(),
                        "validator":"us_market.chart_records/v1","versions":sorted(versions)})
                report["requests"].append({"listing":listing,"identity":identity,"observed_at":observed.isoformat(),
                    "bars_written":written,"telemetry":dict(telemetry)})
    return report
