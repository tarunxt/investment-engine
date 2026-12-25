"""Independent frozen-cohort protective replay; never activates a policy.

A daily OHLC bar can prove that the range crossed a level, but cannot prove
executable fill, ordering of intraday extremes, or live coverage. Report a
conservative interval, not a point estimate. Costs must have a receipt from
a reconciled broker charge model, including applicable taxes and fees.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import hashlib
import json

from .protective_math import Calibration, aware, candidate_level, decimal, positive


@dataclass(frozen=True)
class ReplayBar:
    at: datetime
    received_at: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    evidence: str
    denomination: str


@dataclass(frozen=True)
class ReplayCase:
    case_id: str
    market: str
    listing: str
    identity: str
    currency: str
    denomination: str
    decision_at: datetime
    support_received_at: datetime
    support: Decimal
    atr: Decimal
    tick: Decimal
    entry: Decimal
    units: Decimal
    setup_receipt: str
    entry_receipt: str
    calendar_receipt: str
    action_window_receipt: str
    expected_sessions: tuple[datetime, ...]
    bars: tuple[ReplayBar, ...]
    # Explicit model for both counterfactual exits; not a claimed actual fill.
    base_exit_cost: Decimal | None
    overlay_exit_cost_upper_bound: Decimal | None
    charge_model_receipt: str | None


def _present(*items):
    return all(isinstance(x, str) and x.strip() for x in items)


def _validate(case, known_at):
    if not _present(case.case_id, case.listing, case.identity, case.denomination,
                    case.setup_receipt, case.entry_receipt, case.calendar_receipt,
                    case.action_window_receipt):
        raise ValueError("Missing frozen listing, setup, entry, calendar or action evidence")
    valid_venue = {"india": ("NSE:", "BSE:"), "us": ("NYSE:", "NASDAQ:", "NYSEARCA:", "NYSEAMERICAN:")}
    if (case.market not in valid_venue or not case.listing.startswith(valid_venue[case.market])
            or case.currency != ("INR" if case.market == "india" else "USD")):
        raise ValueError("Market/listing/currency mismatch")
    if not all(map(aware, (known_at, case.decision_at, case.support_received_at))):
        raise ValueError("Timestamp unavailable")
    if not case.support_received_at <= case.decision_at < known_at:
        raise ValueError("Lookahead or unreceived support")
    if not case.expected_sessions or tuple(x.at for x in case.bars) != case.expected_sessions:
        raise ValueError("Missing, extra or conflicting expected session bars")
    previous = case.decision_at
    for b in case.bars:
        if (not all(map(aware, (b.at, b.received_at))) or not previous < b.at <= b.received_at <= known_at
                or b.denomination != case.denomination or not _present(b.evidence)):
            raise ValueError("Out-of-order/unreceived bar or unverified denomination")
        o, h, low, c = map(positive, (b.open, b.high, b.low, b.close))
        if not low <= min(o, c) <= max(o, c) <= h:
            raise ValueError("Invalid verified OHLC")
        previous = b.at
    if not _present(case.charge_model_receipt) or case.base_exit_cost is None or case.overlay_exit_cost_upper_bound is None:
        raise ValueError("Reconciled charge-model evidence pending")
    if min(decimal(case.base_exit_cost), decimal(case.overlay_exit_cost_upper_bound)) < 0:
        raise ValueError("Invalid cost evidence")
    positive(case.entry)
    positive(case.units)


def _row(case, calibration, known_at):
    _validate(case, known_at)
    level = candidate_level(support=case.support, atr=case.atr, tick=case.tick, calibration=calibration)
    entry, units = map(positive, (case.entry, case.units))
    if level >= entry:
        raise ValueError("Initial stop not below frozen entry; separate existing-breach review required")
    last = positive(case.bars[-1].close)
    base_cost, overlay_cap = map(decimal, (case.base_exit_cost, case.overlay_exit_cost_upper_bound))
    notional = units * entry
    baseline = units * (last - entry) - base_cost
    hit = next((b for b in case.bars if decimal(b.low) <= level), None)
    if hit is None:
        low_pnl = high_pnl = baseline
        lower_mark = upper_mark = last
        kind, hit_at = "No range breach", None
    else:
        # Gap at the opening price is an upper execution mark; the daily low
        # is the lower observed-price mark. Non-gap ranges do not prove a fill
        # at the stop. Zero is *not* an assumed upper fee: use conservative
        # explicit charge cap on both bounds rather than inventing receipts.
        lower_mark = positive(hit.low)
        upper_mark = min(level, positive(hit.open))
        low_pnl = units * (lower_mark - entry) - overlay_cap
        high_pnl = units * (upper_mark - entry) - overlay_cap
        kind = "Opening gap" if decimal(hit.open) <= level else "Intraday range breach"
        hit_at = hit.at
    return {
        "case_id": case.case_id, "listing": case.listing, "level": str(level), "kind": kind,
        "hit_at": hit_at.isoformat() if hit_at else None,
        "lower_observed_mark": str(lower_mark), "upper_observed_mark": str(upper_mark),
        "baseline_net_return": str(baseline / notional),
        "overlay_lower_net_return": str(low_pnl / notional),
        "overlay_upper_net_return": str(high_pnl / notional),
        "lower_delta": str((low_pnl - baseline) / notional),
        "upper_delta": str((high_pnl - baseline) / notional),
        "false_exit_candidate": bool(hit and last > upper_mark),
        "missed_risk_candidate": bool(hit is None and last < entry),
        "source_receipts": [case.setup_receipt, case.entry_receipt, case.calendar_receipt,
                            case.action_window_receipt, case.charge_model_receipt, *[b.evidence for b in case.bars]],
    }


def compare_frozen_cohorts(*, market, development, holdout, candidates, known_at):
    """Explicit immutable split and comparable cases; never choose a winner.

    All candidates use the same input cohort. Missing one case blocks the
    comparison instead of silently optimizing on a different subset.
    No linked-cost case cannot count as a successful after-cost holdout.
    """
    development, holdout, candidates = tuple(development), tuple(holdout), tuple(candidates)
    if market not in ("india", "us") or not aware(known_at) or not development or not holdout or not candidates:
        raise ValueError("Separate non-empty frozen cohorts and explicit candidates required")
    cases = development + holdout
    if any(c.market != market for c in cases) or len({c.case_id for c in cases}) != len(cases):
        raise ValueError("Mixed markets or duplicate frozen case")
    if len({c.revision for c in candidates}) != len(candidates):
        raise ValueError("Duplicate candidate revision")
    if not all(c.expected_sessions and all(map(aware, c.expected_sessions)) and aware(c.decision_at) for c in cases):
        raise ValueError("Frozen session windows unavailable")
    if max(c.expected_sessions[-1] for c in development) >= min(c.decision_at for c in holdout):
        raise ValueError("Development and holdout overlap or are unordered")
    # Hash all evidence and numerical inputs, not just selected identifiers.
    from dataclasses import asdict
    canonical = json.dumps({"market": market, "known_at": known_at.isoformat(),
                            "development": [asdict(c) for c in development],
                            "holdout": [asdict(c) for c in holdout],
                            "candidates": [asdict(c) for c in candidates]}, sort_keys=True, default=str)
    result = {"market": market, "frozen_digest": hashlib.sha256(canonical.encode()).hexdigest(),
              "development_total": len(development), "holdout_total": len(holdout),
              "status": "Review only", "activation_eligible": False, "results": []}
    for candidate in candidates:
        item = {"candidate_revision": candidate.revision}
        for name, cohort in (("development", development), ("holdout", holdout)):
            rows, gaps = [], []
            for case in cohort:
                try:
                    rows.append(_row(case, candidate, known_at))
                except ValueError as exc:
                    gaps.append({"case_id": case.case_id, "reason": str(exc)})
            totals = None
            if not gaps:
                totals = {k: str(sum((decimal(row[k]) for row in rows), Decimal(0)) / len(rows))
                          for k in ("baseline_net_return", "overlay_lower_net_return", "overlay_upper_net_return",
                                    "lower_delta", "upper_delta")}
            item[name] = {"rows": rows, "gaps": gaps, "assessed": len(rows), "total": len(cohort),
                          "equal_case_mean": totals,
                          "false_exit_candidates": sum(r["false_exit_candidate"] for r in rows),
                          "missed_risk_candidates": sum(r["missed_risk_candidate"] for r in rows)}
            if gaps:
                result["status"] = "Evidence Pending"
        result["results"].append(item)
    return result
