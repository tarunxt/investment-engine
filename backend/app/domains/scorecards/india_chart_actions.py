"""Exact India chart adjustments backed by a published corporate-action receipt."""

from datetime import datetime


_DEMERGERS = {
    ("NSE:TRIVENI", "INE256C01024"): (
        "2026-07-22", "2026-08-04T00:00:00+05:30", 0.866,
        "https://nsearchives.nseindia.com/corporate/TRIVENI_03082026144221_COST_OF_ACQUISITION_TPTL.pdf",
        "https://nsearchives.nseindia.com/content/circulars/CML75242.pdf",
    ),
}


def demerger_price_receipt(listing, isin, days, actions, decision):
    """Use the issuer's retained share-cost fraction, as used for Kite chart history."""
    entry = _DEMERGERS.get((listing, isin))
    if not entry:
        return None
    effective, publicly_known_by, factor, filing, notice = entry
    if effective not in days[1:] or decision < datetime.fromisoformat(publicly_known_by):
        return None
    events = [event for event in actions if event.get("date") == effective]
    if len(events) != 1 or events[0].get("multiplier") is not None or "demerger" not in events[0]["kind"].casefold():
        return None
    return {"session": effective, "reason": "verified_demerger_chart_basis", "action_kind": "demerger",
            "price_factor": factor, "volume_factor": 1, "known_by": publicly_known_by,
            "sources": [filing, notice]}
