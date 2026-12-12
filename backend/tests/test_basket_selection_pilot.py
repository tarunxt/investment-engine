from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.domains.scorecards import basket_selection_pilot as pilot


def test_admission_requires_an_explicit_owner_market_pair(monkeypatch):
    monkeypatch.delenv(pilot.ALLOWLIST, raising=False)
    assert not pilot.explicitly_enabled(7, "india")
    monkeypatch.setenv(pilot.ALLOWLIST, "7:india,8:indmoney_us,*:india")
    assert pilot.explicitly_enabled(7, "india")
    assert pilot.explicitly_enabled(8, "indmoney_us")
    assert not pilot.explicitly_enabled(7, "indmoney_us")
    assert not pilot.explicitly_enabled(123, "india")


def test_listing_lookup_accepts_only_the_final_or_a_captured_matching_venue():
    rows = [{"listing": "NSE:EXAMPLE"}]
    dual_venues = {"NSE:EXAMPLE": {"listings": ["NSE:EXAMPLE", "BSE:EXAMPLE"]}}
    assert pilot.contains_listing(rows, dual_venues, "NSE:EXAMPLE")
    assert pilot.contains_listing(rows, dual_venues, "BSE:EXAMPLE")
    assert not pilot.contains_listing(rows, dual_venues, "NYSE:EXAMPLE")
    assert not pilot.contains_listing([], dual_venues, "BSE:EXAMPLE")


@pytest.mark.asyncio
async def test_approved_scope_still_requires_latest_og_final_and_replay_evidence(monkeypatch):
    from app.domains.scorecards import chart_risk_replay

    monkeypatch.setenv(pilot.ALLOWLIST, "7:india")
    final = SimpleNamespace(id=27, data={"revision_id": 11}, result_json={"rows": []}, row=SimpleNamespace(workflow_id=3))
    db = SimpleNamespace(scalar=AsyncMock(return_value=SimpleNamespace(id=3)))
    latest = AsyncMock(return_value=final)
    revision = AsyncMock(return_value=SimpleNamespace(manifest={"strategy": "og"}))
    replay = AsyncMock(return_value=False)
    monkeypatch.setattr(pilot.storage, "latest_final", latest)
    monkeypatch.setattr(pilot.storage, "lookup", revision)
    monkeypatch.setattr(chart_risk_replay, "verified_basket_pilot_gate", replay)

    assert await pilot.admitted_final(db, 7, "indmoney_us", 15, 27) is None
    db.scalar.assert_not_awaited()
    assert await pilot.admitted_final(db, 7, "india", 15, 26) is None
    replay.assert_not_awaited()
    assert await pilot.admitted_final(db, 7, "india", 15, 27) is None
    replay.assert_awaited_once_with(db, 7, "india")
    replay.return_value = True
    assert await pilot.admitted_final(db, 7, "india", 15, 27) is final
    revision.return_value.manifest["strategy"] = "bfs"
    assert await pilot.admitted_final(db, 7, "india", 15, 27) is None


@pytest.mark.asyncio
async def test_manual_override_records_an_owned_preview_audit_once(monkeypatch):
    user = SimpleNamespace(id=8)
    final = SimpleNamespace(id=27, result_json={"rows": [{"listing": "NASDAQ:UAL"}]}, row=SimpleNamespace(workflow_id=3))
    admission = AsyncMock(return_value=final)
    record = Mock()
    monkeypatch.setattr(pilot, "admitted_final", admission)
    monkeypatch.setattr(pilot, "record", record)
    db = SimpleNamespace(scalar=AsyncMock(return_value=None), commit=AsyncMock())
    body = pilot.PilotOverride(observation_id=uuid4(), listing="NASDAQ:UAL")
    outcome = await pilot.override("indmoney_us", 15, 27, body, user, db)
    assert outcome == {"recorded": True}
    admission.assert_awaited_once_with(db, 8, "indmoney_us", 15, 27, lock=True)
    facts = {"listing": "NASDAQ:UAL", "final_id": 27, "policy_version": pilot.VERSION}
    record.assert_called_once_with(db, 3, pilot.OVERRIDE_EVENT, "basket", observation_id=str(body.observation_id), **facts)
    db.scalar.return_value = SimpleNamespace(event_type=pilot.OVERRIDE_EVENT, details=facts)
    assert await pilot.override("indmoney_us", 15, 27, body, user, db) == outcome
    assert record.call_count == 1
    db.scalar.return_value.details = {**facts, "listing": "NASDAQ:OTHER"}
    with pytest.raises(HTTPException) as error:
        await pilot.override("indmoney_us", 15, 27, body, user, db)
    assert error.value.status_code == 409
