"""Validate deployment-managed bulk evidence before the separate screener reads it."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re


MARKETS = ("india", "us")
SOURCE = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
DIGEST = re.compile(r"[0-9a-f]{64}")
MAX_DELIVERY = 256 * 1024 * 1024
MAX_QUALIFICATION = 256 * 1024


@dataclass(frozen=True)
class Delivery:
    root: Path
    sources: tuple[str, ...]
    active: bool


def configured(market):
    root = os.getenv("BOTTOM_FISHING_BULK_ROOT", "").strip()
    prefix = "BOTTOM_FISHING_BULK_" + market.upper()
    sources = tuple(dict.fromkeys(
        value.strip() for value in os.getenv(prefix + "_SOURCES", "").split(",") if value.strip()
    ))
    if not root or not Path(root).is_absolute() or not sources or not all(SOURCE.fullmatch(value) for value in sources):
        return None
    return Delivery(Path(root), sources, os.getenv(prefix + "_ACTIVE") == "1")


def aware(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("A timezone-aware evidence time is required.")
    return stamp


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def checked_document(path, maximum):
    with path.with_suffix(".sha256").open(encoding="ascii") as handle:
        expected = handle.read(67).strip()
    if not DIGEST.fullmatch(expected):
        raise ValueError("Invalid bulk delivery checksum.")
    with path.open("rb") as handle:
        raw = handle.read(maximum + 1)
    if len(raw) > maximum or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Bulk delivery failed size or checksum verification.")
    document = json.loads(raw)
    if not isinstance(document, dict):
        raise ValueError("A bulk delivery must be a JSON object.")
    return document, expected


def load_snapshot(delivery, market, source, close, now):
    path = delivery.root / market / close.date().isoformat() / (source + ".json")
    document, checksum = checked_document(path, MAX_DELIVERY)
    if (
        document.get("schema_version") != 1 or document.get("market") != market
        or document.get("session") != close.date().isoformat() or document.get("source") != source
        or aware(document["market_as_of"]) != close
        or not close <= aware(document["available_at"]) <= now
    ):
        raise ValueError("Bulk delivery has a mismatched source, session or evidence time.")
    return document, checksum


def qualification_path(delivery, market, source, rule_hash):
    if not DIGEST.fullmatch(rule_hash):
        raise ValueError("Invalid screening rule fingerprint.")
    return delivery.root / market / "qualifications" / source / (rule_hash + ".json")


def is_qualified(delivery, market, source, rule_hash, close, sessions):
    """An operator-reviewed comparison pack is tied to a source and exact rules."""
    path = qualification_path(delivery, market, source, rule_hash)
    try:
        report, _ = checked_document(path, MAX_QUALIFICATION)
        comparisons = report["comparisons"]
        through = date.fromisoformat(comparisons[-1]["session"])
        expected = [(day, end) for day, end in sessions if day <= through][-10:]
        venues = {"NSE", "BSE"} if market == "india" else {"US"}
        archives = report["verified_archive_sessions"]
        reference = report["reference_source"]
        return (
            report["schema_version"] == 1 and report["market"] == market and report["source"] == source
            and report["rule_hash"] == rule_hash and isinstance(reference, str) and SOURCE.fullmatch(reference)
            and reference != source and through < close.date() and len(expected) == len(comparisons) == 10
            and set(archives) == venues and all(type(n) is int and n >= 400 for n in archives.values())
            and DIGEST.fullmatch(report["archive_receipt_sha256"])
            and all(
                row["session"] == day.isoformat()
                and type(row["compared"]) is int and row["compared"] > 0
                and row["unresolved"] == row["mismatches"] == 0
                and DIGEST.fullmatch(row["reference_sha256"]) and DIGEST.fullmatch(row["candidate_sha256"])
                and row["reference_sha256"] != row["candidate_sha256"]
                and end <= aware(row["available_at"]) <= end + timedelta(minutes=90)
                for row, (day, end) in zip(comparisons, expected, strict=True)
            )
        )
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        return False
