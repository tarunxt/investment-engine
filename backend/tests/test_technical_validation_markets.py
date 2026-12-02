from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.domains.scorecards import board, router, storage, technical_validation
from app.domains.scorecards.us_market_sessions import session_schedule
from test_auto_rebalance_audit_durability import anyio_backend, audit_db

OWNER = SimpleNamespace(id=7)


def saved_row(listing, session, close, *, anchor=None, vintage="prospective"):
    instrument = listing + ":verified" if listing.startswith("NSE:") else "us:" + listing
    stock = {
        "instrument": instrument,
        "action_url": "https://example.test/splits",
        "actions": [],
        "last_bar": {"as_of": session + "T16:00:00-04:00", "close": close, "volume": 1000,
                     "basis": "provider-split-adjusted"},
        "validation_closes": {session: close, **(anchor or {})},
    }
    ledger = {"session": session, "vintage": vintage, "sources": {"stock": stock}, "direction": "Bullish",
              "momentum_baseline": 0.05, "flags": [], "reason": ""}
    return {"listing": listing, "score": 80, "legacy_score": 70, "coverage": "Complete", "technical_v3": ledger}


async def save_candidate(db, workflow_id, sessions, rows, *, recovery=False):
    venue = rows[0]["listing"].partition(":")[0]
    packet = await storage.append(db, workflow_id, "packet", f"bars-{sessions[-1]}-{recovery}",
                                  {"research": {"calendars": {venue: sessions}}})
    attempt = await storage.append(db, workflow_id, "attempt", f"technical-{sessions[-1]}-{recovery}", {
        "card": "technical", "settings": {"packet_id": packet.id}, "recovered_from": packet.id if recovery else None,
        "result": {"scoring_version": 3, "rows": rows},
    })
    attempt.row.status = "completed"


@pytest.mark.anyio
async def test_us_outcomes_are_scoped_prospective_and_never_promote_india(audit_db):
    sessions = [day.isoformat() for day, _ in session_schedule(date(2026, 8, 31))][-21:]
    day, expiry = sessions[0], sessions[-1]
    eligible = "NASDAQ:AMZN"
    rebased = "NASDAQ:NVDA"
    old = "NASDAQ:MSFT"
    async with audit_db.sessions() as db:
        db.add(storage.Workflow(id=7002, user_id=7, portfolio="indmoney_us", sequence=42, label="US run #42"))
        db.add(storage.Workflow(id=7003, user_id=8, portfolio="indmoney_us", sequence=42, label="Other US run #42"))
        await db.flush()
        await save_candidate(db, 7001, [day], [saved_row("NSE:TCS", day, 100)])
        await save_candidate(db, 7002, [day], [
            saved_row(eligible, day, 100),
            saved_row(rebased, day, 100),
            saved_row(old, day, 100, vintage="later reconstruction"),
            {"listing": "NASDAQ:LEGACY", "score": 0},
        ])
        await save_candidate(db, 7002, sessions, [
            saved_row(eligible, expiry, 120, anchor={day: 100}),
            saved_row(rebased, expiry, 100, anchor={day: 50}),
        ])
        await save_candidate(db, 7002, sessions, [saved_row("NASDAQ:REPAIR", expiry, 100)], recovery=True)
        await save_candidate(db, 7003, [day], [saved_row("NASDAQ:PRIVATE", day, 100)])
        await db.commit()

        us = await technical_validation.evaluate(db, OWNER.id, date.fromisoformat(expiry), portfolio="indmoney_us")
        india = await technical_validation.evaluate(db, OWNER.id, date.fromisoformat(expiry))
        assert (us["portfolio"], us["status"], us["holdout_open"], us["promoted"]) == (
            "indmoney_us", "Monitoring", False, False
        )
        assert us["vintage_coverage"] == {"prospective": 4, "later reconstruction": 1, "unknown": 1}
        assert us["monitoring"]["expected"] == 4
        assert us["monitoring"]["labeled"] == 1
        assert us["monitoring"]["unknown_outcomes"] == 3
        assert us["monitoring"]["bands"]["Bullish"]["median_return"] == pytest.approx(0.2)
        assert india["status"] == "Unproven" and not india["promoted"]
        assert india["monitoring"]["expected"] == 1

        before_expiry = await technical_validation.evaluate(db, OWNER.id, date.fromisoformat(sessions[-2]),
                                                            portfolio="indmoney_us")
        assert before_expiry["monitoring"]["labeled"] == 0


@pytest.mark.anyio
@pytest.mark.parametrize(("portfolio", "market", "venue"), [
    ("india", "india", "NSE"), ("indmoney_us", "us", "NASDAQ"),
])
async def test_five_saved_scorecards_feed_same_market_final(audit_db, portfolio, market, venue):
    cards = (*board.CARDS, "bottom")
    weights = dict.fromkeys(cards, 20)
    held = f"{venue}:HELD"
    candidate = f"{venue}:CANDIDATE"
    held_units = 1.5 if market == "us" else 2
    stocks = [{"listing": held, "settled": held_units, "units": held_units},
              {"listing": candidate, "settled": 0, "units": 0}]
    async with audit_db.sessions() as db:
        if portfolio != "india":
            db.add(storage.Workflow(id=7002, user_id=7, portfolio=portfolio, sequence=42, label="US run #42"))
            await db.flush()
        work_id = 7001 if portfolio == "india" else 7002
        rev = await storage.append(db, work_id, "revision", "dual-market-source",
                                   {"digest": "dual-market-source", "manifest": {"market": market, "stocks": stocks}})

        async def attempt(card, state):
            score = 0 if card == "technical" else 70
            rows = [{"listing": held, "score": score, "coverage": "Complete"},
                    {"listing": candidate, "score": None if card == "threats" else score,
                     "coverage": "Unassessed" if card == "threats" else "Complete"}]
            result = {"rows": rows}
            if card == "technical":
                result.update(scoring_version=3, stage4_method="v3" if market == "us" else "legacy")
                for row in rows:
                    row.update(legacy_score=0, technical_v3={"range": [0, 0]})
            doc = await storage.append(db, work_id, "attempt", card, {"card": card, "result": result}, revision_id=rev.id)
            doc.row.status = state
            return doc

        docs = {card: await attempt(card, "processing" if card == "threats" else "completed") for card in cards}
        used = {card: doc.id for card, doc in docs.items() if card != "threats"}
        request = router.Finalize(sequence=42, weights=weights, attempts=used, pending_cards=["threats"],
                                  redistribute_unavailable=True)
        preview = await router.finalize(portfolio, rev.id, request, db, OWNER)
        assert preview["portfolio"] == portfolio
        assert preview["attempts"] == used and preview["pending_cards"] == ["threats"]
        assert preview["available_weights"] == {**dict.fromkeys(cards, 25), "threats": 0}
        assert {row["listing"] for row in preview["rows"]} == {held, candidate}

        include_all = request.model_copy(update={"attempts": {card: doc.id for card, doc in docs.items()}, "pending_cards": []})
        with pytest.raises(HTTPException, match="must be terminal"):
            await router.finalize(portfolio, rev.id, include_all, db, OWNER)

        docs["threats"].row.status = "completed"
        final = await router.finalize(portfolio, rev.id, include_all, db, OWNER)
        assert final["id"] != preview["id"]
        assert final["attempts"] == include_all.attempts and final["available_weights"] == weights
        rows = {row["listing"]: row for row in final["rows"]}
        assert rows[held]["scores"]["technical"] == 0 and rows[held]["contributions"]["technical"] == -10
        assert rows[held]["units"] == held_units and rows[held]["status"] == "Complete"
        assert rows[candidate]["scores"]["threats"] is None and rows[candidate]["status"] == "Provisional"
        assert not rows[candidate]["trade_eligible"]

        saved_preview = await storage.lookup(db, OWNER.id, portfolio, "final", preview["id"])
        assert saved_preview.result_json["attempts"] == used
