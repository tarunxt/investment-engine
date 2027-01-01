"""Exact India chart adjustments backed by a published corporate-action receipt."""

from datetime import datetime


_DEMERGERS = {
    ("NSE:TRIVENI", "INE256C01024"): (
        "2026-07-22", "2026-08-04T00:00:00+05:30", 0.866,
        "verified_demerger_chart_basis",
        ("https://nsearchives.nseindia.com/corporate/TRIVENI_03082026144221_COST_OF_ACQUISITION_TPTL.pdf",
         "https://nsearchives.nseindia.com/content/circulars/CML75242.pdf"),
    ),
    ("NSE:INOXGREEN", "INE510W01014"): (
        # NSE called a special opening auction for the restructured security.
        # Its published equilibrium open is 174.00 and the cum-date close is
        # 175.25. This is an exchange price basis, not an issuer's tax allocation.
        "2026-07-31", "2026-08-01T00:00:00+05:30", 174.0 / 175.25,
        "verified_demerger_price_discovery",
        ("https://nsearchives.nseindia.com/content/circulars/CML75420.pdf",
         "https://www.nseindia.in/static/products-services/equity-market-special-pre-open-session",
         "https://archives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_20260730_F_0000.csv.zip",
         "https://archives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_20260731_F_0000.csv.zip"),
    ),
}


def demerger_price_receipt(listing, isin, days, actions, decision):
    """Return the verified price basis for this exact listing and action."""
    entry = _DEMERGERS.get((listing, isin))
    if not entry:
        return None
    effective, publicly_known_by, factor, reason, sources = entry
    if effective not in days[1:] or decision < datetime.fromisoformat(publicly_known_by):
        return None
    events = [event for event in actions if event.get("date") == effective]
    if len(events) != 1 or events[0].get("multiplier") is not None or "demerger" not in events[0]["kind"].casefold():
        return None
    return {"session": effective, "reason": reason, "action_kind": "demerger",
            "price_factor": factor, "volume_factor": 1, "known_by": publicly_known_by,
            "sources": list(sources)}
