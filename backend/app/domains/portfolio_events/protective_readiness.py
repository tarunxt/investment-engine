"""Read-only monitor diagnostics; no admission, provider calls or side effects."""
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation


def _utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime):
        raise ValueError("Unavailable timestamp")
    # SQLite test records may lose tzinfo; DB timestamps are stored in UTC.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _number(value):
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("Nonfinite number")
    return result


def observation_blocker(pos, level, row, now, *, monitor_enabled, contained):
    """Only a fresh stored observation for the current reviewed admission counts.

    Returning None means one observed trade, never continuous feed coverage.
    The worker is still the sole authority for producing trade observations.
    """
    if contained:
        return "Recovery containment prohibits the technical worker"
    if not monitor_enabled:
        return "Technical worker feature switch disabled"
    admission = (level.evidence or {}).get("runtime_admission")
    if not isinstance(admission, dict):
        return "Reviewed runtime admission missing"
    try:
        if (admission["owner"] != pos.user_id or admission["capture_key"] != pos.capture_key
                or _utc(admission["captured_at"]) != _utc(pos.captured_at)
                or _utc(admission["membership_until"]) != _utc(pos.membership_until)
                or not admission["membership_receipt"]
                or _number(row["units"]) <= 0 or _number(row["units"]) != _number(admission["units"])):
            return "Current membership receipt or quantity requires reconciliation"
        if not _utc(pos.captured_at) <= now < _utc(pos.membership_until):
            return "Current membership receipt expired or invalid"
        if (not level.evidence.get("validation_receipt")
                or not level.evidence.get("entitlement_receipt")
                or not level.policy_revision or _number(level.level) <= 0):
            return "Validated policy or entitlement receipt missing"
        if not _utc(admission["valid_from"]) <= now < _utc(admission["valid_until"]):
            return "Reviewed policy or entitlement expired"
        feed = admission["feed"]
        if (pos.market == "india" and feed != "upstox-exchange-trade"
                or pos.market == "us" and (feed != "alpaca-iex-trade" or not admission["eligible_iex_conditions"])
                or pos.market not in ("india", "us")):
            return "Existing free trade feed not qualified for this market"
        if (not admission["calendar_receipt"] or _utc(admission["calendar_known_at"]) > now
                or not _utc(admission["session_open"]) <= now < _utc(admission["session_close"])):
            return "Current reviewed regular-session receipt unavailable"
        if (not pos.last_valid_until or not pos.last_checked_at or not pos.last_observed_at
                or not pos.last_trade_key
                or pos.status not in ("Above level", "Near level", "Breach", "Coverage limited")):
            return "No current qualified trade observation"
        observed, checked = _utc(pos.last_observed_at), _utc(pos.last_checked_at)
        max_age = _number(admission["max_age_seconds"])
        if not (0 < max_age <= 45 and _utc(admission["session_open"]) <= observed <= checked <= now
                and observed >= _utc(level.effective_at)
                and Decimal(str((now - observed).total_seconds())) <= max_age
                and now < _utc(pos.last_valid_until)):
            return "Qualified trade observation expired or inconsistent"
        if _number(pos.last_price) <= 0:
            return "Stored trade price invalid"
        _number(pos.last_distance)
    except (KeyError, TypeError, ValueError, InvalidOperation, AttributeError, OverflowError):
        return "Incomplete or malformed reviewed admission/observation"
    return None


def summarize(projection, *, monitor_enabled, contained, current_levels, observations):
    """Report separately current reviewed levels and fresh observations.

    No claim of active continuous coverage is made without independent worker
    acceptance. A zero-row roster also cannot establish all-clear.
    """
    total = projection.get("expected_holdings", len(projection["rows"]))
    reconciled = projection.get("reconciled_holdings", sum(bool(r.get("identity")) for r in projection["rows"]))
    reasons = []
    if contained:
        reasons.append("Recovery containment prohibits the technical worker.")
    if not monitor_enabled:
        reasons.append("Technical worker feature switch disabled.")
    if not projection["capture_valid"]:
        reasons.append("Current saved holdings capture unavailable.")
    elif reconciled < total:
        reasons.append(f"{total - reconciled}/{total} holding identities unresolved.")
    if current_levels < total:
        reasons.append(f"{current_levels}/{total} exact current reviewed levels saved; missing levels require validated setup, tick, policy and lifecycle evidence.")
    if observations < total or not observations:
        reasons.append(f"{observations}/{total} fresh qualified trade observations; current session, entitlement and worker delivery require verification.")
    if projection.get("market") == "us":
        reasons.append("IEX observations do not establish consolidated US market coverage.")
    reasons.append("Continuous worker coverage and incident delivery are not established by stored observations.")
    projection["technical"].update(status="Partial" if observations else "Blocked", assessed=observations,
        blocker=" ".join(reasons), current_reviewed_levels=current_levels, fresh_observations=observations,
        worker_enabled=monitor_enabled, recovery_contained=contained)
