"""Point-in-time scoring and saved draft sizing for Swing Playbooks.

The caller owns authentication, source verification and run publication. This
module has no provider or broker side effects. Its inputs are the saved, verified
context, OHLCV, setup signals, factors, disclosures, quotes and portfolio data.
"""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from math import isfinite
from typing import Any

STRATEGY_ID = "swing-playbooks"
MARKET_SCOPE = "zerodha-india"
PLAYBOOKS = ("Momentum", "Base Breakout", "Reversal")
SCREENS = ("Trend & Pullback Scan", "Tight Base Scan", "Base & Reclaim Scan")
RANK_WEIGHTS = dict(zip(PLAYBOOKS, ((45, 30, 15), (45, 35, 10), (40, 30, 20))))
SETUP_FACTORS = {
    "Momentum": (("trend_strength", 35), ("relative_strength", 30), ("pullback_quality", 25), ("volume_support", 10)),
    "Base Breakout": (("compression", 35), ("base_structure", 30), ("volume_dryup", 15), ("participation", 20)),
    "Reversal": (("reversal_structure", 35), ("easing_downside", 25), ("relative_improvement", 20), ("reclaim_demand", 20)),
}
BUSINESS_FACTORS = ("profitability", "leverage", "earnings", "cash_flow", "growth", "valuation")
RANK_FIELDS = (
    *(factor for playbook in PLAYBOOKS for factor, _ in SETUP_FACTORS[playbook]),
    "upside_vs_risk", "stop_quality", *BUSINESS_FACTORS,
)
DIAGNOSTIC_FIELDS = (
    "turnover", "market_cap", "return_on_equity", "return_on_capital", "debt_to_equity",
    "interest_coverage", "revenue_growth", "earnings_growth", "price_to_earnings",
    "price_to_book", "operating_margin", "free_cash_flow", "promoter_pledge",
)
CSV_FIELDS = RANK_FIELDS + DIAGNOSTIC_FIELDS
MIN_SCORE = 67
MIN_ENTRY = 60
DAY = timedelta(days=1)
QUOTE_AGE = timedelta(minutes=10)
REVIEWED = "Reviewed · no blocker"
MATERIAL = "Verified material event"
PENDING = "Needs review"
NOT_SHORTLISTED = "Outside review shortlist"
_BUDGET_FIELDS = ("cashFloor", "maxIssuerValue", "maxSectorValue", "maxTotalRisk", "maxTradeRisk")
_IST = timezone(timedelta(hours=5, minutes=30))
Record = Mapping[str, Any]


def _record(value: Any) -> Record:
    return value if isinstance(value, Mapping) else {}


def _rows(value: Any) -> list[Record]:
    return [row for row in value if isinstance(row, Mapping)] if isinstance(value, (list, tuple)) else []


def _instant(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
    else:
        return None
    return parsed.astimezone(timezone.utc) if parsed.utcoffset() is not None else None


def _number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return False
    try:
        return isfinite(value)
    except (OverflowError, ValueError):
        return False


def _positive(value: Any) -> bool:
    return _number(value) and float(value) > 0


def _label(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _display(value: Any) -> float | None:
    return round(float(value), 2) if _number(value) else None


def listing_key(row: Record) -> str | None:
    market, instrument = _label(row.get("market")), _label(row.get("instrument"))
    if market and instrument and ":" not in market and ":" not in instrument:
        return f"{market.upper()}:{instrument.upper()}"
    return None


def _source_issues(row: Record, cutoff: datetime, *, age: timedelta | None = None) -> list[str]:
    if not row:
        return ["Missing source record"]
    observed = _instant(row.get("asOf"))
    if row.get("verified") is not True or not _label(row.get("source")) or observed is None:
        return ["Unverified source or timestamp"]
    if observed > cutoff:
        return ["Source after decision cutoff"]
    if age is not None and cutoff - observed > age:
        return ["Source stale for configured cutoff"]
    return []


@dataclass
class _Source:
    row: Record
    conflict: bool = False


def _source_map(rows: Any, cutoff: datetime, *, versioned: bool = True) -> dict[str, _Source]:
    result: dict[str, _Source] = {}
    for row in _rows(rows):
        key = listing_key(row)
        if key is None:
            continue
        stamp = _instant(row.get("asOf"))
        if versioned and stamp is not None and stamp > cutoff:
            continue
        previous = result.get(key)
        previous_at = _instant(previous.row.get("asOf")) if previous else None
        if previous is None or (versioned and stamp is not None and (previous_at is None or stamp > previous_at)):
            result[key] = _Source(row)
        elif (not versioned or stamp == previous_at) and row != previous.row:
            previous.conflict = True
    return result


def _closed_bars(row: Record, cutoff: datetime, session: date | None) -> tuple[list[Record], int, list[str]]:
    issues = _source_issues(row, cutoff, age=None if session else DAY)
    if issues:
        return [], 0, issues
    candidates = _rows(row.get("bars"))
    bars = []
    last_at = None
    for bar in candidates:
        at = _instant(bar.get("asOf"))
        if bar.get("completed") is not True or at is None or at > cutoff:
            continue
        bars.append(bar)
        valid_prices = all(_positive(bar.get(field)) for field in ("open", "high", "low", "close"))
        volume = bar.get("volume")
        if (
            not valid_prices or not _number(volume) or volume < 0
            or bar["high"] < max(bar["open"], bar["close"]) or bar["low"] > min(bar["open"], bar["close"])
            or (last_at is not None and (
                at <= last_at or at.astimezone(_IST).date() == last_at.astimezone(_IST).date()
            ))
        ):
            issues.append("Malformed or duplicate OHLCV session")
        last_at = at
    if len(bars) < 61:
        issues.append("Fewer than 61 completed bars")
    if last_at is not None and last_at != _instant(row.get("asOf")):
        issues.append("Latest closed bar does not match source timestamp")
    if session is not None and (last_at is None or last_at.astimezone(_IST).date() != session):
        issues.append("Verified latest exchange session is missing")
    return bars, len(candidates) - len(bars), list(dict.fromkeys(issues))


def _mean(values: list[float]) -> float:
    return sum(float(value) / len(values) for value in values)


def _features(bars: list[Record], benchmark: list[Record], signal: Record) -> dict:
    closes = [float(bar["close"]) for bar in bars]
    latest = closes[-1]
    change = closes[-29] / closes[-61] - 1
    context = "Established advance" if change >= .08 else "Prior decline" if change <= -.08 else "Sideways"
    ref = {_instant(bar["asOf"]): float(bar["close"]) for bar in benchmark}
    latest_ref = ref.get(_instant(bars[-1]["asOf"]))

    def excess(days: int) -> float | None:
        previous_ref = ref.get(_instant(bars[-1 - days]["asOf"]))
        value = latest / closes[-1 - days] - latest_ref / previous_ref if latest_ref and previous_ref else None
        return value if _number(value) else None

    atr = _mean([
        max(float(bar["high"]) - float(bar["low"]), abs(float(bar["high"]) - close), abs(float(bar["low"]) - close))
        for bar, close in zip(bars[-14:], closes[-15:-1])
    ])
    ranges = [(float(bar["high"]) - float(bar["low"])) / float(bar["close"]) for bar in bars[-25:]]
    prior_range = _mean(ranges[:15])
    compression = _mean(ranges[-10:]) / prior_range if _positive(prior_range) else None
    return {
        "context": context, "priorChange": change if _number(change) else None, "latest": latest,
        "relative20": excess(20), "relative60": excess(60), "atr": atr if _number(atr) else None,
        "compression": compression if _number(compression) else None,
        "smaRising": _mean(closes[-50:]) > _mean(closes[-55:-5]),
        "aligned": all(_instant(a["asOf"]) == _instant(b["asOf"]) for a, b in zip(bars[-61:], benchmark[-61:])),
        "pivotCrossed": _positive(signal.get("trigger")) and latest > signal["trigger"],
    }


def _matching(features: Record, signal: Record) -> list[str]:
    matches = []
    if (
        features.get("context") == "Established advance" and features.get("smaRising")
        and _positive(features.get("relative20")) and _positive(features.get("relative60"))
        and signal.get("pattern") in ("Higher low", "Bull flag", "Pause near highs")
    ):
        matches.append("Momentum")
    sessions, touches, compression = signal.get("baseSessions"), signal.get("ceilingTouches"), features.get("compression")
    if (
        _number(sessions) and 15 <= sessions <= 60 and _number(touches) and touches >= 2
        and _number(compression) and compression < .8 and _positive(signal.get("trigger"))
    ):
        matches.append("Base Breakout")
    if (
        features.get("context") == "Prior decline" and signal.get("supportHolds") is True
        and signal.get("pattern") in ("Failed breakdown", "Higher low")
        and (_positive(features.get("relative20")) or signal.get("downsideEases") is True)
    ):
        matches.append("Reversal")
    return matches


def _primary(matches: list[str], context: str | None) -> str | None:
    preferred = {"Established advance": "Momentum", "Prior decline": "Reversal", "Sideways": "Base Breakout"}.get(context)
    return preferred if preferred in matches else next((name for name in PLAYBOOKS if name in matches), None)


def _factor_issues(row: Record, cutoff: datetime) -> list[str]:
    issues = _source_issues(row, cutoff, age=125 * DAY)
    values = _record(row.get("values"))
    for key in RANK_FIELDS:
        value = values.get(key)
        if not _number(value) or not 0 <= value <= 100:
            issues.append(f"Missing or invalid scoring field {key}")
    return issues


def _valid_plan(plan: Record) -> bool:
    return (
        all(_positive(plan.get(key)) for key in ("trigger", "entryCeiling", "stop", "plannedPrice"))
        and plan["entryCeiling"] > plan["trigger"] > plan["stop"]
        and plan["plannedPrice"] > plan["stop"]
    )


def _rank(row: Record, imported: Record) -> dict:
    empty = {key: None for key in ("setup", "entry", "quality", "score", "rawScore", "entryRaw", "triggerDistance", "distanceATR")}
    strategy = row["strategy"]
    if strategy is None or row["issues"]:
        return empty
    factors = imported["values"]
    setup = sum(float(factors[key]) * weight for key, weight in SETUP_FACTORS[strategy]) / 100
    quality = _mean([factors[key] for key in BUSINESS_FACTORS])
    components = {**empty, "setup": _display(setup), "quality": _display(quality)}
    if not row["confirmed"] or not _valid_plan(row["plan"]):
        return components
    distance = float(row["plan"]["plannedPrice"] - row["plan"]["trigger"]) / row["features"]["atr"]
    trigger_distance = 0 if distance < 0 else max(0, min(100, (2 - distance) * 100))
    entry = (40 * trigger_distance + 35 * float(factors["upside_vs_risk"]) + 25 * float(factors["stop_quality"])) / 100
    weights = RANK_WEIGHTS[strategy]
    score = sum(component * weight for component, weight in zip((setup, entry, quality), weights)) / 90
    return {
        **components, "entry": _display(entry), "entryRaw": entry, "score": _display(score), "rawScore": score,
        "triggerDistance": _display(trigger_distance), "distanceATR": _display(distance),
    }


def is_shortlisted(row: Record) -> bool:
    rank, entry = row.get("rawScore"), row.get("entryRaw")
    return (
        not row.get("held") and row.get("setupStatus") == "Ready"
        and _number(rank) and rank >= MIN_SCORE and _number(entry) and entry >= MIN_ENTRY
    )


def _review(row: Record, evidence: Record, as_of: datetime) -> dict:
    if not is_shortlisted(row):
        return {"status": NOT_SHORTLISTED, "rankWeight": 0}
    if not evidence or evidence.get("status") == PENDING:
        return {"status": PENDING, "rankWeight": 0, "reason": "Primary evidence pending"}
    status, published, observed = evidence.get("status"), _instant(evidence.get("publishedAt")), _instant(evidence.get("asOf"))
    if (
        _source_issues(evidence, as_of, age=DAY) or status not in (REVIEWED, MATERIAL)
        or evidence.get("issuerMatch") is not True or not _label(evidence.get("document"))
        or not _label(evidence.get("excerpt")) or published is None or observed is None or published > observed
    ):
        return {"status": PENDING, "rankWeight": 0, "reason": "Primary evidence could not be verified"}
    return {"status": status, "rankWeight": 0, "document": evidence["document"], "excerpt": evidence["excerpt"],
            "publishedAt": evidence["publishedAt"], "reviewedBy": evidence["source"], "asOf": evidence["asOf"]}


def _broker(snapshot: Record, cutoff: datetime, settings: Record) -> dict:
    issues = _source_issues(snapshot, cutoff, age=DAY)
    available = snapshot.get("availableCash")
    if not _number(available) or available < 0:
        issues.append("Available cash missing or invalid")
    holdings = {}
    raw_holdings = snapshot.get("holdings")
    if not isinstance(raw_holdings, (list, tuple)):
        issues.append("Holdings snapshot missing or malformed")
        raw_holdings = ()
    for row in raw_holdings:
        row = _record(row)
        key = listing_key(row)
        quantity = row.get("quantity")
        if key is None or not _positive(quantity) or quantity != int(quantity) or key in holdings:
            issues.append("Holding keys or quantities invalid")
            continue
        # An unresolved holding is still visible, and disables sizing for the whole basket.
        holdings[key] = row
        if (not _label(row.get("issuer")) or not _label(row.get("sector"))
            or any(not _number(row.get(field)) or row[field] < 0 for field in ("marketValue", "openRisk"))):
            issues.append("Holding issuer, sector or open risk unavailable")
    budget = _record(settings.get("riskBudget"))
    shares = _record(budget.get("shares"))
    if (
        any(not _number(budget.get(key)) or budget[key] < 0 for key in _BUDGET_FIELDS)
        or any(not _number(shares.get(name)) or shares[name] < 0 for name in PLAYBOOKS)
        or abs(sum(float(shares[name]) for name in PLAYBOOKS) - 100) >= .0001
    ):
        issues.append("Risk settings incomplete or invalid")
    return {
        "status": "Needs data" if issues else "Synced", "issues": list(dict.fromkeys(issues)),
        "holdings": holdings, "availableCash": available if _number(available) and available >= 0 else None,
        "cashFloor": budget.get("cashFloor"), "riskBudget": budget or None,
        "asOf": snapshot.get("asOf"), "source": snapshot.get("source"),
        "snapshotId": snapshot.get("snapshotId"),
    }


def _verified_source(row: Record) -> dict | None:
    if not row:
        return None
    return {
        "source": row.get("source"), "asOf": row.get("asOf"), "verified": row.get("verified") is True,
        **{key: row[key] for key in (
            "uploadId", "line", "contentSha256", "publishedAt", "reportedListing", "instrumentIsin",
            "historyHash", "actionSource", "calendarSource", "instrumentSource", "missingSessions", "faults",
            "lastTradeAt", "marketClosesAt", "availableQuantity",
        ) if key in row},
    }


def _screen_and_rank(data: Record, cutoff: datetime, session: date | None, holdings: dict, trace) -> tuple:
    universe_records = _source_map(data.get("universe"), cutoff, versioned=False)
    for key, holding in holdings.items():
        universe_records.setdefault(key, _Source(holding))
    prices, factors, signals = (_source_map(data.get(key), cutoff) for key in ("prices", "csvRecords", "signals"))
    benchmark_record = _record(data.get("benchmark"))
    benchmark, _, benchmark_issues = _closed_bars(benchmark_record, cutoff, session)
    screeners = {name: {"name": name, "strategy": strategy, "candidates": [], "dataReady": 0, "needsData": 0}
                 for name, strategy in zip(SCREENS, PLAYBOOKS)}
    merged, universe = [], []

    for listing, meta in sorted(universe_records.items()):
        price, signal, imported = (mapping.get(listing, _Source({})) for mapping in (prices, signals, factors))
        bars, dropped, issues = _closed_bars(price.row, cutoff, session)
        issues.extend(benchmark_issues)
        issues.extend(_source_issues(signal.row, cutoff, age=None if session else DAY))
        signal_at = _instant(signal.row.get("asOf"))
        if session is not None and signal_at is not None and signal_at.astimezone(_IST).date() < session:
            issues.append("Setup signal predates the latest exchange session")
        if price.conflict or signal.conflict or meta.conflict:
            issues.append("Conflicting instrument, price or signal records")
        if bars and not _positive(bars[-1].get("volume")):
            issues.append("Latest exchange session has no verified trading volume")
        features = _features(bars, benchmark, signal.row) if not issues else None
        if features and not features["aligned"]:
            issues.append("Benchmark sessions do not align with listing history")
        matches = _matching(features, signal.row) if features and not issues else []
        strategy = _primary(matches, features.get("context") if features else None)
        held = listing in holdings
        tags = [SCREENS[PLAYBOOKS.index(name)] for name in matches] + (["Broker holdings"] if held else [])
        confirmed = bool(features and features["pivotCrossed"] and (strategy != "Base Breakout" or signal.row.get("volumeConfirmation") is True))
        plan = {key: signal.row.get(key) for key in ("trigger", "entryCeiling", "plannedPrice", "stop")}
        coverage = _factor_issues(imported.row, cutoff) if strategy else []
        if strategy and imported.conflict:
            coverage.append("Conflicting latest CSV rows")
        if strategy and (not _label(meta.row.get("issuer")) or not _label(meta.row.get("sector"))):
            coverage.append("Issuer or sector mapping missing")
        if strategy and confirmed and (not _valid_plan(plan) or not _positive(features.get("atr"))):
            coverage.append("Invalid trigger, entry ceiling, stop or ATR")
        all_issues = list(dict.fromkeys([*issues, *coverage]))
        status = "Needs data" if all_issues else "Data ready" if strategy else "Holding review" if held else "No match"
        symbol = _label(meta.row.get("symbol")) or listing.split(":", 1)[1]
        name = _label(meta.row.get("name")) or symbol
        base = {"listing": listing, "symbol": symbol, "name": name, "sourceTags": tags, "held": held, "status": status}
        universe.append(base)
        trace("2. Screen and enrich", listing, status, " · ".join([*tags, *all_issues]) or "No qualifying rule-based setup")
        for tag in tags:
            if tag in screeners:
                screeners[tag]["candidates"].append(listing)
                screeners[tag]["needsData" if all_issues else "dataReady"] += 1
        if strategy is None and not held and not issues:
            continue
        setup_status = status if all_issues else "No setup" if strategy is None else "Watch" if not confirmed else (
            "Extended" if plan["plannedPrice"] > plan["entryCeiling"] else "Watch" if plan["plannedPrice"] < plan["trigger"] else "Ready"
        )
        market, instrument = listing.split(":", 1)
        imported_values = _record(imported.row.get("values"))
        source_fields = _record(imported.row.get("rawInputs"))
        row = {
            **base, "market": market, "instrument": instrument,
            "issuer": _label(meta.row.get("issuer")), "sector": _label(meta.row.get("sector")),
            "lotSize": meta.row.get("lotSize"), "tickSize": meta.row.get("tickSize"),
            "strategy": strategy, "issues": all_issues, "features": features, "plan": plan,
            "confirmed": confirmed, "setupStatus": setup_status,
            "importChecks": {
                "completedBars": len(bars), "discardedBars": dropped, "benchmarkBars": len(benchmark),
                "csvFields": sum(_number(imported_values.get(key)) for key in CSV_FIELDS),
                "rankFields": sum(_number(imported_values.get(key)) and 0 <= imported_values[key] <= 100 for key in RANK_FIELDS),
                "rawCsvFields": sum(_number(_record(field).get("value")) for field in source_fields.values()),
                "expectedRawCsvFields": len(source_fields),
                "missingDiagnostics": [key for key in DIAGNOSTIC_FIELDS if not _number(imported_values.get(key))],
                "verified": imported.row.get("verified") is True,
            },
            "provenance": {
                "prices": _verified_source(price.row), "benchmark": _verified_source(benchmark_record),
                "signal": _verified_source(signal.row), "factors": _verified_source(imported.row),
            },
            "setupDetails": {key: signal.row[key] for key in (
                "pattern", "baseSessions", "ceilingTouches", "volumeConfirmation", "breakoutVolumeRatio",
                "targetReference", "targetBasis", "supportHolds", "downsideEases",
            ) if key in signal.row},
            "sectorSource": meta.row.get("sectorSource"),
            "sectorObservedAt": meta.row.get("sectorObservedAt"),
        }
        merged.append({**row, **_rank(row, imported.row)})
        trace("2. Merge and route", listing, strategy or ("Holding review" if held else "Unclassified"),
              " · ".join(tags or all_issues))
    return universe, merged, screeners


def _dec(value: Any) -> Decimal:
    return Decimal(str(value))


@dataclass
class _Ledger:
    cash: Decimal
    risk: Decimal
    issuer: dict[str, Decimal]
    sector: dict[str, Decimal]
    strategy: dict[str, Decimal]


def _exposure(portfolio: Record) -> _Ledger:
    ledger = _Ledger(Decimal(0), Decimal(0), {}, {}, {})
    if portfolio["issues"]:
        return ledger
    for row in portfolio["holdings"].values():
        risk, value = _dec(row["openRisk"]), _dec(row["marketValue"])
        ledger.risk += risk
        for key, ledger_by_key in (("issuer", ledger.issuer), ("sector", ledger.sector)):
            identity = row[key].strip().casefold()
            ledger_by_key[identity] = ledger_by_key.get(identity, Decimal(0)) + value
        strategy = row.get("strategy")
        if strategy in PLAYBOOKS:
            ledger.strategy[strategy] = ledger.strategy.get(strategy, Decimal(0)) + risk
    return ledger


def _lot_size(row: Record) -> int | None:
    lot = row.get("lotSize")
    return int(lot) if _positive(lot) and lot == int(lot) else None


def _trade(
    row: Record, quote: Record, review: Record, portfolio: Record, ledger: _Ledger, as_of: datetime,
) -> dict:
    quoted = quote.get("price")
    base = {"action": "Wait", "quantity": 0, "reason": "", "risk": 0, "cost": 0, "nextPrice": None,
            "observedPrice": float(quoted) if _positive(quoted) else None}

    def wait(reason: str) -> dict:
        return {**base, "reason": reason}

    if row["held"]:
        return {**base, "action": "Review", "reason": ("Existing holding · refresh portfolio data" if portfolio["issues"]
                                                     else "Existing holding · position review")}
    if row["issues"]:
        return wait(row["issues"][0])
    if row["setupStatus"] == "Watch":
        return wait("Watch · setup has not confirmed")
    if row["setupStatus"] == "Extended":
        return wait("Planned price exceeds entry ceiling")
    if not is_shortlisted(row):
        return wait("Swing rank or entry quality below eligibility threshold")
    if review["status"] != REVIEWED:
        return wait("Verified material event · withhold new buy" if review["status"] == MATERIAL else
                    "Needs review · verify primary evidence")
    if portfolio["issues"]:
        return wait(f"Portfolio gate · {portfolio['issues'][0]}")
    if row["market"] not in ("NSE", "BSE") or not row["issuer"] or not row["sector"]:
        return wait("Cash-equity venue, issuer or sector unresolved")
    if _source_issues(quote, as_of, age=QUOTE_AGE) or not _positive(quoted):
        return wait("Executable price unavailable, stale or unverified")
    if quote.get("marketOpen") is not True:
        return wait("Cash-equity market is closed or unverified")
    if "marketClosesAt" in quote:
        market_close = _instant(quote["marketClosesAt"])
        if market_close is None or as_of >= market_close:
            return wait("Cash-equity market is closed or unverified")
    if "lastTradeAt" in quote:
        last_trade = _instant(quote["lastTradeAt"])
        observed = _instant(quote["asOf"])
        if last_trade is None or not as_of - QUOTE_AGE <= last_trade <= observed:
            return wait("Last exchange trade unavailable, stale or unverified")
    plan = row["plan"]
    if not plan["trigger"] <= quoted <= plan["entryCeiling"]:
        return wait("Executable price outside trigger-to-ceiling range")
    if not _valid_plan(plan) or quoted <= plan["stop"]:
        return wait("Invalid stop for executable price")
    lot = _lot_size(row)
    if lot is None:
        return wait("Verified instrument lot size unavailable")
    tick = row.get("tickSize")
    if ("lotSize" in quote and _lot_size(quote) != lot) or (
        "tickSize" in quote and (not _positive(quote.get("tickSize")) or quote["tickSize"] != tick)
    ):
        return wait("Quote lot or tick does not match the verified instrument")
    price = _dec(quoted)
    if tick is not None and (not _positive(tick) or price % _dec(tick) != 0):
        return wait("Executable price does not match instrument tick size")
    depth = quote.get("availableQuantity")
    if not _positive(depth) or depth != int(depth):
        return wait("Executable quote liquidity unavailable")
    base["nextPrice"] = float(quoted)

    budget = portfolio["riskBudget"]
    issuer, sector, strategy = row["issuer"].casefold(), row["sector"].casefold(), row["strategy"]
    per_share = price - _dec(plan["stop"])
    max_risk = _dec(budget["maxTotalRisk"])
    room = {
        "Available cash or cash floor": (_dec(portfolio["availableCash"]) - _dec(budget["cashFloor"]) - ledger.cash, price),
        "Issuer exposure cap": (_dec(budget["maxIssuerValue"]) - ledger.issuer.get(issuer, 0), price),
        "Sector exposure cap": (_dec(budget["maxSectorValue"]) - ledger.sector.get(sector, 0), price),
        "Trade risk cap": (_dec(budget["maxTradeRisk"]), per_share),
        "Strategy risk budget": (max_risk * _dec(budget["shares"][strategy]) / 100 - ledger.strategy.get(strategy, 0), per_share),
        "Total portfolio risk cap": (max_risk - ledger.risk, per_share),
    }
    limits = {label: 0 if headroom <= 0 else int(headroom / (rate * lot)) * lot
              for label, (headroom, rate) in room.items()}
    limits["Executable quote liquidity"] = (int(depth) // lot) * lot
    quantity = min(limits.values())
    if quantity < lot:
        return {**wait(next(label for label, cap in limits.items() if cap < lot)), "sizingLimits": limits}
    cost, risk = quantity * price, quantity * per_share
    ledger.cash += cost
    ledger.risk += risk
    ledger.issuer[issuer] = ledger.issuer.get(issuer, 0) + cost
    ledger.sector[sector] = ledger.sector.get(sector, 0) + cost
    ledger.strategy[strategy] = ledger.strategy.get(strategy, 0) + risk
    return {
        **base, "action": "Buy New", "reason": "Entry, verified evidence and portfolio gates cleared",
        "quantity": quantity, "cost": _display(cost), "risk": _display(risk), "sizingLimits": limits,
    }


def evaluate_playbooks(payload: Record) -> dict:
    """Evaluate one isolated Zerodha/India saved run without submitting orders."""
    cutoff, as_of = _instant(payload.get("cutoff")), _instant(payload.get("executionAsOf"))
    if cutoff is None or as_of is None or as_of < cutoff:
        raise ValueError("Invalid decision cutoff or execution timestamp")
    if payload.get("marketScope", MARKET_SCOPE) != MARKET_SCOPE:
        raise ValueError("Swing Playbooks supports Zerodha India")
    session = date.fromisoformat(payload["dailySession"]) if payload.get("dailySession") else None
    if session is not None and session > cutoff.astimezone(_IST).date():
        raise ValueError("Daily session is after the decision cutoff")
    run_id = f"{STRATEGY_ID}/{MARKET_SCOPE}/{cutoff.isoformat()}"
    audit = []

    def trace(stage, listing, status, detail):
        audit.append({"stage": stage, "listing": listing, "status": status, "detail": detail})

    portfolio = _broker(_record(payload.get("portfolio")), cutoff, _record(payload.get("settings")))
    trace("1. Portfolio", None, portfolio["status"], " · ".join(portfolio["issues"]) or
          f"{len(portfolio['holdings'])} holdings and available cash captured")
    universe, merged, screeners = _screen_and_rank(payload, cutoff, session, portfolio["holdings"], trace)
    ranked = sorted(merged, key=lambda row: (-(row["rawScore"] if row["rawScore"] is not None else -1), row["listing"]))
    evidence_records = _source_map(payload.get("evidence"), as_of)
    quotes = _source_map(payload.get("quotes"), as_of)
    evidence, actionables = {}, []
    ledger = _exposure(portfolio)
    for row in ranked:
        listing = row["listing"]
        trace("3. Swing Rank Scorecard", listing, "Scored" if row["score"] is not None else row["setupStatus"],
              f"{row['score']} /100" if row["score"] is not None else "No eligible numeric score")
        item = evidence_records.get(listing, _Source({}))
        quote = quotes.get(listing, _Source({}))
        review = evidence[listing] = _review(row, {} if item.conflict else item.row, as_of)
        trace("3. AI evidence", listing, review["status"], review.get("reason") or "Ranking weight remains 0%")
        decision = _trade(row, {} if quote.conflict else quote.row, review, portfolio, ledger, as_of)
        trace("4. Final Actionables", listing, decision["action"], decision["reason"])
        actionables.append({
            **{key: row[key] for key in ("listing", "market", "instrument", "symbol", "name", "sourceTags", "held",
                                        "score", "setup", "entry", "quality", "setupStatus", "lotSize", "tickSize")},
            "strategy": row["strategy"] or ("Holding review" if row["held"] else "Unclassified"),
            **{key: row["plan"][key] for key in ("trigger", "entryCeiling", "stop")},
            "invalidation": row["plan"]["stop"], "evidenceOutcome": review["status"],
            "quoteSource": _verified_source(quote.row) if not quote.conflict else None, **decision,
        })
    drafts = [{
        **{key: row[key] for key in ("listing", "market", "instrument", "symbol", "name", "quantity", "action",
                                    "score", "stop", "evidenceOutcome")},
        "transactionType": "BUY", "price": row["nextPrice"], "product": "CNC", "selectable": True, "selected": False,
    } for row in actionables if row["action"] == "Buy New"]
    actions = Counter(row["action"] for row in actionables)
    basket = {
        "runId": run_id, "strategyId": STRATEGY_ID, "status": "Needs refresh" if portfolio["issues"] else "Saved preview",
        "marketStatus": "Saved preview", "lastUpdated": payload["executionAsOf"], "rows": drafts, "orders": drafts,
        "previewRows": actionables, "selectedCount": 0, "placeOrderEnabled": False,
        "reason": "Saved Swing Playbooks drafts. Order submission is unavailable from this preview.",
    }
    summary = {
        "holdings": len(portfolio["holdings"]), "cashReady": not portfolio["issues"], "uniqueListings": len(merged),
        "candidates": sum(row["strategy"] is not None for row in merged),
        "ready": sum(row["status"] == "Data ready" for row in merged), "scored": sum(row["score"] is not None for row in ranked),
        "needsData": sum(row["status"] == "Needs data" for row in merged), "shortlist": sum(is_shortlisted(row) for row in ranked),
        "reviewed": sum(item["status"] in (REVIEWED, MATERIAL) for item in evidence.values()),
        "materialRisks": sum(item["status"] == MATERIAL for item in evidence.values()),
        "buyNew": actions["Buy New"], "wait": actions["Wait"], "review": actions["Review"],
        "allocatedCash": _display(ledger.cash), "totalRisk": _display(ledger.risk),
    }
    return {
        "runId": run_id, "marketScope": MARKET_SCOPE, "cutoff": payload["cutoff"], "dailySession": payload.get("dailySession"),
        "portfolio": {**portfolio, "holdings": list(portfolio["holdings"].values())},
        "universe": universe, "screeners": screeners, "merged": merged, "ranked": ranked, "evidence": evidence,
        "actionables": actionables, "basket": basket, "audit": audit, "summary": summary,
    }
