"""Adapt completed US venue observations to the common Technical scoring engine."""
from datetime import datetime, timezone

from . import technical_v3, us_market
from .universe import digest


def ledger(key, cutoff, days, prices, benchmark):
    def source(listing, bars):
        last = bars.get(days[-1]) if days else None
        return {"instrument": listing if bars else None, "last_bar": last,
                "action_url": last["url"] if last else None, "actions": [],
                "history_hash": digest(list(bars.values()))}

    stock_data = technical_v3.normalise(prices.values(), days, (), cutoff)
    index_data = technical_v3.normalise(benchmark.values(), days, (), cutoff)
    last = prices.get(days[-1]) if days else None
    tick = .0001 if last and last["close"] < 1 else .01
    sources = {"stock": source(key, prices), "benchmark": source(us_market.BENCHMARK, benchmark)}
    row = technical_v3.calculate(
        key, cutoff, days, stock_data, index_data,
        tick=tick, sources=sources, issues=[], benchmark_sessions=days, benchmark_listing=us_market.BENCHMARK,
    )
    row["provider_status"] = {} if last else {"reason": "Verified US decision-session OHLCV unavailable"}
    row["stock_close_missing"] = bool(days and not last)
    row["benchmark_missing_sessions"] = [day for day in days[-41:] if day not in benchmark]
    row["input_hash"] = digest([key, cutoff, days, sources["stock"]["history_hash"], sources["benchmark"]["history_hash"]])
    return row


async def collect(manifest, previous=None, requested=None, *, count=60):
    started = datetime.now(timezone.utc)
    stamp = manifest["as_of"]
    all_keys = {stock["listing"] for stock in manifest["stocks"]}
    keys = all_keys if requested is None else all_keys & set(requested)
    previous = previous or {}
    schedule, histories = await us_market.histories(keys | {us_market.BENCHMARK}, datetime.fromisoformat(stamp), count, previous, owner=manifest.get("owner_id"))
    days = list(schedule)
    benchmark = histories[us_market.BENCHMARK]
    listings = {**previous.get("listings", {}), **{key: list(rows.values()) for key, rows in histories.items()}}
    technical = {**previous.get("technical", {})}
    for key in sorted(keys):
        technical[key] = ledger(key, stamp, days, histories[key], benchmark)
    from .us_technical import candle_trend
    from .scoring import favorable
    baselines = dict(previous.get("legacy_baselines", {}))
    for key in keys:
        recent = [histories[key].get(day) for day in days[-5:]]
        if len(recent) == 5 and all(recent):
            baselines[key] = favorable(candle_trend(recent)[0])
    statuses = {key: row["provider_status"] for key, row in technical.items() if row.get("provider_status")}
    return {"version": 3, "benchmark_listing": us_market.BENCHMARK, "technical": technical,
            "listings": listings, "benchmark": list(benchmark.values()), "legacy_baselines": baselines,
            "calendars": {key.split(":")[0]: schedule for key in all_keys | {us_market.BENCHMARK}},
            "provider_status": statuses, "notices": [f"Verified US decision-session data missing for {len(statuses)} listings"] if statuses else [],
            "timing": {"retrieval_started": started.isoformat(),
                       "evidence_seconds": round((datetime.now(timezone.utc)-started).total_seconds(), 2)}}
