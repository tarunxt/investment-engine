"""A replay is reproducible and cannot treat an opening mark as an order fill."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.domains.portfolio_events.risk_models import PortfolioRiskSnapshot
from app.domains.scorecards import chart_risk_replay as replay, storage
from app.domains.scorecards.technical_outcome_models import TechnicalOutcomeBatch
from app.domains.scorecards import technical_outcome_evidence as evidence
from app.domains.scorecards.universe import digest
from test_auto_rebalance_audit_durability import anyio_backend, audit_db
from test_technical_outcome_backfill import NOW, fixture_row, quotes, reference


@pytest.mark.anyio
async def test_owned_replay_separates_opening_gap_and_position_exposure(audit_db):
    schedule, listing, identity = reference(True)
    dates = list(schedule)
    close = datetime.fromisoformat(schedule[dates[0]]).astimezone(timezone.utc)
    cutoff = close + timedelta(hours=17)
    row = fixture_row(True, schedule, listing, identity)
    decision = evidence.freeze(row, us=True)
    points = {dates[0]: (95, 100), dates[1]: (96, 94.2), dates[5]: (94, 92), dates[-1]: (90, 95)}
    marks = evidence.outcome(decision, schedule, quotes(True, schedule, listing, identity, points, NOW),
                             None, us=True, observed_at=NOW)
    stocks = [{"listing": listing, "identity": identity, "units": 2,
               "csv_inputs": {"tight-base:10": {"match_tier": "strict"}}}]
    async with audit_db.sessions.begin() as db:
        await (await db.connection()).run_sync(PortfolioRiskSnapshot.__table__.create)
        workflow = storage.Workflow(user_id=7, portfolio="indmoney_us", sequence=54,
                                    label="US replay", status="completed")
        db.add(workflow)
        await db.flush()
        manifest = {"owner_id": 7, "portfolio": "indmoney_us", "sequence": 54, "strategy": "og", "stocks": stocks,
                    "currency": "USD", "snapshot_id": 1, "snapshot_at": close.isoformat(), "as_of": cutoff.isoformat()}
        revision = await storage.append(db, workflow.id, "revision", "inputs",
                                        {"digest": digest(manifest), "manifest": manifest})
        attempt = await storage.append(db, workflow.id, "attempt", "technical",
                                       {"card": "technical", "result": {"rows": [row]}}, revision_id=revision.id)
        final = await storage.append(db, workflow.id, "final", "published", {"result": {
            "sequence": 54, "revision_id": revision.id, "manifest_hash": revision.digest,
            "attempts": {"technical": attempt.id}, "rows": [{"listing": listing}],
        }}, revision_id=revision.id)
        final.row.created_at = cutoff
        db.add(TechnicalOutcomeBatch(attempt_id=attempt.id, status="complete", next_check_at=NOW,
                                     observations={listing: marks}))
        for suffix, owner, day, time in (
            ("verified", 7, dates[1], cutoff - timedelta(minutes=15)),
            ("late", 7, dates[0], cutoff + timedelta(seconds=1)),
            ("other", 8, dates[1], cutoff - timedelta(minutes=1)),
        ):
            db.add(PortfolioRiskSnapshot(
                version=suffix, user_id=owner, market="us", capture_key="1", captured_at=close,
                cutoff=time, session_date=datetime.fromisoformat(day).date(), kind="preopen", slot="open",
                payload={"holdings": stocks, "overnight": [{"listing": listing, "status": suffix,
                    "received_at": time.isoformat(), "earliest_execution_at": (time + timedelta(hours=1)).isoformat(),
                }]},
            ))
        receipt = replay.EntryReviewReceipt(
            observation_id=uuid4(), final_id=final.id, rows=[
                replay.EntryReviewObservation(listing=listing, status="deferred", reason_code="price-above-cap")
            ],
        )

    async with audit_db.sessions() as db:
        assert (await replay.save_entry_review(db, 7, "indmoney_us", 54, receipt))["recorded"]
        assert (await replay.save_entry_review(db, 7, "indmoney_us", 54, receipt))["recorded"]
        left = await replay.report(db, 7, "indmoney_us", 54)
        right = await replay.report(db, 7, "indmoney_us", 54)
        assert left == right
        assert left["coverage"] == {"listings": 1, "sourced": 1, "outcomes": {"1": 1, "5": 1, "20": 1},
                                    "overnight": 1, "held_risk": 0, "entry_timing": 1,
                                    "ready": 0, "sourced_ready": 0, "ready_with_outcomes": 0, "wait": 1}
        stock = left["rows"][0]
        assert stock["attribution_signal"]["label"] == "verified"
        assert stock["gap_amount"] == pytest.approx(-8)
        assert stock["gross_loss_after_open"] == pytest.approx(3.6)
        assert stock["execution_status"] == "unverified"
        assert not await replay.verified_basket_pilot_gate(db, 7, "indmoney_us")
        with pytest.raises(HTTPException, match="Workflow not found"):
            await replay.report(db, 8, "indmoney_us", 54)


def test_replay_rejects_a_future_price_receipt_and_retrospective_decision():
    schedule, listing, identity = reference(True)
    row = fixture_row(True, schedule, listing, identity)
    frozen = evidence.freeze(row, us=True)
    assert replay.original_decision(row, frozen.observed_at - timedelta(seconds=1), us=True) is None
    row["technical_v3"]["vintage"] = "later reconstruction"
    assert replay.original_decision(row, frozen.observed_at, us=True) is None
    fake = {"decision_hash": frozen.decision_hash, "identity": identity, "listing": listing,
            "decision_session": frozen.day, "observed_at": (NOW + timedelta(days=1)).isoformat()}
    assert replay.outcome_marks(frozen, fake, NOW) == ({}, None)


@pytest.mark.anyio
async def test_pilot_gate_rechecks_each_owner_market_holdout(tmp_path, monkeypatch):
    proofs = [{"sequence": i, "final_id": i, "input_hash": "a" * 64, "outcome_hash": "b" * 64,
               "sourced_ready_rows": 1, "ready_rows": 1, "wait_rows": 1, "unexplained_order_edits": 0,
               "before_fingerprint": "c" * 64, "after_fingerprint": "c" * 64, "review_artifact_hash": "d" * 64,
               "execution_evidence_verified": True} for i in range(1, 11)]
    date = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(replay, "reviewed_receipt", lambda owner, market: {
        "version": replay.VERSION, "entry_policy": replay.ENTRY_POLICY, "holdout_started_at": date.isoformat(),
        "samples": proofs,
    } if (owner, market) == (7, "india") else {})

    async def tested_report(_, owner, market, sequence):
        assert (owner, market) == (7, "india")
        return {"status": "shadow", "final_id": sequence, "input_hash": "a" * 64, "outcome_hash": "b" * 64,
                "cutoff": (date + timedelta(days=sequence)).isoformat(), "coverage": {
                    "listings": 2, "sourced": 2, "outcomes": {key: 2 for key in replay.HORIZONS},
                    "entry_timing": 2, "sourced_ready": 1, "ready_with_outcomes": 1, "ready": 1, "wait": 1,
                }}

    monkeypatch.setattr(replay, "report", tested_report)
    assert await replay.verified_basket_pilot_gate(None, 7, "india")
    assert not await replay.verified_basket_pilot_gate(None, 7, "indmoney_us")
    proofs[0]["after_fingerprint"] = "e" * 64
    assert not await replay.verified_basket_pilot_gate(None, 7, "india")
