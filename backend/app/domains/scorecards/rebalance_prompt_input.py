"""Reduce the paid prompt while preserving the frozen input used for validation."""
from .rebalance_output import FACTORS

_CONTEXT_FIELDS = ("type", "value", "captured_at")
_LISTING_FIELDS = ("market", "units", "settled", "price", "last_session", "holding")
_HISTORY_FIELDS = ("sessions", "from", "start", "close", "high_close", "low_close", "mean_close")


def _fact(source):
    data = {key: source[key] for key in ("kind", "as_of", "scope", "form", "title") if key in source}
    kind = source.get("kind")
    if kind == "history":
        data.update({key: source[key] for key in _HISTORY_FIELDS if key in source})
    elif kind == "results":
        # The stored packet keeps each fact's filing provenance, URL and accession.
        data["facts"] = [
            {"period": item["period"], "values": item["values"]}
            for item in source.get("facts", []) if "period" in item and "values" in item
        ]
    elif kind == "exchange_notice":
        data["summary"] = " ".join(str(source.get("summary") or "").split())[:600]
    return data


def compact_model_packet(envelope, repair=None):
    """Project only facts the caller can cite and retain stable reference IDs."""
    context = dict(envelope.get("context") or envelope.get("portfolio") or {})
    funds = context.get("funds")
    if isinstance(funds, dict):
        context["funds"] = {key: funds[key] for key in _CONTEXT_FIELDS if key in funds}
    listings = {}
    for key, packet in envelope["listings"].items():
        row = {field: packet[field] for field in _LISTING_FIELDS if field in packet}
        requested = set(repair.get(key, ())) if repair is not None else set(FACTORS)
        factors = requested.intersection(FACTORS)
        if "action" in requested or (repair is not None and not factors):
            factors.add("cruxx")
        sources = packet.get("refs", {})
        row["allowed"] = {factor: [ref for ref in refs if ref in sources]
                          for factor, refs in packet.get("allowed", {}).items() if factor in factors}
        seen = {ref for refs in row["allowed"].values() for ref in refs}
        row["refs"] = {ref: _fact(source) for ref, source in sources.items() if ref in seen}
        if "cruxx" in factors:
            if packet.get("imported_csv"):
                row["imported_context_unverified"] = packet["imported_csv"]
            hints = dict.fromkeys(
                str(item["thesis"])[:160] for item in packet.get("swing", ()) if item.get("thesis")
            )
            if hints:
                row["swing_hints_unverified"] = list(hints)[:2]
        if "repair_context" in packet:
            row["repair_context"] = packet["repair_context"]
        listings[key] = row
    return {"as_of": envelope["as_of"], "context": context, "listings": listings}


def lean_evidence_packet(packet):
    """The reusable thesis sees public cited evidence and no position data."""
    sources = packet.get("refs", {})
    refs = [key for key in (packet.get("allowed", {}).get("cruxx") or ())
            if key in sources and sources[key].get("kind") in ("results", "exchange_notice")]
    return {
        "last_session": packet.get("last_session"),
        "allowed": {"cruxx": refs},
        "refs": {key: _fact(sources[key]) for key in refs},
    }
