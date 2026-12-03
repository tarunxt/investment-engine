from datetime import timedelta
import hashlib
import json

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.domains.bottom_fishing import bulk_delivery, bulk_screen
from app.domains.bottom_fishing.evidence_models import BottomFishingSessionInput
from app.domains.scorecards.us_market_sessions import session_schedule
from test_bulk_bottom_fishing_us import CLOSE, REVERSAL, SESSION, document, history


def deliver(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload).encode()
    path.write_bytes(raw)
    path.with_suffix(".sha256").write_text(hashlib.sha256(raw).hexdigest())


@pytest.mark.asyncio
async def test_shadow_activation_correction_and_durable_reuse(document, monkeypatch, tmp_path):
    for name, value in {"ROOT": str(tmp_path), "US_SOURCES": "fixture", "US_ACTIVE": "1"}.items():
        monkeypatch.setenv("BOTTOM_FISHING_BULK_" + name, value)
    delivery = bulk_delivery.configured("us")
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(BottomFishingSessionInput.__table__.create)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        calendar = session_schedule(SESSION)
        now = CLOSE + timedelta(minutes=20)
        monkeypatch.setattr(bulk_screen, "now_utc", lambda: now)
        async with sessions() as db:
            request = await bulk_screen.freeze(db, None, "us", now, calendar=calendar)
            initial = await bulk_screen.current(db, "us", request, now)
        assert initial["status"] == "awaiting_data" and not initial["can_run"]
        snapshot = tmp_path / "us" / SESSION.isoformat() / "fixture.json"
        deliver(snapshot, document)
        await bulk_screen.publish(sessions, delivery, "us", request, calendar, now)
        async with sessions() as db:
            shadow = await bulk_screen.current(db, "us", request, now)
        assert shadow["status"] == "partial" and not shadow["can_run"]

        pack = dict(schema_version=1, market="us", source="fixture", reference_source="independent",
                    rule_hash=request["rule_hash"], verified_archive_sessions={"US": 400},
                    archive_receipt_sha256="c" * 64, comparisons=[
                        dict(session=day.isoformat(), compared=100, unresolved=0, mismatches=0,
                             reference_sha256="a" * 64, candidate_sha256="b" * 64,
                             available_at=(close + timedelta(minutes=20)).isoformat())
                        for day, close in calendar[-11:-1]
                    ])
        proof = bulk_delivery.qualification_path(delivery, "us", "fixture", request["rule_hash"])
        deliver(proof, pack)
        await bulk_screen.publish(sessions, delivery, "us", request, calendar, now)
        first = await bulk_screen.workflow_output(sessions, 1, "us", request)
        assert first["can_run"] and first["report"]["total"] == 0
        assert first["report"]["publication_service_level"]["phase"] == "on_time"

        now += timedelta(minutes=10)
        document["available_at"] = now.isoformat()
        document["rows"][-1]["prices"] = history(REVERSAL)
        missing = document["rows"][-2]["prices"][-1].pop("adjusted_close")
        deliver(snapshot, document)
        await bulk_screen.publish(sessions, delivery, "us", request, calendar, now)
        partial = await bulk_screen.workflow_output(sessions, 1, "us", request)
        assert not partial["can_run"] and partial["report"]["rows"] == [] and partial["report"]["deferred"]
        assert partial["report"]["last_verified"]["revision"] == first["report"]["edition"]["revision"]

        now += timedelta(minutes=20)
        document["available_at"] = now.isoformat()
        document["rows"][-2]["prices"][-1]["adjusted_close"] = missing
        deliver(snapshot, document)
        await bulk_screen.publish(sessions, delivery, "us", request, calendar, now)
        corrected = await bulk_screen.workflow_output(sessions, 1, "us", request)
        assert corrected["report"]["total"] == 1
        assert corrected["report"]["edition"]["revision"] != first["report"]["edition"]["revision"]
        assert corrected["report"]["publication_service_level"] == first["report"]["publication_service_level"]
        snapshot.unlink()
        await bulk_screen.publish(sessions, delivery, "us", request, calendar, now)
        assert await bulk_screen.workflow_output(sessions, 1, "us", request) == corrected
    finally:
        await engine.dispose()


def test_checksum_prevents_accepting_partially_replaced_file(document, tmp_path):
    path = tmp_path / "us" / SESSION.isoformat() / "fixture.json"
    deliver(path, document)
    path.write_text("{}")
    delivery = bulk_delivery.Delivery(tmp_path, ("fixture",), active=True)
    with pytest.raises(ValueError, match="checksum"):
        bulk_delivery.load_snapshot(delivery, "us", "fixture", CLOSE, CLOSE + timedelta(minutes=45))
