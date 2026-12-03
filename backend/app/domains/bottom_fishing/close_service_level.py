"""Measure closing publication from the exchange timestamp and the saved verification."""

from datetime import datetime, timedelta
import logging

from .archive_calendar import official_close

TARGET = timedelta(minutes=45)
DEADLINE = timedelta(minutes=90)
log = logging.getLogger(__name__)


def describe(edition, stamp, now, *, signature, ready):
    close = official_close(stamp)
    target, deadline = close + TARGET, close + DEADLINE
    first = edition.get("first_verified_at", {}).get(signature)
    measured = datetime.fromisoformat(first) if first else None
    if ready and measured:
        phase = "on_time" if measured <= target else "recovered" if measured <= deadline else "late"
    elif ready:
        phase = "verified"
    elif now >= deadline:
        phase = "deadline_missed"
    else:
        phase = "retrying" if now >= target else "collecting"
    return dict(target_at=target.isoformat(), deadline_at=deadline.isoformat(),
                first_verified_at=first, phase=phase)


def record(output, prior, stamp, finished, signatures, complete):
    first_verified = dict(prior.get("first_verified_at", {}))
    for signature in signatures:
        if complete(output, [signature]):
            # A prior pre-instrumentation success has its original receipt time.
            earlier = prior.get("finished_at") if complete(prior, [signature]) else None
            first_verified.setdefault(signature, earlier or finished.isoformat())
    output["first_verified_at"] = first_verified
    if prior.get("publication_deadline_alerted"):
        output["publication_deadline_alerted"] = True
    elif finished >= official_close(stamp) + DEADLINE and any(
        describe(output, stamp, finished, signature=signature, ready=complete(output, [signature]))["phase"]
        in {"deadline_missed", "late"} for signature in signatures
    ):
        log.warning("Bottom Fishing missed close +90m edition=%s revision=%s coverage=%s",
                    output["edition_id"], output["revision"], output.get("report", {}).get("query_coverage", {}))
        output["publication_deadline_alerted"] = True
