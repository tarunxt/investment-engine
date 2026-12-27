"""Synthetic, offline evidence-engine regressions. No provider or broker I/O."""
from datetime import UTC, datetime, timedelta
from copy import deepcopy
import unittest

from app.domains.portfolio_events import native_threat_engine as eng
from app.domains.portfolio_events.native_threat_evidence import Publication, evaluate, LOOKBACK

NOW = datetime(2026, 12, 27, 12, tzinfo=UTC)
AT = NOW - timedelta(hours=1)
OLD = NOW - timedelta(minutes=20)


def packet(market, row, *, documents=False, checked=NOW):
    channels = sorted(eng.CHANNELS[market])
    indices = []
    for i, channel in enumerate(channels):
        url = "https://www.sec.gov/Archives/edgar/data/123/filing.htm" if market == "us" else "https://www.nseindia.com/corporate/fictional.pdf"
        rows = [{"listing": row["listing"], "identity": row["identity"], "channel": channel,
                 "source_url": url, "published_at": AT.isoformat(), "received_at": checked.isoformat(),
                 "document_checked_at": checked.isoformat(), "document_sha256": "b"*64, "retrieved_sha256": "b"*64,
                 "reason": "Illustrative offline announcement", "excerpt": "Synthetic fixture factual excerpt."}] if documents and i == 0 else []
        indices.append({"listing": row["listing"], "identity": row["identity"], "channel": channel,
                        "source_url": url + "?index=1", "window_start": (NOW-LOOKBACK).isoformat(), "window_end": NOW.isoformat(),
                        "checked_at": NOW.isoformat(), "response_sha256": "a"*64, "complete": True,
                        "documents_complete": True, "records": rows})
    value = {"indices": indices}
    return {**value, "digest": eng.digest(value)}


def research(market, row):
    urls = {"issuer_ir": "https://investor.example-company.com/releases", "regulators": "https://www.sebi.gov.in/reports" if market == "india" else "https://www.sec.gov/news", "independent_news": "https://www.reuters.com/markets/"}
    reviews = [eng.review_record({"channel": ch, "urls": [url], "outcome": "complete", "window_start": (NOW-LOOKBACK).isoformat(),
                                  "window_end": NOW.isoformat(), "checked_at": NOW.isoformat(), "notes": "Synthetic explicit full-window review fixture only."},
                                 market=market, cutoff=NOW, claimed_at=NOW, now=NOW) for ch,url in urls.items()]
    value = {"listing": row["listing"], "identity": row["identity"], "sources": [], "reviews": reviews}
    return {**value, "digest": eng.digest(value)}


def rerender(market, row, ev, res, *, monitor=False, citations=None, overrides=None):
    data = {**{k: row[k] for k in ("row_id","listing","identity")}, "recommendation": "Monitor" if monitor else "No Exit Signal",
            "likelihood": 2, "impact": 3 if monitor else 0, "confidence": "medium", "coverage_digest": ev["digest"],
            "research_digest": res["digest"] if res else None, "reviewed_channels": sorted(eng.REVIEW_CHANNELS),
            "analysis": "Offline fixture to verify independent coverage qualification.", "sources": citations or []}
    data.update(overrides or {})
    report=Publication.model_validate({"market":market,"lease":"aaaabbbb-cccc-dddd-eeee-ffffffffffff","revision_id":1,
                                      "roster_digest":"f"*64,"score_version":"native-threat-event-v1","rows":[data]})
    return evaluate([row],report,cutoff=NOW,now=NOW,archived={},evidence={"1":ev},research={"1":res},genuine=True)


class EvidenceEngineTests(unittest.TestCase):
    def setUp(self):
        self.rows = {"india":{"row_id":"1","listing":"NSE:FIX","identity":"INE000A01012","held":True},
                     "us":{"row_id":"1","listing":"NASDAQ:FIX","identity":'us:["SEC:123:FIX","XNAS","FIX"]',"held":True}}

    def test_both_markets_require_actual_current_channel_receipts(self):
        for m,r in self.rows.items():
            with self.subTest(m=m):
                ev, res = packet(m,r), research(m,r)
                status, result = rerender(m,r,ev,res)
                self.assertEqual(status,"completed")
                self.assertEqual(result["rows"][0]["score"],0)
                self.assertEqual(result["quality"]["complete"],1)
                status, result = rerender(m,r,ev,{})
                self.assertEqual(status,"partial")
                self.assertEqual(result["rows"][0]["recommendation"],"Monitor")
                self.assertIsNone(result["rows"][0]["score"])
                self.assertIn("native_research_digest",result["rows"][0]["qualification_diagnostics"]["genuine_gaps"])
                damaged=deepcopy(res); damaged["reviews"][0]["coverage_recorded"]=False
                # Unmodified digest must fail closed.
                self.assertNotEqual(rerender(m,r,ev,damaged)[0],"completed")

    def test_individual_adverse_score_not_full_window_coverage(self):
        for m,r in self.rows.items():
            ev, res=packet(m,r,documents=True),research(m,r)
            item=next(i["records"][0] for i in ev["indices"] if i["records"])
            citation={"url":item["source_url"],"published_at":item["published_at"],"checked_at":NOW.isoformat(),"fact":"Offline factual announcement reduction fixture."}
            status,result=rerender(m,r,ev,{},monitor=True,citations=[citation])
            self.assertEqual(status,"partial")
            self.assertEqual(result["rows"][0]["score"],24)
            self.assertEqual(result["quality"],{"complete":0,"provisional":1,"unassessed":0})
            self.assertEqual(rerender(m,r,ev,res,monitor=True,citations=[citation])[0],"completed")

    def test_no_recovery_on_denial_or_schema_error(self):
        for reason in ["HTTP 403","HTTP 429","HTTP 404","Index pagination, timestamp or record limit incomplete","Response schema, identity or size validation failed (ValueError)"]:
            self.assertFalse(eng.recoverable_index({"reason":reason,"records":[],"complete":False}))
        for reason in ["Primary index unavailable: HTTP 503","Request timed out","Index not verified before bounded row deadline"]:
            self.assertTrue(eng.recoverable_index({"reason":reason,"records":[],"complete":False}))
        success={"complete":True,"response_sha256":"a"*64,"records":[{"document_sha256":"b"*64},{"document_error":"HTTP 403"}]}
        self.assertFalse(eng.recoverable_index(success)); success["records"].append({"document_error":"Request timed out"})
        self.assertTrue(eng.recoverable_index(success))

    def test_archive_reuse_requires_fresh_matching_hash_identity_and_unambiguous_prior_receipt(self):
        for m,r in self.rows.items():
            ev=packet(m,r,documents=True,checked=OLD)
            for index in ev["indices"]:index["checked_at"]=OLD.isoformat()
            ev["digest"]=eng.digest({k:v for k,v in ev.items() if k!="digest"})
            records=[("previous-request",OLD,{"evidence_packet":{"1":ev}})]
            identities={(r["listing"],r["identity"])}
            cache=eng.archive_documents(records,market=m,cutoff=NOW,identities=identities)
            item=next(i["records"][0] for i in ev["indices"] if i["records"])
            self.assertEqual(eng.reuse_excerpt(item,"b"*64,cache)[1],"previous-request")
            self.assertIsNone(eng.reuse_excerpt(item,"c"*64,cache))
            self.assertIsNone(eng.reuse_excerpt({**item,"identity":"wrong"},"b"*64,cache))
            self.assertEqual(eng.archive_documents(records,market=m,cutoff=NOW,identities=set()),{})
            bad=deepcopy(ev); other=next(i["records"][0] for i in bad["indices"] if i["records"])
            other["document_sha256"]=other["retrieved_sha256"]="c"*64; bad["digest"]=eng.digest({k:v for k,v in bad.items() if k!="digest"})
            self.assertEqual(eng.archive_documents(records+[("conflict",OLD,{"evidence_packet":{"1":bad}})],market=m,cutoff=NOW,identities=identities),{})

    def test_review_receipts_are_native_only_exact_window_and_safe_urls(self):
        row=self.rows["us"]
        for receipt in research("us",row)["reviews"]:
            self.assertTrue(receipt["coverage_recorded"]); self.assertEqual(receipt["verification"],"native_review_only")
        base=research("us",row)["reviews"][1]
        for overrides in ({"window_start":NOW.isoformat()},{"checked_at":(NOW+timedelta(seconds=1)).isoformat()},
                          {"outcome":"incomplete"},{"urls":["https://localhost/private"]},{"urls":["https://www.sec.gov.evil.com/notice"]}):
            invalid=eng.review_record({**base,**overrides},market="us",cutoff=NOW,claimed_at=NOW,now=NOW)
            self.assertFalse(invalid["coverage_recorded"])

if __name__=="__main__":unittest.main()
