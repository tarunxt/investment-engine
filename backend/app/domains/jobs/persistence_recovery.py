"""Only replay database operations with an explicit idempotency boundary.

A returned normalized provider response is not a validated/published job output.
No function in this module calls (or schedules) a provider.
"""
from dataclasses import asdict
from hashlib import sha256
import json
from time import sleep, time

from sqlalchemy.exc import DBAPIError

RECEIPTS = "paid_response_receipts"
PRIVATE_PAYLOAD = "_private_paid_response_payload"
FINAL_WRITE = "terminal_write_id"
MAX_DB_ATTEMPTS = 3


def disconnected(exc):
    # SQLAlchemy's dialect has already invalidated the broken connection/pool.
    # Do not classify arbitrary OperationalErrors, TLS verification errors or
    # application/constraint errors as reconnectable.
    return isinstance(exc, DBAPIError) and exc.connection_invalidated


def retry_db(operation, *, reset=lambda: None, pause=sleep):
    """Retry an idempotent read or explicitly reconciled write, never generation."""
    for attempt in range(MAX_DB_ATTEMPTS):
        try:
            return operation()
        except DBAPIError as exc:
            if not disconnected(exc):
                raise
            reset()
            if attempt + 1 == MAX_DB_ATTEMPTS:
                raise
            pause(0.15 * (attempt + 1))


def returned_receipt(receipt_id, response):
    payload = asdict(response)
    digest = sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                               allow_nan=False).encode()).hexdigest()
    return {"id": receipt_id, "sha256": digest, "state": "returned_unvalidated",
            "tokens_in": response.tokens_in, "tokens_out": response.tokens_out,
            "estimated_cost": response.cost, PRIVATE_PAYLOAD: payload}


def without_receipt_payloads(claim):
    """Validated terminal response is already stored on Job; keep receipt identity."""
    return {**claim, RECEIPTS: [
        {key: value for key, value in receipt.items() if key != PRIVATE_PAYLOAD}
        for receipt in claim.get(RECEIPTS, [])
    ]}


def paid_recovery_projection(job):
    """Read-only status; cannot promote an unvalidated response or authorize replay."""
    from app.domains.runs.run_identity import analysis_run_identity
    identity = analysis_run_identity(job)
    if identity.stage != "swing" or identity.market not in {"india", "us"}:
        return None
    metadata = job.runtime_metadata_json or {}
    claim = metadata.get("execution_claim") or {}
    receipts = claim.get(RECEIPTS, [])
    validation = metadata.get("deterministic_output") or {}
    failure = metadata.get("failure_diagnostics") or {}
    error = str(job.error_message or "")
    db_error = ("SSL connection has been closed unexpectedly" in error
                or "Database connection interrupted" in error
                or "sqlalchemy.exc.OperationalError" == failure.get("exception_type"))
    if getattr(job.status, "value", job.status) == "completed":
        return {"state": "published", "automatic_replay": False} if receipts else None
    expiry = claim.get("expires_at")
    expired_paid = (claim.get("state") == "owned" and claim.get("provider_started") is True
                    and type(expiry) in (int, float) and expiry <= time())
    if claim.get("state") != "reconciliation_needed" and not expired_paid and not db_error:
        return None
    response = job.response
    matching = isinstance(response, str) and bool(response) and (
        validation.get("response_hash") == sha256(response.encode()).hexdigest())
    observed = bool(receipts) or bool((claim.get("progress") or {}).get("provider_call_returned_at"))
    coverage = (validation.get("coverage") or {}) if matching else {}
    return {
        "state": ("saved_response_review_required" if matching and observed else
                  "returned_receipt_review_required" if receipts else "receipt_unverified"),
        "automatic_replay": False,
        "original_status": getattr(job.status, "value", job.status),
        "response_hash_verified": bool(matching),
        "validated_rows": coverage.get("validated_rows"),
        "source_rows": coverage.get("source_rows"),
        "safe_to_render": validation.get("safe_to_render") if matching else None,
    }
