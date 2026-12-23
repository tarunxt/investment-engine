"""Carry recent source observations across captures of the same holding."""

import json
from datetime import UTC, date, datetime

FIELDS = {
    "cap": ("cap", "cap_asof", "cap_source"),
    "industry": ("industry", "industry_asof", "industry_source", "source_industry"),
    "technical": ("technical", "technical_asof", "technical_source", "close", "sma50", "sma200"),
    "valuation": ("valuation", "valuation_asof", "valuation_source", "valuation_period", "metric", "multiple", "median", "peers"),
}
MAX_AGE = 7
TTL = 86400 * (MAX_AGE + 1)


def holding_key(owner, market, row):
    return f"distributions:observations:1:{owner}:{market}:{row['listing']}:{row.get('isin') or ''}"


def us_price_key(owner, row, session):
    return f"{holding_key(owner, 'us', row)}:price:{session}"


async def save_us_prices(cache, owner, rows, prices):
    received_at = datetime.now(UTC).isoformat()
    async with cache.pipeline(transaction=True) as pipe:
        for row in rows:
            mark = prices.get(row["listing"])
            if not mark:
                continue
            key = us_price_key(owner, row, mark["session"])
            entry = received_at + " " + json.dumps(mark, allow_nan=False)
            pipe.zadd(key, {entry: datetime.fromisoformat(mark["traded_at"]).timestamp()})
            # Concurrent collections and retries retain the newest observed trade.
            pipe.zremrangebyrank(key, 0, -2)
            pipe.expire(key, TTL)
        await pipe.execute()


async def read_us_prices(cache, owner, rows, session):
    async with cache.pipeline(transaction=False) as pipe:
        for row in rows:
            pipe.zrevrange(us_price_key(owner, row, session), 0, 0)
        entries = await pipe.execute()
    result = {}
    for row, matches in zip(rows, entries, strict=True):
        if matches:
            try:
                result[row["listing"]] = json.loads(matches[0].split(" ", 1)[1])
            except (IndexError, ValueError, TypeError):
                continue
    return result


def recent_facts(fields, today):
    result = {}
    if not isinstance(fields, dict):
        return result
    for family, keys in FIELDS.items():
        if not fields.get(family):
            continue
        try:
            seen = date.fromisoformat(fields[family + "_asof"])
        except (KeyError, ValueError, TypeError):
            continue
        # The AMFI publication is a half-year classification, not a daily quote.
        max_age = 215 if family == "cap" and fields.get("cap_source") == "AMFI half-year classification" else MAX_AGE
        if 0 <= (today - seen).days <= max_age:
            result.update({key: fields[key] for key in keys if key in fields})
    return result


def merge_recent(previous, current, today):
    result = dict(current)
    saved = recent_facts(previous, today)
    for family, keys in FIELDS.items():
        as_of = family + "_asof"
        if saved.get(family) and (not result.get(family) or saved[as_of] > result[as_of]):
            for key in keys:
                result.pop(key, None)
            result.update({key: saved[key] for key in keys if key in saved})
        if result.get(family):
            result.pop(family + "_reason", None)
    return result


async def remembered(cache, owner, market, rows, today):
    if not rows:
        return {}
    records = await cache.mget([holding_key(owner, market, row) for row in rows])
    result = {}
    for row, raw in zip(rows, records, strict=True):
        if raw:
            try:
                result[row["listing"]] = recent_facts(json.loads(raw), today)
            except (ValueError, TypeError):
                continue
    return result
