"""Trusted server-side evidence contracts. These are not public request schemas."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from .protective_math import Calibration, aware, candidate_level, positive


@dataclass(frozen=True)
class Membership:
    owner: int
    market: Literal["india", "us"]
    listing: str
    identity: str
    lifecycle: str
    currency: str
    denomination: str
    units: Decimal
    capture_key: str
    captured_at: datetime
    valid_until: datetime
    evidence_receipt: str

    def valid(self, now):
        prefix = ("NSE:", "BSE:") if self.market == "india" else ("NYSE:", "NASDAQ:", "NYSEARCA:", "NYSEAMERICAN:")
        try:
            return (self.market in ("india", "us") and type(self.owner) is int and self.owner > 0
                    and self.listing.startswith(prefix) and bool(self.listing.split(":", 1)[1])
                    and self.currency == ("INR" if self.market == "india" else "USD")
                    and all(isinstance(s, str) and s.strip() for s in
                            (self.identity, self.lifecycle, self.denomination, self.capture_key, self.evidence_receipt))
                    and positive(self.units) > 0 and all(map(aware, (now, self.captured_at, self.valid_until)))
                    and self.captured_at <= now < self.valid_until)
        except (ValueError, AttributeError, TypeError):
            return False


@dataclass(frozen=True)
class QualifiedPolicy:
    # Created only after written source entitlement and market-specific
    # independent calibration. No defaults or auto-activation from shadow data.
    owner: int
    market: str
    calibration: Calibration
    validation_receipt: str
    entitlement_receipt: str
    feed: str
    valid_from: datetime
    valid_until: datetime
    maximum_age: timedelta
    near_fraction: Decimal

    def valid(self, membership, now):
        try:
            from .protective_math import decimal
            return (membership.valid(now) and self.owner == membership.owner and self.market == membership.market
                    and self.feed in (("upstox-exchange-trade",) if self.market == "india" else ("alpaca-sip-trade", "alpaca-iex-trade"))
                    and all(isinstance(x, str) and x.strip() for x in
                            (self.validation_receipt, self.entitlement_receipt, self.calibration.revision))
                    and all(map(aware, (now, self.valid_from, self.valid_until)))
                    and self.valid_from <= now < self.valid_until
                    and timedelta(0) < self.maximum_age <= timedelta(seconds=45)
                    and 0 <= decimal(self.near_fraction) < 1)
        except (ValueError, AttributeError, TypeError):
            return False


@dataclass(frozen=True)
class TradeReceipt:
    # Never derived from a browser request, midpoint, cached HTTP receipt time,
    # unqualified IEX display quote, or an unverified calendar.
    listing: str
    identity: str
    denomination: str
    currency: str
    feed: str
    source_receipt: str
    trade_id: str
    observed_at: datetime
    received_at: datetime
    price: Decimal
    session_open: datetime
    session_close: datetime
    calendar_receipt: str
    condition_eligible: bool


def plan_from_shadow(*, membership, policy, proposals, card, input_revision, receipt, tick,
                     baseline_kind, selection_reason, now):
    """Build from one traceable verified setup, not average/tightest or numeric score."""
    if not policy.valid(membership, now):
        raise ValueError("Independent validated policy and source qualification required")
    if baseline_kind not in ("Original verified entry thesis", "Reviewed current baseline"):
        raise ValueError("Entry thesis or explicit current baseline required")
    if not selection_reason or receipt is None or input_revision is None or not str(receipt).strip() or not str(input_revision).strip():
        raise ValueError("Reviewed choice and immutable provenance required")
    proposal = proposals.get(card)
    if not isinstance(proposal, dict) or (
        proposal.get("status") != "Shadow support" or proposal.get("applicability") != "Applicable"
        or proposal.get("listing") != membership.listing or proposal.get("identity") != membership.identity
        or proposal.get("currency") != membership.currency or proposal.get("market") != membership.market
        or not all(proposal.get(k) for k in ("support_date", "source_url", "decision_at", "received_at", "basis"))
    ):
        raise ValueError("Exact verified setup support required")
    try:
        decision, received = (datetime.fromisoformat(str(proposal[k]).replace("Z", "+00:00"))
                              for k in ("decision_at", "received_at"))
    except (ValueError, TypeError) as exc:
        raise ValueError("Unverified proposal timestamps") from exc
    if not all(map(aware, (decision, received))) or not decision <= received <= now:
        raise ValueError("Unverified proposal chronology")
    value = candidate_level(support=proposal["support"], atr=proposal["atr14"], tick=tick,
                            calibration=policy.calibration)
    return value, {
        "card": card, "support": str(positive(proposal["support"])), "support_date": str(proposal["support_date"]),
        "atr14": str(positive(proposal["atr14"])), "tick": str(positive(tick)),
        "baseline_kind": baseline_kind, "selection_reason": selection_reason,
        "input_revision": str(input_revision), "shadow_receipt": str(receipt),
        "source_url": str(proposal["source_url"]), "decision_at": decision.isoformat(),
        "received_at": received.isoformat(), "basis": str(proposal["basis"]),
        "calibration_revision": policy.calibration.revision, "validation_receipt": policy.validation_receipt,
        "entitlement_receipt": policy.entitlement_receipt, "denomination": membership.denomination,
        "buffer": str(positive(proposal["support"]) - value),
    }
