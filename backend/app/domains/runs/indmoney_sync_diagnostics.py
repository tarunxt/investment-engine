"""Exact, owner-scoped sync diagnostics without rewriting historical captures."""
from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy import select

from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot


def stamp(value):
    try:
        value = datetime.fromisoformat(value) if isinstance(value, str) else value
        if not isinstance(value, datetime):
            return None
        # SQLite (offline tests) returns naive UTC for timezone columns.
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def capture_at(summary):
    value = (summary or {}).get("portfolio_snapshot_at")
    # A workflow receipt must carry an explicit offset. It may not be inferred
    # from the stage finish time, which is a different event.
    try:
        parsed = datetime.fromisoformat(value)
        return stamp(parsed) if parsed.tzinfo is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


async def read_diagnostics(db, owner, summaries):
    times = {when for summary in summaries if (when := capture_at(summary)) is not None}
    if not times:
        return {}
    matches = defaultdict(list)
    model = IndMoneyUsPortfolioSnapshot
    rows = (await db.execute(select(model.id, model.captured_at, model.parse_status,
                                    model.parse_warnings, model.holdings_count,
                                    model.reported_holdings_count).where(
        model.user_id == owner, model.captured_at.in_(times)))).all()
    for row in rows:
        matches[stamp(row.captured_at)].append(row)
    result = {}
    for when, candidates in matches.items():
        if len(candidates) != 1:
            continue  # Timestamp ties are not a verified snapshot identity.
        row = candidates[0]
        if row.parse_status != "partial":
            continue
        warnings = [text.strip() for text in (row.parse_warnings or ())
                    if isinstance(text, str) and text.strip()]
        if warnings:
            result[when] = {
                "partial_notice": "\n".join(warnings),
                "sync_diagnostic_snapshot_id": row.id,
                "sync_diagnostic_source": "saved_indmoney_snapshot",
            }
    return result


def enrich(summary, diagnostics):
    # Retain any diagnostics already frozen by the original workflow.
    if (summary or {}).get("partial_notice"):
        return summary
    return {**(summary or {}), **diagnostics.get(capture_at(summary), {})}
