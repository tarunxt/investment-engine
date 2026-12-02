"""Adapt completed US venue observations to the common Technical scoring engine."""
from datetime import date, datetime, time, timedelta, timezone

from . import technical_v3, us_market
from .research import NEW_YORK
from .universe import digest


def observation_vintage(cutoff, observed_at, session, stock, benchmark):
    if not session or not stock or not benchmark or not cutoff <= observed_at <= cutoff + timedelta(minutes=5):
        return "later reconstruction"
    decision_day = date.fromisoformat(session)
    future = us_market.session_schedule(decision_day + timedelta(days=14), 14)
    next_session = next((day for day, _ in future if day > decision_day), None)
    if next_session is None or observed_at >= datetime.combine(next_session, time(9, 30), NEW_YORK):
        return "later reconstruction"
    for bar in (*stock.values(), *benchmark.values()):
        try:
            receipt = datetime.fromisoformat(bar["received_at"])
            if receipt.tzinfo is None or receipt > observed_at:
                return "later reconstruction"
        except (ValueError, KeyError, TypeError):
            return "later reconstruction"
    return "prospective"


def ledger(key, cutoff, days, prices, benchmark, *, identity=None, stock_data=None, index_data=None, observed_at=None):
    if stock_data is None:
        stock_data = technical_v3.normalise(prices.values(), days, (), cutoff)
    if index_data is None:
        index_data = technical_v3.normalise(benchmark.values(), days, (), cutoff)
    session = days[-1] if days else None

    def source(listing, instrument, bars, data):
        last = bars.get(session) if session in data[0] else None
        vintage = [{name: value for name, value in bars[day].items() if name != "received_at"}
                   for day in sorted(bars)]
        return {"instrument": instrument if bars else None, "listing": listing, "last_bar": last,
                "action_url": last.get("url") if last else None, "actions": [], "feed": (last or {}).get("feed"),
                "history_hash": digest(vintage),
                "validation_closes": {day: data[0][day][3] for day in days[-22:] if day in data[0]}}

    last = stock_data[0].get(session)
    tick = .0001 if last and last[3] < 1 else .01
    sources = {"stock": source(key, identity or key, prices, stock_data),
               "benchmark": source(us_market.BENCHMARK, us_market.BENCHMARK, benchmark, index_data)}
    row = technical_v3.calculate(
        key, cutoff, days, stock_data, index_data,
        tick=tick, sources=sources, issues=[], benchmark_sessions=days, benchmark_listing=us_market.BENCHMARK,
    )
    row["provider_status"] = {} if last else {"reason": "Verified US decision-session OHLCV unavailable"}
    row["stock_close_missing"] = bool(days and not last)
    row["benchmark_missing_sessions"] = [day for day in days[-41:] if day not in index_data[0]]
    row["input_hash"] = digest([key, identity, cutoff, days, sources["stock"]["history_hash"], sources["benchmark"]["history_hash"]])
    if observed_at is not None:
        row["observed_at"] = observed_at.isoformat()
        row["vintage"] = observation_vintage(datetime.fromisoformat(cutoff), observed_at, session, prices, benchmark)
    return row


async def collect(manifest, previous=None, requested=None, *, count=60, durable=False):
    started = datetime.now(timezone.utc)
    stamp = manifest["as_of"]
    cutoff = datetime.fromisoformat(stamp)
    all_keys = {stock["listing"] for stock in manifest["stocks"]}
    keys = all_keys if requested is None else all_keys & set(requested)
    identities = {stock["listing"]: stock["identity"] for stock in manifest["stocks"]
                  if isinstance(stock.get("identity"), str) and stock["identity"].startswith("us:")}
    previous = previous or {}
    archive_stats = {}
    schedule, histories = await us_market.histories(keys | {us_market.BENCHMARK}, cutoff, count, previous,
                                                   owner=manifest.get("owner_id"), identities=identities,
                                                   **({"archive_stats": archive_stats} if durable else {}))
    observed_at = datetime.now(timezone.utc)
    days = list(schedule)
    benchmark = histories.get(us_market.BENCHMARK, {})
    index_data = technical_v3.normalise(benchmark.values(), days, (), stamp)
    listings = {**previous.get("listings", {}), **{key: list(rows.values()) for key, rows in histories.items()}}
    technical = {**previous.get("technical", {})}
    from .us_technical import candle_trend
    from .scoring import favorable
    baselines = dict(previous.get("legacy_baselines", {}))
    for key in sorted(keys):
        baselines.pop(key, None)
        prices = histories.get(key, {})
        stock_data = technical_v3.normalise(prices.values(), days, (), stamp)
        technical[key] = ledger(key, stamp, days, prices, benchmark, identity=identities.get(key),
                                stock_data=stock_data, index_data=index_data, observed_at=observed_at)
        recent = [stock_data[0].get(day) for day in days[-5:]]
        if len(recent) == 5 and all(recent):
            grade, _, _ = candle_trend([dict(zip(us_market.OHLCV, row)) for row in recent])
            baselines[key] = favorable(grade)
    statuses = {key: row["provider_status"] for key, row in technical.items() if row.get("provider_status")}
    return {"version": 3, "benchmark_listing": us_market.BENCHMARK, "technical": technical,
            "listings": listings, "benchmark": list(benchmark.values()), "legacy_baselines": baselines,
            "calendars": {key.split(":")[0]: schedule for key in all_keys | {us_market.BENCHMARK}},
            "provider_status": statuses, "notices": [f"Verified US decision-session data missing for {len(statuses)} listings"] if statuses else [],
            "timing": {"retrieval_started": started.isoformat(),
                       "evidence_seconds": round((datetime.now(timezone.utc)-started).total_seconds(), 2)},
            **({"market_archive": archive_stats} if durable else {})}
