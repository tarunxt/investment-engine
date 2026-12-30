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


def archive_attempt_key(venue, day):
    # One bounded-lived recency entry per public venue/session, not per user
    # or changing roster. This is scheduling state, never chart evidence.
    return f"tech3:bar-attempt:v1:{venue}:{day}"


def fair_ready_dates(planned, deferred, empty, attempts, now_ms, *, preferred=(), cached=()):
    """Retain cooldowns, but give every pending session a turn before retries."""
    preferred = set(preferred)
    cached = set(cached)

    def recency(value):
        try:
            stamp = int(value)
        except (TypeError, ValueError, OverflowError):
            return 0
        return stamp if 0 < stamp <= now_ms else 0

    ready = [(item, recency(stamp)) for item, wait, negative, stamp in
             zip(planned, deferred, empty, attempts, strict=True) if not negative and (not wait or item in cached)]
    # Stable sort preserves the caller's chart-completion priority among ties.
    return [item for item, _ in sorted(ready, key=lambda pair: (pair[0] not in preferred, pair[0] not in cached, pair[1]))]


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


def identity_receipts(rows, resolutions, labels, excluded_series=None):
    """Log exact reported exchange codes and resolver outcome without raw CSV cells."""
    for index, ((line, cells), (security, reported, issue)) in enumerate(zip(rows, resolutions, strict=True), 1):
        stated = []
        for venue in ("nse", "bse"):
            col = labels.get(venue)
            if col is not None and col < len(cells):
                symbol = cells[col].strip().upper()
                if re.fullmatch(r"[A-Z0-9&_.-]{1,64}", symbol):
                    stated.append(f"{venue.upper()}:{symbol}")
        if issue:
            code = ("identity_conflict" if "disagree" in issue or "multiple" in issue
                    else "unsupported_exchange" if "exchange" in issue and "unsupported" in issue
                    else "identifier_unverified")
        else:
            code = "verified" if security else "identifier_unverified"
        row = {"source_row": index, "reason": code, "status": "completed" if security else "unverified"}
        if stated:
            row["reported_listing"] = stated[0]
            row["reported_listings"] = stated
        if reported or security:
            listing = reported or security
            row["listing"] = f"{listing['exchange']}:{listing['symbol']}"
            if listing.get("isin"):
                row["isin"] = listing["isin"]
        elif stated:
            row["listing"] = stated[0]
            # This is instrument-series evidence, not permission to qualify
            # the issuer or discard a conflicting supplied identifier.
            if len(stated) == 1 and code == "identifier_unverified":
                excluded = (excluded_series or {}).get(stated[0])
                if excluded:
                    row.update(reason="outside_equity_series", status="excluded",
                               series=excluded["series"], isin=excluded["isin"])
        yield row
