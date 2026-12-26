"""Small, structured public archive receipts. Never store response bodies or credentials."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from time import monotonic
from urllib.parse import urlsplit

MAX_EMPTY_CACHE_BYTES = 512 * 1024
_PUBLIC_HOSTS = {"archives.nseindia.com", "nsearchives.nseindia.com", "www.bseindia.com"}


def archive_url(value):
    parts = urlsplit(value)
    if parts.scheme == "https" and parts.hostname in _PUBLIC_HOSTS and not parts.username and not parts.password:
        return f"https://{parts.hostname}{parts.path}"[:300]
    return None


def batch_retry_key(venue, day, identities):
    # An empty match for one exact roster is not evidence about another roster.
    digest = sha256(json.dumps(identities, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:24]
    return f"tech3:bar-empty:v1:{venue}:{day}:{digest}"


def start_attempt(url):
    return {"url": archive_url(url), "started_at": datetime.now(timezone.utc).isoformat()}, monotonic()


def end_attempt(receipt, started, *, error=None):
    receipt.update(finished_at=datetime.now(timezone.utc).isoformat(),
                   duration_ms=round((monotonic() - started) * 1000),
                   status="failed" if error else "received")
    if error:
        receipt["error_type"] = type(error).__name__
        status = getattr(getattr(error, "response", None), "status_code", None)
        if type(status) is int:
            receipt["http_status"] = status


def listing_receipt(identities, reasons, found):
    # Caller caps the recovery batch at 100 verified exchange listings.
    rows = []
    for listing, isin in sorted(identities.items()):
        if not re.fullmatch(r"(NSE|BSE):[^\s]{1,75}", listing) or not re.fullmatch(r"IN[A-Z0-9]{9}[0-9]", isin):
            continue
        matches = found.get(listing, ())
        reason = ("duplicate_matching_rows" if len(matches) > 1 else
                  "matched_missing_volume" if matches and matches[0].get("volume") is None else
                  "matched" if matches else reasons.get(listing, "no_exact_listing_row"))
        rows.append({"listing": listing, "isin": isin, "reason": reason})
    return rows
