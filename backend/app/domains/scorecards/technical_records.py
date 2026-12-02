"""Bounded listing-level records backed by the Technical evidence ledger."""

from collections import Counter
from datetime import datetime
import json
import math

from .technical_v3 import WEIGHTS

FACTOR_IDS = dict(zip(WEIGHTS, ("T", "M", "R", "V", "S")))
FACTOR_NAMES = {code: factor for factor, code in FACTOR_IDS.items()}
MODE_MARKERS = {mode: f"[TECHNICAL_RECORDS_V1:{mode}]" for mode in ("commentary", "legacy")}
MAX_RECORD_LENGTH = 180
LEGACY_INSTRUCTION = (
    "Rate the latest five supplied daily candles on the legacy integer scale "
    "-3 strongly bearish through 0 mixed to +3 strongly bullish. "
    "Candle values are [open,high,low,close] oldest first. Return JSON rows "
    "one per line as [id,grade]. Do not guess missing grades. No other text."
)


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def choices(ledger):
    factors = ledger.get("factors") or {}
    observed = {}
    missing = {}
    for factor, code in FACTOR_IDS.items():
        data = factors.get(factor) or {}
        points = data.get("points")
        if _number(points) and points:
            observed[code] = points
        elif data.get("reason"):
            missing[f"?{code}"] = str(data["reason"])[:160]
    ranked = dict(sorted(observed.items(), key=lambda item: -abs(item[1])))
    dominant = next(iter(ranked.values()), 0)
    drivers = {code: points for code, points in ranked.items() if points == dominant}
    counter = {code: points for code, points in ranked.items() if points * dominant < 0}
    return drivers, {**counter, **missing}


def describe(ledger, code):
    factor = FACTOR_NAMES[code.removeprefix("?")]
    data = ledger["factors"][factor]
    if code.startswith("?"):
        return f"{factor}: {data['reason']}"
    return f"{factor} {data['points']:+.1f} pts"


def default_reason(ledger):
    drivers, counters = choices(ledger)
    driver = next(iter(drivers), None)
    if ledger["score"] is None:
        return ledger.get("reason") or "Verified evidence is insufficient to calculate a score"
    if driver is None:
        return ledger.get("reason") or "Observed factors are neutral"
    if ledger.get("reason"):
        return f"{describe(ledger, driver)} · {ledger['reason']}"
    counter = next(iter(counters), None)
    return " · ".join(describe(ledger, code) for code in (driver, counter) if code)


def legacy_observations(research, key):
    """Require exactly one valid raw observation for each frozen decision session."""
    row = research.get("technical", {}).get(key) or {}
    cutoff = row.get("as_of")
    stock = (row.get("sources") or {}).get("stock") or {}
    if not isinstance(cutoff, str) or not stock.get("last_bar") or row.get("score") is None:
        return ()
    try:
        cutoff_date = datetime.fromisoformat(cutoff)
    except ValueError:
        return ()
    if cutoff_date.tzinfo is None:
        return ()
    sessions = tuple((research.get("calendars", {}).get(key.partition(":")[0]) or ()))[-5:]
    if len(sessions) != 5:
        return ()
    expected = set(sessions)
    candles = {}
    for bar in research.get("listings", {}).get(key) or ():
        if not isinstance(bar, dict) or bar.get("kind") != "daily_bar":
            continue
        stamp = bar.get("as_of")
        if not isinstance(stamp, str) or stamp[:10] not in expected:
            continue
        try:
            when = datetime.fromisoformat(stamp)
            values = [bar[name] for name in ("open", "high", "low", "close")]
            op, high, low, close = values
            if (
                when.tzinfo is None or when > cutoff_date or not all(_number(v) for v in values)
                or not 0 < low <= min(op, close) <= max(op, close) <= high
                or stamp[:10] in candles
            ):
                return ()
        except (KeyError, ValueError):
            return ()
        candles[stamp[:10]] = bar
    return tuple(candles[day] for day in sessions) if expected == candles.keys() else ()


def legacy_candles(research, key):
    return tuple([bar[name] for name in ("open", "high", "low", "close")]
                 for bar in legacy_observations(research, key))


def legacy_eligible(research, key):
    return bool(legacy_candles(research, key))


def assignment_contract(keys, research, mode):
    assigned = {}
    for index, key in enumerate(keys, 1):
        row = research.get("technical", {}).get(key) or {}
        driver, counter = choices(row) if mode == "commentary" else ({}, {})
        assigned[key] = {
            "id": index,
            "mode": mode,
            "drivers": list(driver),
            "counters": list(counter),
            "legacy": mode == "legacy" and legacy_eligible(research, key),
        }
    return assigned


def prompt(revision, keys, research, mode):
    market = revision.manifest.get("market", "india")
    index = assignment_contract(keys, research, mode)
    rows = []
    if mode == "legacy":
        instruction = LEGACY_INSTRUCTION
        for key, assignment in index.items():
            if assignment["legacy"]:
                rows.append([assignment["id"], legacy_candles(research, key)])
    else:
        instruction = (
            "For each listing return one JSON line [id,driver,counter]. "
            "Use only codes in that listing's driver and counter objects. "
            "Use null when the corresponding object is empty. Prefer the largest "
            "weighted contribution and the strongest conflicting or missing factor. No other text. "
            + "Factor codes: " + ", ".join(f"{code}={factor}" for code, factor in FACTOR_NAMES.items()) + "."
        )
        for key, assignment in index.items():
            drivers, counters = choices(research.get("technical", {}).get(key) or {})
            rows.append([assignment["id"], drivers, counters])
    return (
        f"[INDEPENDENT_SCORECARD:{market}:technical:{revision.id}]\n[TECHNICAL_V3]\n"
        f"{MODE_MARKERS[mode]}\n[STAGE2_SHARED_EVIDENCE_ONLY]\n{instruction}\n"
        + json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    )


def response_records(content, assigned):
    """Keep complete independent lines, quarantining duplicated or foreign IDs."""
    by_id = {descriptor["id"]: (key, descriptor) for key, descriptor in assigned.items()}
    seen = Counter()
    accepted = {}
    for line in (content or "").splitlines():
        if not line.strip() or len(line) > MAX_RECORD_LENGTH:
            continue
        try:
            values = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(values, list) or not values or type(values[0]) is not int or values[0] not in by_id:
            continue
        identifier = values[0]
        seen[identifier] += 1
        key, descriptor = by_id[identifier]
        if descriptor["mode"] == "legacy":
            if (len(values) == 2 and descriptor["legacy"] and type(values[1]) is int
                    and -3 <= values[1] <= 3):
                accepted[identifier] = (key, values[1])
            continue
        if len(values) != 3:
            continue
        _, driver, counter = values
        drivers, counters = descriptor["drivers"], descriptor["counters"]
        if ((driver in drivers if drivers else driver is None)
                and (counter in counters if counters else counter is None) and (driver != counter or driver is None)):
            accepted[identifier] = (key, (driver, counter))
    return dict(value for identifier, value in accepted.items() if seen[identifier] == 1)


def render_annotation(ledger, selection):
    driver, counter = selection
    return {
        "Strongest driver": describe(ledger, driver) if driver else "Observed factors are neutral",
        "Contrary evidence or missing input": describe(ledger, counter) if counter else "No opposing factor observed",
        "Evidence IDs": ", ".join(code for code in (driver, counter) if code),
    }
