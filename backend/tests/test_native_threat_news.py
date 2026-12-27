"""News-only frozen relay regressions (no internet or production writes)."""
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.domains.portfolio_events import native_threat as relay
from app.domains.portfolio_events import native_threat_collection as collectors
from app.domains.portfolio_events import native_threat_news as news
from app.domains.portfolio_events.native_threat_model import NativeThreatRequest as Request
from app.domains.portfolio_events.native_threat_engine import digest
from test_native_threat_relay import NOW, ISIN, US_IDENTITY, native, anyio_backend, audit_db  # noqa: F401

URL = "https://www.reuters.com/business/fixture"
ROW = {"row_id": "1", "listing": "NSE:ABC", "identity": ISIN, "held": True}


def submission(row=ROW, status=news.ADVERSE, event_status="confirmed", recommendation="Urgent Exit Review", **extra):
    return news.NewsAssessment(**{k: row[k] for k in ("row_id", "listing", "identity")},
        news_status=status, event_status=event_status, recommendation=recommendation,
        analysis="Material development could materially affect the issuer's financial condition.",
        **{"event": "Confirmed material loss", "likelihood": 4, "impact": 4, "confidence": "high",
           "source_urls": [URL], **extra})


def packet(row=ROW, complete=True, eligible=True):
    value = {"listing": row["listing"], "identity": row["identity"], "sources": [
        {"url": URL, "eligible_context": eligible, "verification": "native_news_only", "review_channel": "independent_news"}],
        "reviews": [{"channel": "independent_news", "verification": "native_news_review_only",
                     "coverage_recorded": complete, "outcome": "complete" if complete else "incomplete",
                     "window_match": True, "retrieval_match": True, "urls": [URL]}]}
    return {**value, "digest": digest(value)}


@pytest.mark.parametrize("listing,identity", [("NSE:ABC", ISIN), ("NASDAQ:ABC", US_IDENTITY)])
def test_news_outcomes_and_financial_action_separation(listing, identity):
    row = {**ROW, "listing": listing, "identity": identity}
    p = packet(row)
    good = news.evaluate_row(row, submission(row, research_digest=p["digest"], source_urls=[URL, URL]), p)
    assert good["recommendation"] == "Urgent Exit Review" and good["news_status"] == news.ADVERSE
    assert good["news_score"] == 64 and good["score"] is None and good["quality"] == "provisional"
    assert len(good["sources"]) == 1 and "alert" not in good and not good["financial_action_qualified"]
    for event in ("allegation", "conflicting"):
        result = news.evaluate_row(row, submission(row, event_status=event, research_digest=p["digest"]), p)
        assert result["recommendation"] == "Monitor" and result["confidence"] == "low" and result["news_score"] is None
    result = news.evaluate_row(row, submission(row, status=news.CLEAR, event_status="none", recommendation="No Exit Signal",
        event=None, impact=0, source_urls=[], research_digest=p["digest"]), p)
    assert result["news_status"] == news.CLEAR and result["recommendation"] == "No Exit Signal" and result["score"] is None
    partial = packet(row, complete=False)
    assert news.evaluate_row(row, submission(row, research_digest=partial["digest"]), partial)["news_status"] == news.PARTIAL
    bad = packet(row, eligible=False)
    assert news.evaluate_row(row, submission(row, research_digest=bad["digest"]), bad)["recommendation"] == "Unverified"
    assert news.evaluate_row(row, submission(row), {})["news_status"] == news.UNAVAILABLE
    assert news.evaluate_row({**row, "identity": None}, submission(row, research_digest=p["digest"]), p)["news_status"] == news.UNAVAILABLE


def test_sources_and_frozen_window():
    for url in ("https://www.sec.gov/news/press-release", "https://data.sec.gov/submissions/CIK.json",
                "https://www.nseindia.com/announcements", "https://nsearchives.nseindia.in/corporate/x.pdf",
                "https://www.bseindia.com/filings", "https://issuer.com/sec-filings/current"):
        assert not news.allowed(url, "issuer_ir")
    assert news.allowed(URL, "independent_news")
    assert news.allowed("https://www.justice.gov/opa/pr/fixture-news", "regulators")
    assert news.allowed("https://www.ftc.gov/news-events/news/press-releases/example", "regulators")
    assert not news.in_window({"published_at": (NOW-timedelta(days=8)).isoformat()}, NOW)
    assert not news.in_window({"published_at": (NOW+timedelta(seconds=1)).isoformat()}, NOW)
    assert news.in_window({"published_at": (NOW-timedelta(days=1)).isoformat()}, NOW)
    assert news.in_window({"publication_date_text": "2026-12-22"}, NOW)


@pytest.mark.anyio
@pytest.mark.parametrize("market", ["india", "us"])
@pytest.mark.parametrize("trigger", ["periodic", "stage2"])
async def test_news_relay_both_triggers_no_collectors_and_immutable_receipt(native, monkeypatch, market, trigger):
    monkeypatch.setattr(relay, "NEW_REQUEST_VERSION", news.VERSION)
    forbidden = AsyncMock(side_effect=AssertionError("Official source called in news-only path"))
    monkeypatch.setattr(collectors, "collect", forbidden)
    monkeypatch.setattr(collectors, "sec_identity_rows", forbidden)
    monkeypatch.setattr(relay, "archived_evidence", forbidden)
    sessions, captures, client = native
    if trigger == "periodic":
        claim = await client.post("/portfolio-threat-relay/claim", json={"trigger": "periodic"})
        assert claim.status_code == 200, claim.text
        claimed = next(r for r in claim.json()["requests"] if r["market"] == market)
    else:
        # Exercise the same authenticated relay with a frozen Stage 2 roster.
        # The existing integration suite separately proves workflow handoff.
        from app.domains.scorecards import storage
        from types import SimpleNamespace
        async with sessions() as db:
            workflow = await db.scalar(select(storage.Workflow).where(storage.Workflow.portfolio == ("india" if market == "india" else "indmoney_us")))
            assert workflow is not None
            row = {**ROW, "listing": "NSE:ABC" if market == "india" else "NASDAQ:ABC", "identity": ISIN if market == "india" else US_IDENTITY}
            request_id = await relay.enqueue(db, owner=7, market=market, trigger="stage2", key=f"news-stage-{market}",
                now=NOW, rows=[row, {"listing": "Unverified contender 2", "identity": None, "held": False}],
                capture=captures[market], workflow=workflow, revision=SimpleNamespace(id=42))
            await db.commit()
        # Isolate this relay fixture from the independently tested Stage2 revision handoff.
        monkeypatch.setattr(relay, "request_is_current", AsyncMock(return_value=True))
        claim = await client.post("/portfolio-threat-relay/claim", json={"request_id": request_id, "trigger": "stage2"})
        assert claim.status_code == 200, claim.text
        claimed = claim.json()["requests"][0]
    assert claimed["score_version"] == news.VERSION
    route = "/portfolio-threat-relay/requests/" + claimed["request_id"]
    scope = {k: claimed[k] for k in ("lease", "roster_digest", "market", "revision_id")}
    assert (await client.post(route + "/ready", json={**scope, "collect_rows": ["1"]})).status_code == 409
    assert (await client.post(route + "/ready", json={**scope, "recover_rows": ["1"]})).status_code == 409
    assert (await client.post(route + "/publish", json={**scope, "score_version": "native-threat-event-v1", "rows": []})).status_code == 409
    row = claimed["rows"][0]
    research = {k: row[k] for k in ("row_id", "listing", "identity")}
    research.update(sources=[{"url": URL, "published_at": (NOW-timedelta(days=1)).isoformat(),
        "checked_at": NOW.isoformat(), "fact": "Confirmed material financial loss reported for exact issuer.",
        "review_channel": "independent_news"}], reviews=[{"channel": "independent_news", "outcome": "complete",
        "window_start": (NOW-timedelta(days=7)).isoformat(), "window_end": NOW.isoformat(),
        "checked_at": NOW.isoformat(), "urls": [URL], "notes": "Exact listing researched across full frozen review period."}])
    response = await client.post(route + "/ready", json={**scope, "research_rows": [research]})
    assert response.status_code == 200, response.text
    rd = response.json()["research_digests"]["1"]
    assert (await client.post(route + "/ready", json={**scope, "research_rows": [research]})).json()["research_digests"]["1"] == rd
    resumed = await client.post(route + "/ready", json={**scope, "resume_rows": ["1"]})
    assert resumed.json()["research_packet"]["1"]["digest"] == rd
    draft = submission(row, research_digest=rd).model_dump(mode="json")
    payload = {**scope, "score_version": news.VERSION, "rows": [draft]}
    result = await client.post(route + "/publish", json=payload)
    assert result.status_code == 200, result.text
    receipt = result.json()
    assert receipt["assessment_type"] == news.LABEL and receipt["news_coverage"][news.ADVERSE] == 1
    assert receipt["evidence_rows"] == 0 and receipt["research_rows"] == 1
    assert receipt["holdings_recommendation_counts"]["Urgent Exit Review"] == 1
    assert sum(receipt["news_coverage"].values()) == claimed["expected"]
    assert (await client.post(route + "/publish", json=payload)).json()["result_digest"] == receipt["result_digest"]
    assert (await client.post(route + "/publish", json={**payload, "rows": []})).status_code == 409
    async with sessions() as db:
        stored = await db.get(Request, claimed["request_id"])
        assert len(stored.result["rows"]) == claimed["expected"]
        assert all(r["score"] is None and not r.get("alert") for r in stored.result["rows"])
    forbidden.assert_not_awaited()
