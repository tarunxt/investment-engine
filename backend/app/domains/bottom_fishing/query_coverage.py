"""Continue a saved cloud query at one market cutoff, preserving its known decisions."""
from bisect import bisect_right
from collections import Counter
from copy import deepcopy

from .query import FIELDS

BATCH_SIZE = 120
LABELS = {code: label for label, code in FIELDS.items()}
LABELS["quarter"] = "Latest reported quarter"


def resumable_report(state, settings, stamp):
    state = state or {}
    spec = dict(text=settings["screen_query"], latest_results=settings.get("latest_results", False))
    report = state.get("original_results") or {}
    if (state.get("market_as_of") == stamp.isoformat() and state.get("screen_query") == spec
            and report.get("source") == "Cred-X cloud"
            and (settings.get("closing_export") or not report.get("closing_export"))):
        return report
    return None


def workset(stocks, master, prior, *, retry_all=False):
    saved = prior.get("pending_inputs")
    pending = dict(saved or {})
    matches = []
    confirmed = set()
    for row in prior.get("rows", []):
        key = f"{row['exchange']}:{row['symbol']}"
        if master.get(key, {}).get("isin") == row.get("isin") and key in stocks:
            restored = deepcopy(row)
            restored["listed_on"] = master[key].get("listed_on") or row.get("listed_on")
            matches.append(restored)
            confirmed.add(key)
        else:
            pending[key] = {"isin": row.get("isin"), "missing": ["Listing identity"]}
    if saved is None:
        # Older receipts recorded only an aggregate. Reconstruct the listing manifest once.
        work = [key for key in sorted(stocks) if key not in confirmed and key not in pending]
        size = len(stocks | set(pending))
    else:
        # JSON object order is not a durable queue (PostgreSQL JSONB may reorder it).
        ordered = sorted(pending)
        cursor = bisect_right(ordered, prior.get("last_examined", ""))
        work = ordered[cursor:] + ordered[:cursor]
        if not retry_all:
            work = work[:BATCH_SIZE]
        size = prior["universe_size"]
    return matches, pending, work, size


def missing_inputs(fields, values, latest, *, identity=True):
    if not identity:
        return ["Listing identity"]
    needed = fields | ({"quarter"} if latest else set())
    return sorted(LABELS[k] for k in needed if values.get(k) is None) or ["Query expression"]


def summarize(report, pending):
    report["pending_inputs"] = pending
    report["unknown"] = len(pending)
    report["complete"] = not pending
    report["total"] = len(report["rows"])
    report["missing_counts"] = dict(Counter(field for row in pending.values() for field in row["missing"]))


def audit(report, rejected):
    matched = report["total"]
    unresolved = report["unknown"]
    expected = report["universe_size"]
    accounted = matched + len(rejected) + unresolved
    report["query_coverage"] = dict(universe=expected, matched=matched, rejected=len(rejected),
                                    unresolved=unresolved, accounted=accounted)
    report["complete"] = expected > 0 and expected == accounted and unresolved == 0
    report["query_rejected"] = sorted(rejected)
    report["reason_counts"] = dict(Counter(
        row.get("reason", "required_evidence_missing") for row in report["pending_inputs"].values()
    ))
