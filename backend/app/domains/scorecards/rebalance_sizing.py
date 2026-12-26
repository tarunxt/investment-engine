"""Versioned native-currency planning for exact, frozen Stage 4 inputs."""
import re
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from urllib.parse import urlsplit

VERSION = 1
BUY_ACTIONS = ("Buy New", "Add more")
SELL_ACTIONS = ("Trim", "Sell All")
MARKETS = {
    "india": ("INR", "zerodha_equity_delivery_cash", Decimal(1)),
    "us": ("USD", "indmoney_us_cash_available_to_trade", Decimal("0.000001")),
}
PRICE_BASES = {"india": {"venue-raw"}, "us": {"nasdaq-continuous", "provider-split-adjusted"}}
CENT = Decimal("0.01")
CASH_RESERVE = Decimal("0.05")
ISSUER_CAP = Decimal("0.095")
BUY_COST_BUFFER = Decimal("0.01")
ORDER_CHECKS = "Subject to broker order checks"


def decimal(value, *, limit=10**12):
    if type(value) not in (float, int):
        return None
    amount = Decimal(str(value))
    return amount if amount.is_finite() and 0 <= amount <= limit else None


def amount_json(value):
    if value is None:
        return None
    return int(value) if value == value.to_integral_value() else float(value)


def money(value, rounding=ROUND_FLOOR):
    return value.quantize(CENT, rounding=rounding)


def aware_timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo is not None else None


def native_cash(manifest, currency, source, cutoff):
    value = manifest.get("spendable_cash") or {}
    if not isinstance(value, dict) or value.get("currency") != currency or value.get("source") != source:
        return None, None
    seen = aware_timestamp(value.get("as_of"))
    if not cutoff or not seen or not cutoff - timedelta(hours=24) <= seen <= cutoff:
        return None, None
    amount = decimal(value.get("amount"))
    return (money(amount), value["as_of"]) if amount is not None else (None, None)


def instrument_matches(stock, market, identity, corroborated):
    if not isinstance(identity, str) or not identity:
        return False
    if market == "india":
        return bool(re.fullmatch(r"IN[A-Z0-9]{10}", identity) and identity == (stock.get("isin") or corroborated))
    return identity.startswith("us:") and identity == stock.get("identity")


def https_source(url):
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    try:
        parts = urlsplit(url)
        return bool(parts.hostname and not parts.username and not parts.password)
    except ValueError:
        return False


def verified_price(stock, rebalance, technical, market, currency, cutoff):
    ledger = technical.get("technical_v3") or {}
    source = (ledger.get("sources") or {}).get("stock") or {}
    bar = source.get("last_bar") or {}
    identified = (ledger.get("version") == 3 and ledger.get("listing") == stock["listing"]
                  and not ledger.get("canonical_listing") and (source.get("listing") or ledger.get("listing")) == stock["listing"]
                  and aware_timestamp(ledger.get("as_of")) == cutoff and bool(source.get("action_url")))
    corroborated = source.get("instrument") if identified else None
    receipt = rebalance.get("price_evidence")
    if ("price_evidence" not in rebalance and identified and ledger.get("coverage") == "Complete" and not ledger.get("flags")
            and ledger.get("vintage") != "later reconstruction" and bar.get("kind") == "daily_bar"):
        receipt = {"kind": "verified-close", "market": market, "listing": stock["listing"], "currency": currency,
                   "session": ledger.get("session"), "as_of": bar.get("as_of"), "url": bar.get("url"),
                   "price": bar.get("close"), "instrument_id": corroborated,
                   "observed_at": bar.get("published_at") or bar.get("received_at"), "adjustment_basis": bar.get("basis"),
                   "vintage": "later_recovery" if bar.get("recovered_close") else "point_in_time"}

    if not isinstance(receipt, dict) or not (receipt.get("kind") == "verified-close"
            and receipt.get("vintage") == "point_in_time" and receipt.get("market") == market
            and receipt.get("listing") == stock["listing"] and receipt.get("currency") == currency
            and instrument_matches(stock, market, receipt.get("instrument_id"), corroborated)):
        return None, {}
    price = decimal(receipt.get("price"))
    timestamp = aware_timestamp(receipt.get("as_of"))
    observed = aware_timestamp(receipt.get("observed_at"))
    session = receipt.get("session")
    if not (price and price >= Decimal("0.000000001") and cutoff and timestamp and observed
            and cutoff - timedelta(days=7) <= timestamp <= observed <= cutoff
            and session == timestamp.date().isoformat() and (not identified or session == ledger.get("session"))):
        return None, {}
    url = receipt.get("source_url") or receipt.get("url")
    basis = receipt.get("adjustment_basis") or receipt.get("basis")
    if not https_source(url) or not isinstance(basis, str) or basis not in PRICE_BASES[market]:
        return None, {}
    return price, {"price_listing": receipt["listing"], "price_as_of": receipt["as_of"],
                   "price_source": url, "price_session": session, "price_basis": basis,
                   "price_instrument_id": receipt["instrument_id"]}


def issuer_key(stock):
    return stock.get("isin") or stock.get("identity") or stock["listing"]


def frozen_exposure(manifest, currency, cutoff):
    exposures = {}
    snapshot_at = aware_timestamp(manifest.get("snapshot_at"))
    if not cutoff or not snapshot_at or not cutoff - timedelta(hours=24) <= snapshot_at <= cutoff:
        return None
    if any(stock.get("origin") in ("holding", "both") for stock in manifest.get("unresolved", ())):
        return None
    for stock in manifest["stocks"]:
        units = decimal(stock.get("units"))
        if units is None or stock.get("currency") != currency:
            return None
        if units > 0:
            value = decimal(stock.get("value"))
            if not value:
                return None
            issuer = issuer_key(stock)
            exposures[issuer] = exposures.get(issuer, Decimal(0)) + value
    return exposures


def _set_result(row, reason, quantity=None, gross=None, fee=None):
    row.update(suggested_units=amount_json(quantity), sizing_reason=reason, trade_eligible=reason == ORDER_CHECKS)
    row["sizing_plan"].update(reason=reason, gross_amount=amount_json(gross), fee_buffer=amount_json(fee))


def cash_slices(candidates, budget):
    """Redistribute cash freed by concentration caps before rounding quantities."""
    caps = [(row["listing"], money(cap * (1 + BUY_COST_BUFFER), ROUND_CEILING) + 2 * CENT, weight)
            for row, _, cap, weight in candidates]
    caps.sort(key=lambda item: (item[1] / item[2], item[0]))
    weight_left = sum(weight for _, _, weight in caps)
    slices = {}
    for listing, cap, weight in caps:
        share = min(cap, money(budget * weight / weight_left))
        slices[listing] = share
        weight_left -= weight
        budget -= share
    return slices


def apply_sizing(manifest, rows, tables, *, og=False, pending=False):
    market = manifest.get("market")
    if market not in MARKETS:
        for row in rows:
            row.update(suggested_units=None, trade_eligible=False, sizing_reason="Unknown market sizing policy")
        return
    research_only = market == "us" and manifest.get("holdings_reconciliation") == "valuation_only_partial"
    currency, funding_source, increment = MARKETS[market]
    cutoff = aware_timestamp(manifest.get("as_of"))
    cash, cash_as_of = native_cash(manifest, currency, funding_source, cutoff)
    exposure = frozen_exposure(manifest, currency, cutoff)
    if research_only:
        cash, cash_as_of, exposure = None, None, None
    nav = sum(exposure.values(), cash) if exposure is not None and cash is not None else None
    reserve = money(nav * CASH_RESERVE, ROUND_CEILING) if nav is not None else None
    cap = money(nav * ISSUER_CAP) if nav is not None else None
    budget = max(Decimal(0), cash - reserve) if reserve is not None else None
    candidates = []
    selected_issuers = set()
    for row in rows:
        key, action, reason = row["listing"], row["action"], row["sizing_reason"]
        rebalance = tables.get("rebalance", {}).get(key, {})
        technical = tables.get("technical", {}).get(key, {})
        if og and "og_sizing_price" in row:
            # Server-frozen exact decision-session archive receipt, not a CSV
            # current price, model output, or a later reconstructed observation.
            rebalance = {**rebalance, "price_evidence": row["og_sizing_price"]}
        price, provenance = verified_price(row, rebalance, technical, market, currency, cutoff)
        row["sizing_plan"] = {"version": VERSION, "currency": currency, "price": amount_json(price),
                              "price_as_of": None, "price_source": None, **provenance,
                              "available_cash": amount_json(cash), "cash_as_of": cash_as_of,
                              "cash_source": funding_source if cash is not None else None,
                              "cash_basis": manifest["spendable_cash"].get("basis") if cash is not None else None,
                              "reserve": amount_json(reserve), "issuer_cap": amount_json(cap),
                              "share_increment": amount_json(increment), "budget_remaining": None}
        if research_only:
            from app.domains.indmoney_us.snapshot_validation import RESEARCH_ONLY_REASON

            row["action"] = None
            _set_result(row, RESEARCH_ONLY_REASON)
            continue
        _set_result(row, reason, Decimal(0) if reason == "Hold" else None)
        if reason != ORDER_CHECKS:
            continue
        if pending:
            _set_result(row, "Awaiting remaining scorecard outputs")
            continue
        if not price:
            _set_result(row, "Verified decision-session price unavailable")
            continue
        if row.get("currency") != currency:
            _set_result(row, "Position currency differs from the verified decision-session price")
            continue
        if action in SELL_ACTIONS:
            settled, held = decimal(row.get("settled")), decimal(row.get("units"))
            if not settled or held is None or settled > held:
                _set_result(row, "Settled holdings unavailable")
                continue
            if action == "Sell All" and (held != settled or settled % increment):
                _set_result(row, "Full exit needs settled holdings at the market precision")
                continue
            if market == "india" and len(row.get("venue_listings") or ()) > 1:
                _set_result(row, "Review settled holdings by broker venue before selling")
                continue
            quantity = settled if action == "Sell All" else (settled / 2).quantize(increment, rounding=ROUND_FLOOR)
            _set_result(row, ORDER_CHECKS if quantity else "Below the market quantity increment",
                        quantity or None, money(quantity * price) if quantity else None)
            continue
        if action not in BUY_ACTIONS:
            _set_result(row, "No eligible allocation action")
            continue
        if cash is None:
            _set_result(row, "Verified spendable cash unavailable")
            continue
        if exposure is None:
            _set_result(row, "Verified portfolio valuation unavailable")
            continue
        issuer = issuer_key(row)
        # Use a verified same-listing ISIN when a frozen India contender was not
        # itself present in the holdings snapshot.
        instrument = provenance.get("price_instrument_id")
        if market == "india" and isinstance(instrument, str) and re.fullmatch(r"IN[A-Z0-9]{10}", instrument):
            issuer = instrument
        if issuer in selected_issuers:
            _set_result(row, "Issuer already assigned to a higher-ranked listing")
            continue
        frozen_value = exposure.get(issuer, Decimal(0))
        current_listing_value = decimal(row.get("units")) * price
        available_cap = money(cap - max(frozen_value, current_listing_value))
        if available_cap <= 0:
            _set_result(row, "Issuer exposure cap reached")
            continue
        min_gross = max(price * increment, Decimal(1) if market == "us" else CENT)
        if available_cap < min_gross:
            _set_result(row, "Market order minimum exceeds issuer exposure headroom")
            continue
        weight = decimal(row.get("signed"), limit=3)
        if not weight:
            _set_result(row, "Positive allocation weight unavailable")
            continue
        selected_issuers.add(issuer)
        candidates.append((row, price, available_cap, weight))

    if not candidates:
        return
    shares = cash_slices(candidates, budget)
    remaining = budget
    for row, price, cap_left, _ in candidates:
        share = shares[row["listing"]]
        # Keep cent rounding of both the gross and the fee inside the cash slice.
        gross_limit = min(cap_left, max(Decimal(0), (min(remaining, share) - 2 * CENT) / (1 + BUY_COST_BUFFER)))
        quantity = (gross_limit / price).quantize(increment, rounding=ROUND_FLOOR)
        if not quantity or (market == "us" and quantity * price < 1):
            _set_result(row, "Allocation below the market order minimum after cash and exposure limits")
        else:
            gross = money(quantity * price, ROUND_CEILING)
            fees = money(gross * BUY_COST_BUFFER, ROUND_CEILING)
            remaining -= gross + fees
            _set_result(row, ORDER_CHECKS, quantity, gross, fees)
        row["sizing_plan"]["budget_remaining"] = amount_json(remaining)
