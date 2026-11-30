"""Carry recent source observations across captures of the same holding."""

import json
from datetime import date

FIELDS = {
    "technical": ("technical", "technical_asof", "technical_source", "close", "sma50", "sma200"),
    "valuation": ("valuation", "valuation_asof", "valuation_source", "valuation_period", "metric", "multiple", "median", "peers"),
}
MAX_AGE = 7
TTL = 86400 * (MAX_AGE + 1)


def holding_key(owner, market, row):
    return f"distributions:observations:1:{owner}:{market}:{row['listing']}:{row.get('isin') or ''}"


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
        if 0 <= (today - seen).days <= MAX_AGE:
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
