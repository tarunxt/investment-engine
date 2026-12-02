"""Admit and validate one bounded, server-assigned Threats model call."""

from math import isfinite
from time import time

from app.domains.ai_providers.base import FROZEN_THREATS_TIMEOUT_SECONDS, FrozenThreatsRequest


def request_for_batch(batch):
    if not batch or batch.get("card") != "threats" or batch.get("threat_protocol") != 1:
        return None
    from app.domains.scorecards.threat_coverage import CODES
    from app.domains.scorecards.threat_protocol import response_schema

    targets = batch.get("threat_targets")
    if not isinstance(targets, dict) or not targets or set(targets) != set(batch.get("listings", ())):
        raise ValueError("Invalid frozen Threats assignments. No model request sent.")
    if any(not isinstance(categories, list) or not categories or
           any(category not in CODES for category in categories) or
           len(categories) != len(set(categories)) for categories in targets.values()):
        raise ValueError("Invalid frozen Threats categories. No model request sent.")

    timeout = FROZEN_THREATS_TIMEOUT_SECONDS
    deadline = batch.get("threat_deadline")
    if deadline is not None:
        if type(deadline) not in {int, float} or not isfinite(deadline):
            raise ValueError("Invalid frozen Threats deadline. No model request sent.")
        timeout = min(timeout, deadline - time())
        if timeout <= 0:
            raise ValueError("Threats analysis deadline expired. No model request sent.")

    assigned = sum(len(categories) for categories in targets.values())
    return FrozenThreatsRequest(
        max_output_tokens=min(4096, max(1024, 256 + 240 * assigned)),
        schema=response_schema(),
        timeout_seconds=timeout,
    )


def validate_response(content, batch, response, request):
    from app.domains.scorecards.threat_protocol import parse_records

    targets = batch["threat_targets"]
    accepted, issues = parse_records(content, targets)
    assigned = sum(len(categories) for categories in targets.values())
    returned = len(accepted)
    finish_reason = response.finish_reason
    metadata = {
        "version": 1, "assigned": assigned, "returned": returned,
        "validation_issues": len(issues), "max_output_tokens": request.max_output_tokens,
        "tools_enabled": False, "actual_model": response.model,
        "finish_reason": finish_reason[:128] if isinstance(finish_reason, str) else None,
    }
    notice = None
    if returned != assigned or issues:
        notice = f"Threats received {returned}/{assigned} valid assigned category decisions"
    return returned, notice, metadata
