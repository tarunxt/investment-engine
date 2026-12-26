"""Lossless in-row rotation for old, sanitized workflow events.

No row IDs, audit artifacts or provider attempts are deleted. Recent completed
runs and every non-completed run remain hot. The envelope preserves the
structured filter fields; the authenticated reader decompresses the detail
before rendering or searching it. Never migrate legacy/unprojected payloads.
"""
import base64
import gzip
from hashlib import sha256
import io
import json
import os

from .log_safety import safe_details

ENCODING = "gzip-json-v1"
FILTER_KEYS = ("schema_version", "status", "error_type", "error_code", "http_status",
               "provider", "requested_provider", "actual_provider", "retry", "attempt")
MIN_BYTES = 1024
MAX_UNPACK_BYTES = 65536


def _bounded_setting(name, default, low, high):
    try:
        return max(low, min(high, int(os.environ.get(name, str(default)))))
    except ValueError:
        return default


def hot_runs():
    return _bounded_setting("CREDX_RUN_LOG_HOT_RUNS", 5, 5, 100)


def _encoded(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode()


def pack(details):
    if not isinstance(details, dict) or details.get("schema_version") != 2 or safe_details(details) != details:
        return None
    raw = _encoded(details)
    if not MIN_BYTES <= len(raw) <= MAX_UNPACK_BYTES:
        return None
    envelope = {key: details[key] for key in FILTER_KEYS if key in details}
    envelope.update(archive_encoding=ENCODING, archive_bytes=len(raw), archive_sha256=sha256(raw).hexdigest(),
                    archive_payload=base64.b64encode(gzip.compress(raw, compresslevel=6, mtime=0)).decode("ascii"))
    # Ignore small/uncompressible results; never trade space for extra writes.
    return envelope if len(_encoded(envelope)) <= len(raw) * .75 else None


def unpack(details):
    if not isinstance(details, dict) or details.get("archive_encoding") != ENCODING:
        return details
    payload = details.get("archive_payload", "")
    if not isinstance(payload, str) or len(payload) > 2 * MAX_UNPACK_BYTES:
        raise ValueError("Archived run event payload exceeds bound")
    with gzip.GzipFile(fileobj=io.BytesIO(base64.b64decode(payload, validate=True))) as stream:
        raw = stream.read(MAX_UNPACK_BYTES + 1)
    if (len(raw) > MAX_UNPACK_BYTES or len(raw) != details.get("archive_bytes")
            or sha256(raw).hexdigest() != details.get("archive_sha256")):
        raise ValueError("Archived run event checksum or length mismatch")
    value = json.loads(raw)
    if not isinstance(value, dict) or value.get("schema_version") != 2:
        raise ValueError("Archived run event schema mismatch")
    return value


def matches_search(details, event_type, stage, needle):
    """The caller has already applied owner, stage, time and exact filters."""
    value = unpack(details)
    return needle in event_type.lower() or needle in (stage or "").lower() or needle in json.dumps(value, ensure_ascii=True).lower()


async def rotate(db, *, after_id=0):
    """One bounded, transaction-owned pass; safe to retry after worker restart.

    Rank completed runs per owner and market, keep at least five uncompressed.
    Lock candidate workflow/event rows where supported. A late event retains its
    own timestamp and ID. Hot/failed/active audits and provider rows are untouched.
    """
    from sqlalchemy import String, cast, func, select
    from .models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowEvent as Event

    ranked = select(Workflow.id.label("workflow_id"), func.row_number().over(
        partition_by=(Workflow.user_id, Workflow.portfolio),
        order_by=(Workflow.completed_at.desc(), Workflow.id.desc())).label("position")
    ).where(Workflow.status == "completed", Workflow.completed_at.is_not(None)).subquery()
    maximum = _bounded_setting("CREDX_RUN_LOG_ROTATE_BATCH", 50, 1, 100)
    query = select(Event).join(Workflow, Workflow.id == Event.workflow_id).join(
        ranked, ranked.c.workflow_id == Workflow.id
    ).where(ranked.c.position > hot_runs(), Workflow.status == "completed",
            Event.id > after_id, cast(Event.details["schema_version"].as_string(), String) == "2",
            Event.details["archive_encoding"].as_string().is_(None),
            func.length(cast(Event.details, String)) >= MIN_BYTES
    ).order_by(Event.id).limit(maximum).with_for_update(of=(Event, Workflow), skip_locked=True)
    rows = list(await db.scalars(query))
    count, saved_bytes = 0, 0
    for row in rows:
        archived = pack(row.details)
        if archived is None:
            continue
        if unpack(archived) != row.details:
            raise ValueError("Run event rotation round-trip mismatch")
        saved_bytes += len(_encoded(row.details)) - len(_encoded(archived))
        row.details = archived
        count += 1
    return {"checked": len(rows), "rotated": count, "logical_bytes_saved": saved_bytes,
            "next_after": rows[-1].id if len(rows) == maximum else 0}


async def restore(db, *, after_id=0):
    """Bounded reverse rotation for rollback to readers predating the codec."""
    from sqlalchemy import select
    from .models import AutoRebalanceWorkflowEvent as Event

    maximum = _bounded_setting("CREDX_RUN_LOG_ROTATE_BATCH", 50, 1, 100)
    rows = list(await db.scalars(select(Event).where(
        Event.id > after_id, Event.details["archive_encoding"].as_string() == ENCODING
    ).order_by(Event.id).limit(maximum).with_for_update(skip_locked=True)))
    for row in rows:
        row.details = unpack(row.details)
    return {"restored": len(rows), "next_after": rows[-1].id if len(rows) == maximum else 0}
