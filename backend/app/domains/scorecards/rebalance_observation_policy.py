"""Explicitly bounded research admission, independent of production promotion."""
import os


MARKER = "rebalance_observation_id"
MAX_CASE_PAISE = 100_000
MAX_CAMPAIGN_PAISE = 10_000_000


def campaign_limit(owner):
    if os.getenv("CREDX_REBALANCE_OBSERVATION_ENABLED", "1") != "1":
        return None
    owners = os.getenv("CREDX_REBALANCE_OBSERVATION_OWNERS", "").split(",")
    raw = os.getenv("CREDX_REBALANCE_OBSERVATION_TOTAL_MAX_PAISE", "")
    if str(owner) not in {item.strip() for item in owners} or not raw.isascii() or not raw.isdecimal() or len(raw) > 8:
        return None
    cap = int(raw)
    return cap if 0 < cap <= MAX_CAMPAIGN_PAISE else None


def job_marker(job):
    context = getattr(job, "request_context_json", None)
    part = context.get("scorecard_batch") if isinstance(context, dict) else None
    if isinstance(part, dict) and MARKER in part:
        return True, part[MARKER]
    return False, None
