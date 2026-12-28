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
        {"url": URL, "fact": f"{row['listing']} reported material financial loss.", "eligible_context": eligible, "verification": "native_news_only", "review_channel": "independent_news"}],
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
        # Admit using actual Stage 2 publication/handoff with offline source fixtures,
        # exactly like the historic contract tests. No masked current-request fence.
        from app.domains.scorecards import storage, router as scorecards
        from app.domains.portfolio_events.native_threat_read import stage3_status
        from types import SimpleNamespace
        portfolio = "india" if market == "india" else "indmoney_us"
        capture = captures[market]
        manifest = {"owner_id": 7, "portfolio": portfolio, "market": market, "sequence": 42, "snapshot_id": capture.id,
                    "snapshot_selection": "latest", "snapshot_at": capture.captured_at.isoformat(), "as_of": NOW.isoformat(),
                    "swing_job_ids": [], "stocks": [{"listing": "NSE:ABC" if market == "india" else "NASDAQ:ABC",
                    "origin": "holding", "isin": ISIN, "identity": US_IDENTITY}],
                    "unresolved": [{"origin": "contender", "reason": "Share class unavailable"}]}
        monkeypatch.setattr(scorecards, "publish_manifest", AsyncMock(return_value=manifest))
        monkeypatch.setattr("app.domains.scorecards.rebalance_identity.merge_dual_venues", AsyncMock(return_value=manifest))
        monkeypatch.setattr("app.domains.scorecards.screener_parameters.initialize", AsyncMock())
        async with sessions() as db:
            workflow = await db.scalar(select(storage.Workflow).where(storage.Workflow.portfolio == portfolio))
            workflow.status = "running"
            await db.commit()
            body = scorecards.Publication(sequence=42, request_key="workflow-42", swing_job_ids=[], include_run_parameters=True)
            record = await scorecards.publish(portfolio, body, db, SimpleNamespace(id=7))
            assert (await scorecards.publish(portfolio, body, db, SimpleNamespace(id=7)))["id"] == record["id"]
            queued = await stage3_status(db, 7, market, 42)
            assert queued["revision_id"] == record["id"] and queued["expected"] == 2
            assert queued["score_version"] == news.VERSION
            request_id = queued["request_id"]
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
        "checked_at": NOW.isoformat(), "fact": f"Confirmed material financial loss reported for {row['listing']}.",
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


@pytest.mark.anyio
async def test_real_expired_news_lease_retry_preserves_research(native, monkeypatch):
    monkeypatch.setattr(relay, "NEW_REQUEST_VERSION", news.VERSION)
    sessions, _, client = native
    initial = (await client.post("/portfolio-threat-relay/claim", json={"trigger":"periodic"})).json()["requests"][0]
    route = "/portfolio-threat-relay/requests/" + initial["request_id"]
    scope = {k: initial[k] for k in ("lease", "roster_digest", "market", "revision_id")}
    row = initial["rows"][0]
    checkpoint = {**{k: row[k] for k in ("row_id","listing","identity")}, "sources": [], "reviews": [{
        "channel":"independent_news", "outcome":"unavailable", "window_start":(NOW-timedelta(days=7)).isoformat(),
        "window_end":NOW.isoformat(), "checked_at":NOW.isoformat(), "urls":[],
        "notes":"No public independent news endpoint could be inspected in this offline fixture."}]}
    first = await client.post(route+"/ready",json={**scope,"research_rows":[checkpoint]})
    assert first.status_code == 200
    old_digest = first.json()["research_digests"]["1"]
    async with sessions() as db:
        request = await db.get(Request, initial["request_id"])
        request.lease_until = NOW-timedelta(seconds=1)
        await db.commit()
    retried = (await client.post("/portfolio-threat-relay/claim",json={"request_id":initial["request_id"]})).json()["requests"][0]
    assert retried["lease"] != initial["lease"] and retried["attempts"] == 2
    assert (await client.post(route+"/publish",json={**scope,"score_version":news.VERSION,"rows":[]})).status_code == 409
    scope["lease"] = retried["lease"]
    resumed = await client.post(route+"/ready",json={**scope,"resume_rows":["1"]})
    assert resumed.json()["research_packet"]["1"]["digest"] == old_digest
    report = submission(row, status=news.UNAVAILABLE, event_status="none", recommendation="Unverified",
        event=None, source_urls=[], impact=None, likelihood=None, confidence=None, research_digest=old_digest).model_dump(mode="json")
    result = await client.post(route+"/publish",json={**scope,"score_version":news.VERSION,"rows":[report]})
    assert result.status_code == 200, result.text
    assert result.json()["news_coverage"][news.UNAVAILABLE] == 1
    async with sessions() as db:
        request = await db.get(Request,initial["request_id"])
        assert request.result["rows"][0]["news_reviews"][0]["outcome"] == "unavailable"
        assert not request.result["rows"][0].get("alert")



@pytest.mark.parametrize("listing,identity", [("NSE:ALPHABIO", ISIN), ("NASDAQ:ABIO", US_IDENTITY)])
def test_wrong_issuer_article_cannot_qualify_even_when_frozen_row_matches(listing, identity):
    row = {**ROW, "listing": listing, "identity": identity}
    p = packet(row)
    # The enclosing packet and submitted row match; the article does not.
    p["sources"][0]["fact"] = "Beta Bank reported a cyberattack on customers' accounts."
    p["digest"] = digest({k: v for k, v in p.items() if k != "digest"})
    result = news.evaluate_row(row, submission(row, research_digest=p["digest"]), p)
    assert result["news_status"] == news.UNAVAILABLE
    assert result["recommendation"] == "Unverified" and result["news_score"] is None
    assert not result["sources"] and "exact frozen issuer" in result["analysis"]
    assert result["news_reviews"][0]["coverage_recorded"] is False
    assert p["reviews"][0]["coverage_recorded"] is True
    clear = submission(row, status=news.CLEAR, recommendation="No Exit Signal", event_status="none",
                       event=None, impact=0, source_urls=[], research_digest=p["digest"])
    assert news.evaluate_row(row, clear, p)["recommendation"] == "Unverified"


def test_source_subject_binding_requires_actual_attributed_fact_and_review():
    from app.domains.portfolio_events.native_threat_evidence import NativeResearchSource, NativeReviewReceipt
    row = {**ROW, "listing": "NSE:ALPHABIO", "name": "Alpha Biotech Limited"}
    source = NativeResearchSource(url=URL, published_at=NOW-timedelta(days=1), checked_at=NOW,
        fact="Beta Bank reported unauthorised transactions in customers' accounts.", review_channel="independent_news")
    rejected = news.checkpoint_source(source, expected=row, cutoff=NOW, claimed_at=NOW, now=NOW)
    assert rejected["news_subject_match"] is False and rejected["eligible_context"] is False
    assert rejected["url"] == URL and "issuer attribution" in rejected["rejection"]
    good = source.model_copy(update={"fact": "Alpha Biotech reported a material financial loss."})
    accepted = news.checkpoint_source(good, expected=row, cutoff=NOW, claimed_at=NOW, now=NOW)
    assert accepted["news_subject_match"] is True and accepted["eligible_context"] is True
    review = NativeReviewReceipt(channel="independent_news", outcome="complete", window_start=NOW-timedelta(days=7),
        window_end=NOW, checked_at=NOW, urls=[URL], notes="Actual fixture review across the entire frozen window.")
    assert not news.checkpoint_review(review, sources=[rejected], cutoff=NOW, claimed_at=NOW, now=NOW)["coverage_recorded"]
    assert news.checkpoint_review(review, sources=[accepted], cutoff=NOW, claimed_at=NOW, now=NOW)["coverage_recorded"]
    short = {**row, "listing": "NYSE:A", "name": "A"}
    assert not news.source_identity_match(short, {"fact": "A bank reported a material loss."})
    assert news.source_identity_match(short, {"fact": "NYSE:A reported a material loss."})
    assert not news.source_identity_match(row, {"fact": "ALPHABIOX reported a material loss."})


@pytest.mark.parametrize("listing,identity,name", [
    ("NSE:ALPHABIO", ISIN, "Alpha Biotech Limited"),
    ("NASDAQ:ABIO", US_IDENTITY, "Alpha Biotechnology Inc"),
])
def test_frozen_row_label_is_not_article_attribution(listing, identity, name):
    from app.domains.portfolio_events.native_threat_evidence import NativeResearchSource, NativeReviewReceipt
    row = {**ROW, "listing": listing, "identity": identity, "name": name}
    symbol = listing.split(":")[1]
    unrelated = "Independent publisher reported unauthorised transactions at Beta Bank."
    for prefix in (listing + ": ", "[" + listing + "] ", "Issuer:" + listing + " — ",
                   "$" + symbol + ": ", symbol + " - ", name + ": "):
        fact = prefix + unrelated
        assert not news.source_identity_match(row, {"fact": fact})
        source = NativeResearchSource(url=URL, published_at=NOW-timedelta(days=1), checked_at=NOW,
            fact=fact, review_channel="independent_news")
        rejected = news.checkpoint_source(source, expected=row, cutoff=NOW, claimed_at=NOW, now=NOW)
        assert not rejected["news_subject_match"] and not rejected["eligible_context"]
        review = NativeReviewReceipt(channel="independent_news", outcome="complete",
            window_start=NOW-timedelta(days=7), window_end=NOW, checked_at=NOW, urls=[URL],
            notes="Fixture attestation does not override an unrelated article.")
        assert not news.checkpoint_review(review, sources=[rejected], cutoff=NOW, claimed_at=NOW, now=NOW)["coverage_recorded"]
        # Fence a previously accepted/complete checkpoint on prospective
        # publication, without changing its immutable contents or digest.
        p = packet(row)
        p["sources"][0]["fact"] = fact
        p["digest"] = digest({k: v for k, v in p.items() if k != "digest"})
        result = news.evaluate_row(row, submission(row, research_digest=p["digest"]), p)
        assert result["news_status"] == news.UNAVAILABLE and result["recommendation"] == "Unverified"
        assert result["news_score"] is None and not result["sources"] and not result["news_reviews"][0]["coverage_recorded"]
        assert p["reviews"][0]["coverage_recorded"] and p["sources"][0]["fact"] == fact
        clear = submission(row, status=news.CLEAR, recommendation="No Exit Signal", event_status="none",
            event=None, impact=0, source_urls=[], research_digest=p["digest"])
        assert news.evaluate_row(row, clear, p)["recommendation"] == "Unverified"
    assert news.source_identity_match(row, {"fact": listing + ": " + name + " reported a material loss."})
    assert news.source_identity_match(row, {"fact": listing + " reported a material loss."})
