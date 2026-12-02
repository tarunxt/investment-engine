import json
from types import SimpleNamespace

import pytest

from app.domains.scorecards.threat_output import apply_measured_facts, project
from app.domains.scorecards.threat_protocol import candidate, prompt


CUTOFF = "2026-12-02T12:30:00+00:00"
PUBLISHED = "2026-12-02T12:00:00+00:00"
VENUE_DAYS = ("2026-11-24", "2026-11-25", "2026-11-27", "2026-11-30", "2026-12-01")


def venue_packet(listing, market, *, basis=None, split=False):
    india = market == "india"
    basis = basis or ("venue-raw" if india else "provider-split-adjusted")
    stamp = "T15:30:00+05:30" if india else "T16:00:00-05:00"
    days = VENUE_DAYS
    rows = []
    for index, day in enumerate(days):
        price = 50 if split and index > 1 else 100 + index
        rows.append({"kind":"daily_bar","listing":listing,"isin":"INE000A01001" if india else None,
                     "as_of":day+stamp,"url":"https://exchange.example/ohlcv/"+day,"basis":basis,
                     "open":price,"low":price-2,"high":price+7,"close":price+3,
                     "volume":160 if index == 4 else 100})
    return {"kind":"venue_sessions","listing":listing,"as_of":rows[-1]["as_of"],
            "url":rows[-1]["url"],"sessions":rows}


def fixture(market):
    india = market == "india"
    listing = "NSE:ABC" if india else "NASDAQ:ABC"
    stock = {"listing":listing, "isin":"INE000A01001"} if india else {"listing":listing,"cik":1111}
    currency = "INR" if india else "USD"
    filing = {"kind":"exchange_notice","listing":listing,"as_of":PUBLISHED,"url":"https://issuer.example/filing/one",
              "excerpt":"There is substantial doubt about our ability to continue as a going concern. "
                        "There is no indication that we breached our debt covenants.",
              "financial_facts":[{"concept":"Revenue","value":100,"unit":currency,
                                  "period_start":"2026-04-01","period_end":"2026-09-30"},
                                 {"concept":"Debt","value":0,"unit":currency,"period_end":"2026-09-30"},
                                 {"concept":"InvalidUnit","value":1,"unit":"crores","period_end":"2026-09-30"}]}
    if india:
        filing["issuer_isin"] = stock["isin"]
    else:
        filing["cik"] = stock["cik"]
    bundle = {"threat_version":2,"threat_protocol":1,"sources":{"filing":filing,"bars":venue_packet(listing,market)},
              "matrix":{listing:{"C6":["filing"],"C8":["bars"]}},"targets":{listing:["C6","C8"]}}
    manifest = {"market":market,"as_of":CUTOFF,"stocks":[stock],"unresolved":[{
        "exchange":"?","symbol":"PREF","origin":"holding","reason":"Identity needs review","job_id":39}]}
    return manifest, bundle, currency


@pytest.mark.parametrize("market", ["india", "indmoney_us"])
def test_verified_observations_are_available_before_model_dispatch_for_both_markets(market):
    manifest, packet, currency = fixture(market)
    projected = project(manifest, [], fact_packet=packet)
    row = projected["rows"][0]
    assert projected["fact_method_version"] == 1
    assert projected["threat_counts"]["measured_fact_cells"] == 2
    assert projected["threat_counts"]["verified_cells"] == 0 and row["score"] is None
    assert projected["unresolved_inputs"] == [{"exchange":"?","symbol":"PREF","origin":"holding","reason":"Identity needs review"}]
    issuer = {fact["code"]:fact for fact in row["measured_facts"]["C6"]}
    prices = {fact["code"]:fact for fact in row["measured_facts"]["C8"]}
    assert set(issuer) == {"Revenue","Debt","going_concern_statement"}
    assert issuer["Revenue"]["value"] == 100 and issuer["Revenue"]["unit"] == currency
    assert issuer["Debt"]["value"] == 0 and issuer["Debt"]["period_end"] == "2026-09-30"
    assert issuer["going_concern_statement"]["value"] is True and issuer["going_concern_statement"]["quote"]
    assert prices["latest_volume_ratio"]["value"] == 1.6 and prices["last_close"]["unit"] == currency
    assert prices["last_close"]["source_as_of"].startswith("2026-12-01")


def test_measurements_reject_mismatched_issuer_late_price_and_incomparable_returns():
    manifest, packet, _ = fixture("india")
    filing = packet["sources"]["filing"]
    filing["issuer_isin"] = "INE000A01002"
    price_rows = packet["sources"]["bars"]["sessions"]
    price_rows[-1]["received_at"] = "2026-12-02T12:30:01+00:00"
    result = project(manifest,[],fact_packet=packet)
    assert result["threat_counts"]["measured_fact_cells"] == 0
    key = manifest["stocks"][0]["listing"]
    packet["sources"]["bars"] = venue_packet(key,"india",split=True)
    measured = project(manifest,[],fact_packet=packet)["rows"][0]["measured_facts"]["C8"]
    facts = {fresh["code"]:fresh["value"] for fresh in measured}
    assert facts["comparable_price_basis"] is False
    assert not set(facts) & {"close_return_ratio", "high_low_range_over_last_close", "latest_volume_ratio", "preceding_mean_volume"}


def test_facts_keep_archived_scores_and_show_unresolved_without_a_source_packet():
    manifest, packet, _ = fixture("indmoney_us")
    result = {"rows":[{"listing":manifest["stocks"][0]["listing"],"score":71,"assessed":3}],"threat_counts":{"verified_cells":3}}
    apply_measured_facts(result,manifest)
    assert result["unresolved_inputs"][0]["symbol"] == "PREF"
    assert "fact_method_version" not in result
    apply_measured_facts(result,manifest,packet)
    assert result["rows"][0]["score"] == 71 and result["rows"][0]["assessed"] == 3
    assert result["threat_counts"] == {"verified_cells":3,"measured_fact_cells":2}


def test_quote_offsets_are_category_specific_and_only_source_backed_dates_are_published():
    manifest, packet, _ = fixture("indmoney_us")
    listing = manifest["stocks"][0]["listing"]
    claim = "The issuer's debt covenant waiver expires January 15, 2027."
    aside = "The operations unit reported a plant outage on 2026-12-09."
    filing = packet["sources"]["filing"]
    filing["excerpt"] = claim + "\n\n" + aside
    filing["passage_spans"] = [{"start":0,"end":len(claim),"source_start":350,"categories":["C6"]},
                               {"start":len(claim)+2,"end":len(filing["excerpt"]),"source_start":850,"categories":["C7"]}]
    base = {"id":listing+"/C6","status":"adverse","source_id":"filing","scenario_id":"waiver-expiry",
            "reason":"The issuer must refinance before expiry","trigger":"Waiver expires","likelihood":4,
            "band":"5_to_10","confidence":"medium","evidence_quote":claim}

    def row(record):
        job = SimpleNamespace(id=91,status="completed",response=json.dumps({"records":[record]}))
        return project(manifest,[(job,0,[listing],[],packet)])["rows"][0]

    result = row({**base,"event_date":"2027-01-15"})
    assert result["assessed"] == 1 and result["score"] is None
    assert result["catalysts"][0]["days_until"] == 44
    assert result["leading_threat"]["event_date"] == "2027-01-15"
    passage = result["evidence"][0]["claim_provenance"]["passage"]
    assert passage["excerpt_start"] == 0 and passage["excerpt_end"] == len(claim) and passage["source_start"] == 350
    assert len(passage["sha256"]) == 64 and passage["quote"] == claim
    wrong_date = row({**base,"event_date":"2026-12-09"})
    assert wrong_date["assessed"] == 1 and "catalysts" not in wrong_date and wrong_date["leading_threat"]["event_date"] is None
    wrong_category = row({**base,"evidence_quote":aside})
    assert wrong_category["assessed"] == 0 and wrong_category["category_assessments"]["C6"]["status"] == "evidence_rejected"


def test_macro_source_requires_an_issuer_anchor_for_the_same_category():
    manifest, packet, _ = fixture("india")
    key = manifest["stocks"][0]["listing"]
    market_quote = "Policy rates rose by 25 basis points."
    packet["sources"]["release"] = {"kind":"official_release","as_of":PUBLISHED,
                                     "url":"https://regulator.example/release/rate","excerpt":market_quote}
    packet["matrix"][key].update(C2=["release"],C3=["release"])
    packet["targets"][key].extend(["C2","C3"])
    packet["issuer_sources"] = {key:["filing"]}
    packet["issuer_sources_by_category"] = {key:{"C3":["filing"]}}
    exposure = "The company has floating-rate liabilities tied to the domestic policy rate."
    other = "Our documented foreign exchange exposure arises from overseas borrowings."
    filing = packet["sources"]["filing"]
    filing["excerpt"] = exposure + "\n\n" + other
    filing["passage_spans"] = [{"start":0,"end":len(exposure),"exposure_categories":["C3"]},
                               {"start":len(exposure)+2,"end":len(filing["excerpt"]),"exposure_categories":["C2"]}]
    rendered = prompt(SimpleNamespace(id=4,manifest=manifest), [key], packet)
    assert key+"/C2" not in rendered and key+"/C3" in rendered
    record = {"status":"adverse","source_id":"release","scenario_id":"rates","reason":"Higher funding costs",
              "trigger":"Higher policy rates","likelihood":3,"band":"2_to_5","confidence":"medium",
              "evidence_quote":market_quote,"exposure_source_id":"filing","exposure_quote":exposure}
    _, missing = candidate(record,key,"C2",packet,CUTOFF)
    assert "Issuer exposure" in missing
    evidenced, error = candidate(record,key,"C3",packet,CUTOFF)
    assert error is None and evidenced["claim_provenance"]["issuer_exposure"]["source_id"] == "filing"
    _, wrong_span = candidate({**record,"exposure_quote":other},key,"C3",packet,CUTOFF)
    assert "Issuer exposure" in wrong_span
