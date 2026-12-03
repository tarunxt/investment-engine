from datetime import datetime, timedelta

import pytest

from app.domains.bottom_fishing import archive_calendar, close_service_level as slo, store
from test_auto_rebalance_audit_durability import audit_db, anyio_backend


STAMP = datetime.fromisoformat("2026-12-02T15:35:00+05:30")


def test_regular_close_follows_exchange_auction_and_special_close_is_preserved():
    old = datetime.fromisoformat("2026-07-31T15:30:00+05:30")
    before = datetime.fromisoformat("2026-12-04T15:30:00+05:30")
    cutoff = datetime.fromisoformat("2026-12-07T15:30:00+05:30")
    special = datetime.fromisoformat("2026-11-08T15:35:00+05:30")
    assert archive_calendar.official_close(old) == old
    assert archive_calendar.official_close(before) == before.replace(minute=35)
    assert archive_calendar.official_close(cutoff) == cutoff.replace(minute=45)
    assert archive_calendar.official_close(special) == special
    assert archive_calendar.available_at(cutoff) == cutoff.replace(minute=50)
    result = slo.describe({}, cutoff, cutoff, signature="a", ready=False)
    assert result["target_at"] == "2026-12-07T16:30:00+05:30"


def complete(report, signatures):
    return set(signatures) <= set(report.get("verified", []))


def test_publication_records_first_success_per_discovery_and_alerts_once(caplog):
    def describe(edition, minutes, ready=False):
        return slo.describe(edition, STAMP, STAMP + timedelta(minutes=minutes), signature="a", ready=ready)

    assert describe({}, 44)["phase"] == "collecting"
    assert describe({}, 45)["phase"] == "retrying"
    assert describe({}, 90)["phase"] == "deadline_missed"
    assert describe({}, 40, ready=True)["phase"] == "verified"
    first = {"edition_id": "edition", "revision": 1, "verified": ["a"]}
    slo.record(first, {}, STAMP, STAMP + timedelta(minutes=45), ["a", "b"], complete)
    assert describe(first, 46, ready=True)["phase"] == "on_time"

    replay = {"edition_id": "edition", "revision": 2, "verified": []}
    slo.record(replay, first, STAMP, STAMP + timedelta(minutes=91), ["a", "b"], complete)
    assert describe(replay, 91)["phase"] == "deadline_missed"
    assert replay["first_verified_at"] == first["first_verified_at"]
    assert replay["publication_deadline_alerted"] is True

    final = {"edition_id": "edition", "revision": 3, "verified": ["a", "b"]}
    slo.record(final, replay, STAMP, STAMP + timedelta(minutes=102), ["a", "b"], complete)
    assert final["first_verified_at"]["a"] == (STAMP + timedelta(minutes=45)).isoformat()
    assert final["first_verified_at"]["b"] == (STAMP + timedelta(minutes=102)).isoformat()
    assert caplog.text.count("missed close +90m") == 1


@pytest.mark.anyio
async def test_dashboard_batch_only_returns_latest_requested_receipts_for_owner(audit_db):
    async with audit_db.sessions() as db:
        for user, action, value in [(7, store.REVIEW, 1), (7, store.CYCLE, 2), (8, store.REVIEW, 3),
                                    (7, store.REVIEW, 4), (7, store.MANUAL, 5), (8, store.CYCLE, 6)]:
            store.append(db, user, action, {"value": value})
        await db.commit()
        selected = await store.latest_dashboard_receipts(db, 7, [store.REVIEW, store.CYCLE, store.LIVE])
    assert {action: receipt for action, (_, receipt) in selected.items()} == {
        store.CYCLE: {"value": 2}, store.REVIEW: {"value": 4},
    }
