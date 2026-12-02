import asyncio
from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from app.domains.scorecards import threat_passages, threat_us, us_market
from app.domains.scorecards.threat_recovery import filing_facts


def test_index_prefers_multiple_material_sections_after_boilerplate():
    boilerplate = "We received sanction of a bank credit line under normal procedures. " * 80
    trade = "New export controls affect shipments and established customers in the affected market. "
    operation = "A shutdown of our only manufacturing facility occurred after flooding disrupted transport. "
    content = f"{boilerplate}{trade}{boilerplate}{operation}{boilerplate}"
    sources = threat_passages.passages(content, "Financial statements")
    assert "C1" not in threat_passages.categories(boilerplate)
    assert {"C1", "C7"} <= {code for span in sources["passage_spans"] for code in span["categories"]}
    assert "export controls" in sources["excerpt"] and "manufacturing facility" in sources["excerpt"]
    assert len(sources["excerpt"]) <= 3004
    raw = " ".join(content.split())
    for span in sources["passage_spans"]:
        excerpt = sources["excerpt"][span["start"]:span["end"]]
        assert excerpt == raw[span["source_start"]:span["source_start"] + len(excerpt)]


def test_ranked_issuer_sources_resolve_url_and_document_duplicates():
    base = {"as_of":"2026-12-01T11:00:00+00:00", "url":"https://issuer.example/report", "document_hash":"a"}
    documents = {"relevant":{**base, "excerpt":"New tariff and export controls affect foreign customers."},
                 "dup":{**base, "url":"https://issuer.example/report#section", "excerpt":"Changed title only."},
                 "duphash":{**base, "url":"https://mirror.example/report", "excerpt":"Duplicate document."},
                 "facts":{**base, "financial_facts":[{"concept":"assets"}]}}
    assert threat_passages.select_sources(documents, documents, 3, category="C1") == ["relevant", "facts"]


def test_generic_macro_source_requires_category_specific_issuer_anchor():
    from app.domains.scorecards.threat_coverage import available_categories

    listing = "NASDAQ:EXAMPLE"
    docs = {"semiconductors":{"excerpt":"We manufacture semiconductors.", "kind":"exchange_notice"},
            "funding":{"excerpt":"Our funding costs could rise following rate increases.", "kind":"exchange_notice"},
            "release":{"kind":"official_release"}}
    packet = {"sources":docs, "issuer_sources":{listing:["semiconductors", "funding"]},
              "matrix":{listing:{"C1":["release"], "C2":["release"], "C5":["release"]}},
              "exposure_required":True}
    packet["issuer_sources_by_category"] = threat_passages.exposure_anchors(docs, packet["issuer_sources"])
    assert packet["issuer_sources_by_category"][listing]["C2"] == ["funding"]
    assert available_categories(packet, listing) == {"C2", "C5"}


@pytest.mark.asyncio
async def test_official_bls_feed_uses_dated_release_and_skips_post_cutoff(monkeypatch):
    feed = "https://www.bls.gov/feed/empsit.rss"
    archive = "https://www.bls.gov/news.release/archives/empsit_11062026.htm"
    cutoff = datetime.fromisoformat("2026-11-06T14:00:00+00:00")
    rss = b'''<rss><channel><item><title>Payroll growth and labor-market statistics</title>
        <link>https://www.bls.gov/news.release/empsit.nr0.htm</link><pubDate>Fri, 06 Nov 2026 13:30:00 GMT</pubDate>
        </item><item><title>After cutoff</title><link>https://www.bls.gov/news.release/empsit.nr0.htm</link>
        <pubDate>Fri, 06 Nov 2026 14:00:01 GMT</pubDate></item></channel></rss>'''
    html = b"<html>Employment Situation. Payrolls decreased and unemployment increased. Employers reported a broad deceleration in hiring in this release.</html>"
    read = AsyncMock(side_effect=lambda _client, url, _limit: {feed:rss, archive:html}[url])
    monkeypatch.setattr(threat_us, "download", read)
    sources = await threat_us.official_releases(object(), feed, ("C3",), cutoff, asyncio.Semaphore(3))
    assert [source["url"] for source in sources] == [archive]
    assert sources[0]["categories"] == ("C3",) and sources[0]["kind"] == "official_release"
    assert len(read.await_args_list) == 2


def test_india_typed_filed_facts_preserve_reported_scale():
    cutoff = datetime.fromisoformat("2026-12-02T09:00:00+05:30")
    document = {"url":"https://www.nseindia.com/example.htm", "as_of":"2026-11-15T09:00:00+05:30",
                "facts":[{"period":["2026-07-01", "2026-09-30"],
                          "values":{"ProfitLossForPeriod":[25.5, "INR crore"], "OtherFact":[99, "unverified units"]}}]}
    facts = filing_facts(document, cutoff)
    assert facts["financial_facts"] == [{"concept":"ProfitLossForPeriod", "value":255_000_000, "unit":"INR",
        "period_start":"2026-07-01", "period_end":"2026-09-30", "reported_value":25.5, "reported_unit":"INR crore"}]
    assert "25.5 INR crore" in facts["excerpt"]


def test_ranked_sec_document_keeps_auditable_passage_from_filing_body():
    body = "Standard report introductions and the annual filing index. " * 100
    filing = f"<html>{body} We disclosed defaults and a covenant breach in our financing arrangements. {body}</html>".encode()
    indexed = us_market.indexed_filing(filing, "SEC Form 10-K")
    assert "covenant breach" in indexed["excerpt"]
    assert any("C6" in item["categories"] for item in indexed["passage_spans"])
    assert len(indexed["document_hash"]) == 64
