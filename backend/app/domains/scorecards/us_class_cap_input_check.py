"""Offline arithmetic sanity check, NOT a capitalization source or admission.

A future adapter must independently authenticate each source and its usage
rights, exact class definition, raw receipt, actual effective date, public
availability, full intervening share/action coverage and exchange calendar.
This module checks only normalized inputs against a frozen completed session.
It does not authenticate provider claims, reconstruct current shares from
filings or events, qualify a roster, or permit scoring. No runtime callers.
"""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Context, Decimal, localcontext
import hashlib
import re
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
MICS = frozenset({"XNAS", "XNYS", "XASE"})
SYMBOL = re.compile(r"[A-Z0-9./^$ -]{1,32}")
HASH = re.compile(r"[0-9a-f]{64}")
MAX_RECEIPT_BYTES = 12_000_000


@dataclass(frozen=True)
class ListingClass:
    cik: int
    symbol: str
    mic: str
    class_dimension: tuple[str, str] | None
    class_member: tuple[str, str] | None


@dataclass(frozen=True)
class InputReceipt:
    listing: ListingClass
    # Actual economic effective session, NEVER the file or observation date.
    effective_session: date
    available_at: datetime
    observed_at: datetime
    source_ref: str
    raw_sha256: str


@dataclass(frozen=True)
class DirectShares:
    receipt: InputReceipt
    shares: int
    basis: str
    precision: str


@dataclass(frozen=True)
class RawClose:
    receipt: InputReceipt
    usd: Decimal
    currency: str
    basis: str


@dataclass(frozen=True)
class UnadmittedClassValue:
    listing: ListingClass
    session: date
    exact_shares: int
    raw_close_usd: Decimal
    candidate_value_usd: Decimal
    share_sha256: str
    close_sha256: str
    evidence_type: str = "offline-arithmetic-only-not-admitted"


def _aware(stamp):
    return isinstance(stamp, datetime) and stamp.utcoffset() is not None


def _qname(value):
    return (isinstance(value, tuple) and len(value) == 2
            and all(isinstance(v, str) and v.strip() == v and v for v in value))


def _listing(ident):
    if (not isinstance(ident, ListingClass)
            or type(ident.cik) is not int or ident.cik <= 0
            or not isinstance(ident.symbol, str) or not SYMBOL.fullmatch(ident.symbol)
            or not ident.symbol.strip() or ident.symbol.strip() != ident.symbol
            or not isinstance(ident.mic, str) or ident.mic not in MICS
            or (ident.class_dimension is None) != (ident.class_member is None)
            or ident.class_dimension is not None and
            (not _qname(ident.class_dimension) or not _qname(ident.class_member))):
        raise ValueError("Invalid frozen listing class")


def _receipt(receipt, raw, listing, session, close_at, cutoff):
    if not isinstance(receipt, InputReceipt):
        raise ValueError("Receipt listing class mismatch")
    _listing(receipt.listing)
    if receipt.listing != listing:
        raise ValueError("Receipt listing class mismatch")
    if type(receipt.effective_session) is not date or receipt.effective_session != session:
        raise ValueError("Receipt effective session mismatch; file date is not trade date")
    if (not _aware(receipt.available_at) or not _aware(receipt.observed_at)
            or not close_at <= receipt.available_at <= receipt.observed_at <= cutoff):
        raise ValueError("Receipt availability/observation outside frozen cutoff")
    if (not isinstance(receipt.source_ref, str) or not receipt.source_ref.strip()
            or not isinstance(receipt.raw_sha256, str) or not HASH.fullmatch(receipt.raw_sha256)
            or not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_RECEIPT_BYTES
            or hashlib.sha256(raw).hexdigest() != receipt.raw_sha256):
        raise ValueError("Missing or mismatched raw receipt")


def check_direct_class_value(*, listing, session, session_close, cutoff, shares, close,
                             share_raw, close_raw):
    """Check direct, exact-at-close common-class input shape only.

    A dated SEC `ReportedShares`, issuer-wide count, float, weighted average,
    rounded figure, ADR ratio inference, adjusted/consolidated estimate, and
    previous-date share count are not direct session-close inputs. The caller
    must prove that the supplied normalized basis actually represents the
    independently authenticated source. Hashes only check byte agreement,
    not origin or entitlement. The calendar and all external S4-S6 gates
    remain independent; the return value must never be used as a CAP1 roster.
    """
    _listing(listing)
    if (type(session) is not date or not _aware(session_close) or not _aware(cutoff)
            or session_close.astimezone(NY).date() != session or session_close > cutoff):
        raise ValueError("Invalid or unfinished completed session")
    if not isinstance(shares, DirectShares) or shares.basis != "exact-common-class-at-close":
        raise ValueError("Not a direct listing-class end-of-session share count")
    if (shares.precision != "exact" or type(shares.shares) is not int
            or not 0 < shares.shares < 10**30):
        raise ValueError("Share count is not exact positive integer evidence")
    if (not isinstance(close, RawClose) or close.basis != "unadjusted-official-close"
            or close.currency != "USD"):
        raise ValueError("Not an unadjusted official USD close")
    price = close.usd
    if not isinstance(price, Decimal) or not price.is_finite() or not price > 0:
        raise ValueError("Invalid exact Decimal price")
    digits = len(price.as_tuple().digits)
    if digits > 30 or not -18 <= price.as_tuple().exponent <= 18:
        raise ValueError("Unsupported price precision")
    _receipt(shares.receipt, share_raw, listing, session, session_close, cutoff)
    _receipt(close.receipt, close_raw, listing, session, session_close, cutoff)
    # Prevent process-wide Decimal context from rounding the arithmetic.
    with localcontext(Context(prec=digits + len(str(shares.shares)) + 2,
                              Emin=-999, Emax=999)):
        value = price * shares.shares
    return UnadmittedClassValue(listing, session, shares.shares, price, value,
                                shares.receipt.raw_sha256, close.receipt.raw_sha256)
