"""Build the shared CSV measurements from completed US bars and dated filings."""
from datetime import timedelta
from math import isfinite
from statistics import mean

from .financials_us import (
    BOTTOM_FINANCIAL_EVIDENCE_VERSION, TAGS, _accepted_before, _derived_quarters, duration, observations,
)
from .og_setup_gate import FIELDS as SETUP_FIELDS, chart_gate
from .og_chart_advice import CHANNEL_HISTORY_SESSIONS, CHANNEL_POSITION_FIELD, tight_base_channel

FINANCIAL_TAGS = {
    **TAGS,
    "interest": ("InterestExpense", "InterestExpenseDebt"),
    "pretax": ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",),
    "cash": ("NetCashProvidedByUsedInOperatingActivities",),
}
PRICE_LOOKBACKS = {
    "current price": 1, "high price": 252, "low price": 252,
    "return over 1day": 2, "return over 1week": 6, "return over 1month": 22,
    "volume": 1, "volume 1week average": 5, "volume 1month average": 21,
    "dma 50": 50, "dma 200": 200, "rsi": 15,
    "macd": 35, "macd previous day": 35, "macd signal": 35, "macd signal previous day": 35,
    CHANNEL_POSITION_FIELD: CHANNEL_HISTORY_SESSIONS, "tight base chart fit": CHANNEL_HISTORY_SESSIONS,
}
PRICE_LOOKBACKS.update(dict.fromkeys(SETUP_FIELDS.values(), CHANNEL_HISTORY_SESSIONS))
VOLUME_FIELDS = {"volume", "volume 1week average", "volume 1month average", "tight base chart fit"}


def setup_metrics(rows, days, scans):
    days = list(days)[-CHANNEL_HISTORY_SESSIONS:]
    if len(days) < CHANNEL_HISTORY_SESSIONS or any(day not in rows for day in days):
        return {}
    observations = [rows[day] for day in days]
    bases = {(row.get("basis"), row.get("feed")) for row in observations}
    if len(bases) != 1 or observations[-1].get("feed") not in {"yahoo-venue-chart", "nasdaq-history", "alpaca-sip"}:
        return {}
    bars = [(day, (row["open"], row["high"], row["low"], row["close"], row.get("volume")))
            for day, row in zip(days, observations, strict=True)]
    last = observations[-1]
    result = {}
    for scan in scans:
        chart = chart_gate(scan, bars)
        result[f"{scan}_chart"] = {**chart, "session": days[-1], "source": last["url"],
                                   "decision_at": last["as_of"], "received_at": last.get("received_at")}
        if chart["status"] != "Unverified":
            result[SETUP_FIELDS[scan]] = int(chart["status"] == "Fits")
    return result


def channel_metrics(rows, days):
    days = list(days)[-CHANNEL_HISTORY_SESSIONS:]
    if len(days) < CHANNEL_HISTORY_SESSIONS or any(day not in rows for day in days):
        return {}
    observations = [rows[day] for day in days]
    bases = {(row.get("basis"), row.get("feed")) for row in observations}
    if len(bases) != 1 or observations[-1].get("feed") not in {"yahoo-venue-chart", "nasdaq-history", "alpaca-sip"}:
        return {}
    bars = [(day, (row["open"], row["high"], row["low"], row["close"], row.get("volume")))
            for day, row in zip(days, observations, strict=True)]
    chart = tight_base_channel(bars)
    if not chart:
        return {}
    last = observations[-1]
    return {
        CHANNEL_POSITION_FIELD: chart["metrics"]["channel_position_pct"],
        "tight base chart fit": int(chart["status"] == "Fits"),
        "tight_base_chart": {**chart, "session": days[-1], "source": last["url"],
                             "decision_at": last["as_of"], "received_at": last.get("received_at")},
    }


def price_session_gaps(rows, days, fields):
    """Identify absent observations in the windows these fields require."""
    missing, iex_volume = set(), False
    for field in fields:
        if field not in PRICE_LOOKBACKS:
            continue
        span = days[-PRICE_LOOKBACKS[field]:]
        missing.update(day for day in span if day not in rows)
        if field in VOLUME_FIELDS:
            iex_volume |= any(rows[day].get("feed") == "alpaca-iex" for day in span if day in rows)
            missing.update(day for day in span if day in rows and rows[day].get("volume") is None)
    return sorted(missing), iex_volume


def ema(values, length):
    trend = [mean(values[:length])]
    for value in values[length:]:
        trend.append(trend[-1] + (value - trend[-1]) * (2 / (length + 1)))
    return trend


def price_metrics(rows, days):
    bars = []
    for day in reversed(days):
        if day not in rows:
            break
        bars.append(rows[day])
    bars.reverse()
    if not bars:
        return {}
    closes = [bar["close"] for bar in bars]
    volumes = [bar.get("volume") for bar in bars]
    # Single-venue IEX volume cannot be compared with consolidated share-volume filters.
    if bars[-1].get("feed") == "alpaca-iex":
        volumes = [None] * len(bars)
    result = {"current price": closes[-1], "volume": volumes[-1]}
    annual_window = PRICE_LOOKBACKS["high price"]
    if len(bars) >= annual_window:
        result.update({"high price": max(bar["high"] for bar in bars[-annual_window:]),
                       "low price": min(bar["low"] for bar in bars[-annual_window:])})
    for period, span in (("1day", 1), ("1week", 5), ("1month", 21)):
        if len(closes) > span:
            result[f"return over {period}"] = 100 * (closes[-1] / closes[-1 - span] - 1)
    for period, span in (("1week", 5), ("1month", 21)):
        if len(volumes) >= span and all(value is not None for value in volumes[-span:]):
            result[f"volume {period} average"] = mean(volumes[-span:])
    for span in (50, 200):
        if len(closes) >= span:
            result[f"dma {span}"] = mean(closes[-span:])
    if len(closes) >= PRICE_LOOKBACKS["rsi"]:
        changes = [right - left for left, right in zip(closes, closes[1:])]
        gains = mean(max(change, 0) for change in changes[:14])
        losses = mean(max(-change, 0) for change in changes[:14])
        for change in changes[14:]:
            gains = (13 * gains + max(change, 0)) / 14
            losses = (13 * losses + max(-change, 0)) / 14
        result["rsi"] = 100 * gains / (gains + losses) if gains or losses else 50
    if len(closes) >= PRICE_LOOKBACKS["macd"]:
        slow = ema(closes, 26)
        macd = [fast - value for fast, value in zip(ema(closes, 12)[14:], slow)]
        signal = ema(macd, 9)
        result.update({"macd": macd[-1], "macd previous day": macd[-2],
                       "macd signal": signal[-1], "macd signal previous day": signal[-2]})
    return result


def growth(current, prior, years=1):
    if current is None or prior is None or prior <= 0 or current < 0:
        return None
    return 100 * ((current / prior) ** (1 / years) - 1)


def ratio(numerator, denominator, multiplier=1):
    if numerator is not None and denominator is not None and denominator > 0:
        return multiplier * numerator / denominator
    return None


def financial_metrics(issuer, cutoff, cap):
    if not issuer.get("facts"):
        return {}
    facts = observations(issuer, cutoff, tags=FINANCIAL_TAGS, evidence_version=BOTTOM_FINANCIAL_EVIDENCE_VERSION)
    accepted = _accepted_before(issuer, cutoff)
    concepts = issuer["facts"].get("us-gaap", {})
    annual = {name: {end: series[(start, end)][0] for start, end in reversed(duration(series, 350, 380))}
              for name, series in facts.items()}
    quarterly = {}
    for name in ("sales", "profit"):
        series = facts[name]
        values = {end: series[(start, end)][0] for start, end in reversed(duration(series, 75, 105))}
        values.update({end: derived[0]
                       for (_, end), derived in _derived_quarters(series, concepts, "USD", accepted).items()})
        quarterly[name] = values
    result = {}
    for field, label in (("sales", "sales"), ("profit", "profit")):
        reported = quarterly[field]
        ends = sorted(reported, reverse=True)
        if ends:
            last = ends[0]
            prior = next((day for day in ends if 350 <= (last - day).days <= 380), None)
            result[f"yoy quarterly {label} growth"] = growth(reported[last], reported.get(prior))
        years = annual[field]
        if years:
            last = max(years)
            prior = next((day for day in sorted(years, reverse=True) if 1070 <= (last - day).days <= 1120), None)
            result[f"{label} growth 3years"] = growth(years[last], years.get(prior), 3)
    profit = quarterly["profit"]
    dates = sorted(profit, reverse=True)[:4]
    if dates:
        result["net profit latest quarter"] = profit[dates[0]]
    if len(dates) > 1 and 70 <= (dates[0] - dates[1]).days <= 112:
        result["net profit preceding quarter"] = profit[dates[1]]
    if len(dates) == 4 and all(70 <= (a - b).days <= 112 for a, b in zip(dates, dates[1:])):
        result["price to earning"] = ratio(cap, sum(profit[day] for day in dates))
    cash = annual["cash"]
    dates = sorted(cash, reverse=True)
    if dates:
        result["cash from operations last year"] = cash[dates[0]]
        prior = next((day for day in dates if 350 <= (dates[0] - day).days <= 380), None)
        result["cash from operations preceding year"] = cash.get(prior)
    if annual["pretax"]:
        result["profit before tax last year"] = annual["pretax"][max(annual["pretax"])]

    def balance(field, day):
        entry = facts[field].get((None, day))
        return entry[0] if entry else None

    if annual["operating"]:
        last = max(annual["operating"])
        op = annual["operating"][last]
        assets, liabilities = balance("assets", last), balance("current_liabilities", last)
        result["return on capital employed"] = ratio(op, assets - liabilities, 100) if None not in (assets, liabilities) else None
        result["interest coverage ratio"] = ratio(op, annual["interest"].get(last))
    if facts["equity"]:
        last = max(end for _, end in facts["equity"])
        debt = [balance(field, last) for field in ("current_debt", "long_debt")]
        if None not in debt and min(debt) >= 0:
            result["debt to equity"] = ratio(sum(debt), balance("equity", last))
    available = cutoff.date()
    # Do not use a reported quarter as a current P/E when the series has stopped.
    if not profit or max(profit) < available - timedelta(days=195):
        result.pop("price to earning", None)
    return {key: value for key, value in result.items() if value is not None and isfinite(value)}
