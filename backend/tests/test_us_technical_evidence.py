from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.domains.scorecards import router, storage, us_technical
from app.domains.scorecards.coverage import available
from app.domains.scorecards.prompts import HEADERS, build_prompt
from app.domains.scorecards.research import NEW_YORK, bar
from app.domains.scorecards.scoring import project, supported_row
from test_auto_rebalance_audit_durability import audit_db, anyio_backend

KEY, OTHER = "NASDAQ:TEST", "NYSE:OTHER"
CUTOFF = datetime.fromisoformat("2026-11-30T13:50:15-05:00")
DAYS = [date(2026, 11, d) for d in (20, 23, 24, 25, 27)]
URL = "https://query2.finance.yahoo.com/v8/finance/chart/TEST"


def manifest():
    stocks = [{"listing": key, "exchange": key.split(":")[0], "symbol": key.split(":")[1],
               "origin": "holding", "units": 1, "settled": 1, "price": None} for key in (KEY, OTHER)]
    return {"market": "us", "owner_id": 7, "as_of": CUTOFF.isoformat(), "stocks": stocks, "evidence": []}


def bars():
    return {day: bar(day, NEW_YORK, [100+i, 102+i, 99+i, 101+i, 5000], URL, CUTOFF)
            for i, day in enumerate(DAYS)}


def packet(ready=()):
    return {"us_technical_version": 1, "listings": {k: list(bars().values()) if k in ready else [] for k in (KEY, OTHER)},
            "gaps": {k: "Missing US candles" for k in (KEY, OTHER) if k not in ready},
            "notices": [] if len(ready) == 2 else ["Missing US candles"], "sessions": [d.isoformat() for d in DAYS]}


@pytest.mark.anyio
async def test_exchange_calendar_and_provider_fallback_keep_partial_coverage(monkeypatch):
    async def history(client, key, cutoff, sessions, *, window_size, closes):
        assert cutoff == CUTOFF and window_size == 5
        assert sessions == DAYS and closes[DAYS[-1]].hour == 13
        assert date(2026, 11, 30) not in closes
        if key == KEY:
            return {day: candle for day, candle in bars().items() if day != DAYS[2]}
        return {}

    alternate = AsyncMock(return_value={KEY: bars()})
    monkeypatch.setattr(us_technical, "history", history)
    monkeypatch.setattr(us_technical, "alpaca_history", alternate)
    evidence = await us_technical.collect(manifest())
    assert list(evidence["listings"][KEY]) == list(us_technical.available_window(bars(), DAYS, CUTOFF)[0])
    assert evidence["sessions"][-1] == "2026-11-27"
    assert "2026-11-27" in evidence["gaps"][OTHER]
    assert alternate.await_args.args[2] == [KEY, OTHER]
    assert us_technical.output(manifest(), evidence)["status"] == "partial"


def test_completed_blank_jobs_cannot_erase_verified_scores():
    evidence = packet((KEY,))
    revision = SimpleNamespace(id=1210, digest="fixture", manifest=manifest())
    prompt = build_prompt(revision, "technical", [KEY], [], evidence)
    assert "[STAGE2_SHARED_EVIDENCE_ONLY]" in prompt
    assert "[ENABLE_WEB_SEARCH]" not in prompt
    header = HEADERS["technical"]
    job = SimpleNamespace(id=2722, status="completed", web_sources=["https://example.test/unrelated"],
                          response="| " + " | ".join(header) + " |\n" + "| " + " | ".join(["---"] * len(header)) + " |\n"
                          + "| NASDAQ | TEST | None | — | — | — | — | — | — | — | — | No model score |")
    model_output = project("technical", manifest(), [(job, 0, [KEY], [], evidence)])
    assert model_output["rows"][0]["score"] is None
    saved = us_technical.output(manifest(), evidence, model_output)
    assert saved["rows"][0]["score"] > 50
    assert saved["rows"][0]["us_candle_evidence"]["rule_based"]
    assert saved["rows"][1]["score"] is None
    bad = {"Evidence source and as-of": "https://example.test/unrelated " + CUTOFF.isoformat()}
    assert supported_row(bad, "technical", KEY, evidence, job) is None
    cited = {"Evidence source and as-of": URL + " " + bars()[DAYS[-1]]["as_of"], "Premarket trend": "3"}
    assert supported_row(cited, "technical", KEY, evidence, job)["Premarket trend"] == "—"


@pytest.mark.anyio
@pytest.mark.parametrize("legacy", [False, True])
async def test_empty_inputs_dispatch_no_jobs_and_recovery_keeps_original_output(audit_db, monkeypatch, legacy):
    repairs = [packet((KEY, OTHER)), packet((KEY, OTHER))]
    data = AsyncMock(side_effect=repairs if legacy else [packet(), *repairs])
    dispatch = AsyncMock()
    monkeypatch.setattr(us_technical, "collect", data)
    monkeypatch.setattr(router.CreateRunUseCase, "execute", dispatch)
    user = SimpleNamespace(id=7, username="test")
    async with audit_db.sessions() as db:
        db.add(storage.Workflow(id=7002, user_id=7, portfolio="indmoney_us", sequence=135, label="US Run #135"))
        await db.commit()
        revision = await storage.append(db, 7002, "revision", "frozen", {"manifest": manifest(), "digest": "frozen"})
        await db.commit()
        body = router.Start(request_key="workflow-135", sequence=135, targets=[{"provider": "deepseek", "model": "deepseek-v4-flash"}])
        if legacy:
            archived = await storage.append(db, 7002, "attempt", "legacy", {
                "card": "technical", "settings": {}, "result": {"scored": 0, "jobs": 2, "completed": 2,
                    "status": "unassessed", "rows": [{"listing": key, "score": None, "coverage": "Unassessed"}
                                                     for key in (KEY, OTHER)]},
            }, revision_id=revision.id)
            archived.row.status = "unassessed"
            initial_id = archived.id
            await db.commit()
        else:
            queued = await router.start("indmoney_us", revision.id, "technical", body, db, user)
            initial_id = queued["id"]
            assert queued["run_id"] is None
            assert await router.start("indmoney_us", revision.id, "technical", body, db, user) == queued
            initial = await router.attempt_result("indmoney_us", initial_id, db, user)
            assert initial["status"] == "unassessed" and initial["jobs"] == 0
            assert initial["technical_counts"]["evidence_gaps"] == {"Missing US candles": [KEY, OTHER]}
        repaired = await router.recover_pairs("indmoney_us", initial_id, db, user)
        assert repaired["status"] == "completed" and repaired["scored"] == 2 and repaired["jobs"] == 0
        assert repaired["id"] != initial_id
        assert (await router.recover_pairs("indmoney_us", initial_id, db, user))["id"] == repaired["id"]
        assert (await router.attempt_result("indmoney_us", initial_id, db, user))["scored"] == 0
        assert (await available(db, 7, "indmoney_us", 135))["cards"]["technical"]["output_id"] == repaired["id"]
        dispatch.assert_not_awaited()


@pytest.fixture(autouse=True)
def legacy_technical_path(monkeypatch):
    monkeypatch.setenv("CREDX_US_SHARED_SCORECARDS", "")
