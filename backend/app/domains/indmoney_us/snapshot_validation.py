"""Reject incomplete imports before they replace the portfolio or fund scans."""
from collections.abc import Mapping
from math import isfinite

from app.shared.exceptions import ValidationException


def validate_holdings_snapshot(snapshot: Mapping) -> None:
    holdings = snapshot.get("holdings") or []
    instruction = (
        "Open INDmoney > My US Stocks and copy the complete Current Holdings "
        "section, including quantities. The Explore page is not a portfolio snapshot."
    )
    if not holdings or snapshot.get("parse_status") == "unparsed":
        raise ValidationException(f"No INDmoney holdings could be parsed. {instruction}")
    reported = snapshot.get("reported_holdings_count")
    if reported is not None and reported != len(holdings):
        raise ValidationException(f"The INDmoney holdings snapshot is incomplete. {instruction}")
    symbols = set()
    for holding in holdings:
        symbol = str(holding.get("symbol") or "").strip().upper()
        quantity = holding.get("quantity")
        if (not symbol or symbol in symbols or isinstance(quantity, bool)
                or not isinstance(quantity, (int, float))
                or not isfinite(quantity) or quantity < 0):
            raise ValidationException(f"INDmoney holdings have missing quantities or ambiguous symbols. {instruction}")
        symbols.add(symbol)


# Only these parser diagnostics establish a valuation-only discrepancy.
# An unfamiliar or absent warning cannot establish that holdings are complete.
VALUATION_WARNINGS = frozenset(
    f"The pasted {label} does not fully reconcile with parsed holdings totals."
    for label in ("current value", "invested value", "total returns")
)
WALLET_WARNING = "Wallet balance is unavailable or conflicting in this capture; any earlier balance is stale."
RESEARCH_ONLY_REASON = "Portfolio totals do not reconcile; refresh the complete INDmoney snapshot before trade sizing."


def valuation_only_partial(snapshot) -> bool:
    """Permit research on exact positions, never sizing, from a valuation-only partial capture."""
    holdings = snapshot.holdings
    warnings = snapshot.parse_warnings
    if (snapshot.parse_status != "partial" or not isinstance(holdings, list)
            or not holdings or snapshot.reported_holdings_count != len(holdings)
            or snapshot.holdings_count != len(holdings) or not isinstance(warnings, list)
            or any(not isinstance(w, str) for w in warnings)):
        return False
    warning_set = set(warnings)
    if not (warning_set & VALUATION_WARNINGS) or warning_set - VALUATION_WARNINGS - {WALLET_WARNING}:
        return False
    try:
        if any(not isinstance(row, Mapping) for row in holdings):
            return False
        validate_holdings_snapshot({"holdings": holdings, "reported_holdings_count": snapshot.reported_holdings_count,
                                    "parse_status": snapshot.parse_status})
    except ValidationException:
        return False
    return True
