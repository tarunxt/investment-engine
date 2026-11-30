from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.domains.runs.models import AutoRebalanceWorkflow
from app.domains.runs.workflow_final_history import workflow_final_history
from app.domains.scorecards import board, router, storage
from app.domains.scorecards.coverage import available
from test_auto_rebalance_audit_durability import audit_db, anyio_backend


@pytest.mark.anyio
async def test_us_preview_and_weight_refresh_share_only_eligible_saved_us_evidence(audit_db):
    owner = SimpleNamespace(id=7)
    listing = {"listing": "NASDAQ:ABC", "exchange": "NASDAQ", "symbol": "ABC",
               "name": "ABC", "units": .75, "settled": .75, "origin": "holding", "sources": [11]}
    now = datetime.now(timezone.utc)
    async with audit_db.sessions() as db:
        workflow = AutoRebalanceWorkflow(id=7031, user_id=owner.id, portfolio="indmoney_us",
                                         sequence=42, label="IndMoney #42")
        db.add(workflow)
        await db.flush()
        manifest = {"market": "us", "stocks": [listing], "snapshot_id": 12,
                    "snapshot_at": now.isoformat(), "swing_job_ids": [11]}
        revision = await storage.append(db, workflow.id, "revision", "us-fixture", {
            "manifest": manifest, "digest": "us-fixture",
        })
        attempts = {}
        for card, score in (("technical", 70), ("rebalance", 85), ("threats", 80)):
            attempt = await storage.append(db, workflow.id, "attempt", card, {
                "card": card, "result": {"status": "completed", "rows": [
                    {"listing": listing["listing"], "score": score, "coverage": "Complete"},
                ]},
            }, revision_id=revision.id)
            attempt.row.status = "completed"
            attempts[card] = attempt.id
        await storage.append(db, workflow.id, "attempt", "unfinished", {
            "card": "technical", "result": {"rows": [{"listing": listing["listing"], "score": 0}]},
        }, revision_id=revision.id)
        await db.commit()

        account_board = await board.read_board(db, owner.id, "indmoney_us")
        assert account_board["investor_profile"] == board.DEFAULT_PROFILE
        assert sum(account_board["weights"].values()) == 100
        assert "bottom" not in account_board["weights"]
        preview = await router.us_basket(42, db, owner)
        assert preview["preview"] and preview["id"] is None
        assert preview["snapshot_id"] == 12 and preview["attempts"] == attempts
        assert preview["rows"][0]["screeners"] == ["Swing Scan (1/1)"]
        assert not preview["rows"][0]["trade_eligible"]
        assert await storage.latest_final(db, owner.id, "indmoney_us") is None

        original = await router.finalize("indmoney_us", revision.id, router.Finalize(
            sequence=42, attempts=attempts, weights=account_board["weights"],
            investor_profile=board.DEFAULT_PROFILE,
        ), db, owner)
        coverage = await available(db, owner.id, "indmoney_us", 42)
        assert coverage["final_summary"]["id"] == original["id"]
        assert coverage["cards"]["threats"]["covered"] == 1
        assert (await router.us_basket(42, db, owner))["id"] == original["id"]

        next_profile = "Very aggressive / <1 week"
        next_weights = board.remaining_weights(board.PRESETS[next_profile], {"bottom"})
        receipt = await router.refresh_weights(
            router.RefreshWeights(version=0, investor_profile=next_profile,
                                  weights=next_weights, expected_final_id=original["id"]),
            db, owner, "indmoney_us",
        )
        updated = receipt["final"]
        assert updated["id"] != original["id"] and updated["attempts"] == attempts
        assert updated["rows"][0]["final"] != original["rows"][0]["final"]
        assert (await board.read_board(db, owner.id)).get("investor_profile") is None
        end = datetime.now(timezone.utc)
        scores, truncated = await db.run_sync(lambda session: workflow_final_history(
            session, owner.id, {"ABC"}, end - timedelta(days=5), end, portfolio="indmoney_us",
        ))
        assert not truncated and len(scores) == 1
        assert scores[0]["exchange"] == "NASDAQ" and scores[0]["score"] == updated["rows"][0]["final"]
        assert await router.us_basket(42, db, SimpleNamespace(id=8)) is None
