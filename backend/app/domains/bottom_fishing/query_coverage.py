"""Continue a saved cloud query at one market cutoff, preserving its known decisions."""
from collections import Counter
from copy import deepcopy

from .query import FIELDS

BATCH_SIZE = 120
LABELS = {code: label for label, code in FIELDS.items()}
LABELS["quarter"] = "Latest reported quarter"


def workset(stocks, master, prior):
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
        work = list(pending)[:BATCH_SIZE]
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
