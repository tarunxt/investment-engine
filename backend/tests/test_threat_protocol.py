import json
from types import SimpleNamespace

import pytest

from app.domains.scorecards import threat_protocol as protocol
from app.domains.scorecards.prompts import HEADERS, build_prompt
from app.domains.scorecards.threat_output import project


CUTOFF = "2026-12-02T12:30:00+00:00"
SOURCE_TIME = "2026-12-02T12:00:00+00:00"
EXCERPT = "The issuer reported a supplier outage and suspended production for three weeks."


def event(key, category, source="filing", **extra):
    return {"id":protocol.assignment_id(key, category),"status":"adverse","source_id":source,
            "scenario_id":"supply-outage-"+category,"trigger":"Production remains suspended after three weeks",
            "likelihood":4,"band":"5_to_10","confidence":"high","evidence_quote":"supplier outage and suspended production",
            "reason":"The outage disrupts current production",**extra}


def encode(records):
    return json.dumps({"records":records}, separators=(",", ":"))


def packet(key, *categories):
    return {"threat_version":2,"threat_protocol":1,"exposure_required":True,
            "targets":{key:list(categories)},"matrix":{key:{cat:["filing"] for cat in categories}},
            "sources":{"filing":{"kind":"exchange_notice","url":"https://example.org/filings/one",
                                 "as_of":SOURCE_TIME,"excerpt":EXCERPT}}}


def queued(response, bundle, job_id=1, status="completed"):
    return SimpleNamespace(id=job_id, response=response, status=status), 0, list(bundle["targets"]), [], bundle


@pytest.mark.parametrize("market,listing", [("india", "NSE:ABC"), ("indmoney_us", "NASDAQ:ABC")])
def test_compact_frozen_contract_and_safe_projection_for_both_markets(market, listing):
    other = listing.replace("ABC", "OTHER")
    manifest = {"market":market,"as_of":CUTOFF,
                "stocks":[{"listing":listing,"units":812723,"average_cost":987568},{"listing":other}]}
    bundle = packet(listing, "C1", "C2", "C6", "C8")
    rendered = build_prompt(SimpleNamespace(id=1, manifest=manifest), "threats", [listing], [], bundle)
    assert protocol.MARKER in rendered and protocol.OFFLINE_MARKER in rendered
    assert "812723" not in rendered and "987568" not in rendered and "https://example.org/filings/one" not in rendered
    assert "Independently research" not in rendered and "Leading threat |" not in rendered
    records = [event(listing,"C1",band="20_or_more"),event(listing,"C2"),event(listing,"C6"),
               {"id":listing+"/C8","status":"reviewed_no_material_event","source_id":"filing","reason":"No material signal"}]
    result = project(manifest, [queued(encode(records), bundle)])
    assert [row["listing"] for row in result["rows"]] == [listing, other]
    row, uncovered = result["rows"]
    assert row["stock_threat"] == pytest.approx(70.4) and row["score"] == pytest.approx(29.6)
    assert row["extreme"] and row["leading_threat"]["category"] == "C1"
    assert row["category_assessments"]["C8"]["status"] == "reviewed_no_material_event"
    assert row["categories"]["Liquidity/positioning"] is None and uncovered["score"] is None
    assert result["threat_counts"]["returned_cells"] == 4 and result["threat_counts"]["verified_cells"] == 3


def test_schema_rejects_bad_cells_without_dropping_valid_siblings():
    listing = "NYSE:ABC"
    targets = {listing:["C1","C2","C3","C4"]}
    a = event(listing,"C1")
    b = event(listing,"C2", likelihood=True)
    c = event(listing,"C3")
    d = event(listing,"C4", reason="contains an escaped pipe | safely")
    response = encode([a,b,c,{**c,"band":"20_or_more"},d,event("NASDAQ:OUTSIDER","C1")])
    found, issues = protocol.parse_records(response, targets)
    assert set(found) == {(listing,"C1"),(listing,"C4")}
    assert set(issues) == {None,(listing,"C2"),(listing,"C3")}
    duplicate_field = json.dumps(c).replace('"likelihood": 4','"likelihood": 4, "likelihood": 5')
    truncated = '{"records":['+json.dumps(a)+','+duplicate_field+',{"id":"bad'
    found, issues = protocol.parse_records(truncated, targets)
    assert found == {(listing,"C1"):a}
    assert "Incomplete" in issues[None] and "duplicate" in issues[listing,"C3"]
    broken_middle = '{"records":['+json.dumps(a)+',{"id":"NYSE:ABC/C3","reason":},'+json.dumps(d)+']}'
    found, _ = protocol.parse_records(broken_middle, targets)
    assert set(found) == {(listing,"C1"),(listing,"C4")}


def test_point_in_time_issuer_exposure_and_true_unknown_for_safety():
    listing = "NSE:ABC"
    bundle = packet(listing,"C1","C2","C3","C6","C8")
    manifest = {"stocks":[{"listing":listing}],"as_of":CUTOFF}
    bundle["sources"]["future"] = {**bundle["sources"]["filing"],"received_at":"2026-12-02T12:30:01Z"}
    bundle["sources"]["macro"] = {**bundle["sources"]["filing"],"kind":"official_release"}
    bundle["sources"]["absence"] = {**bundle["sources"]["filing"], "excerpt":"The issuer has no exposure to foreign trade."}
    bundle["matrix"][listing].update(C1=["absence"],C2=["future"],C3=["macro"],C8=["absence"])
    bundle["issuer_sources"] = {listing:["filing"]}
    decisions = [event(listing,"C2", source="future"),event(listing,"C3", source="macro",exposure_source_id="filing",exposure_quote="falsely attributed exposure"),
                 {"id":listing+"/C6","status":"inconclusive","reason":"Incomplete filing"},
                 *({"id":listing+"/"+category,"status":"evidenced_clear","source_id":"absence","reason":"Explicit zero exposure",
                    "confidence":"high","clear_quote":"no exposure to foreign trade"} for category in ("C1","C8"))]
    result = project(manifest,[queued(encode(decisions),bundle)])
    row = result["rows"][0]
    assert row["assessed"] == 1 and row["score"] is None
    assert row["categories"]["Geopolitics/trade"] == 0
    assert row["categories"]["Liquidity/positioning"] is None
    assert row["category_assessments"]["C2"]["status"] == "evidence_rejected"
    assert row["category_assessments"]["C3"]["status"] == "evidence_rejected"
    assert row["category_assessments"]["C6"]["status"] == "inconclusive"


def test_newer_evidence_supersedes_same_scenario_and_unusable_retry_keeps_prior():
    listing = "NYSE:ABC"
    bundle = packet(listing,"C6")
    manifest = {"stocks":[{"listing":listing}],"as_of":CUTOFF}
    first = queued(encode([event(listing,"C6")]),bundle)
    revised = packet(listing,"C6")
    revised["sources"]["revision"] = {**bundle["sources"]["filing"],"as_of":"2026-12-02T12:15:00Z","url":"https://example.org/filings/two"}
    revised["matrix"][listing]["C6"].append("revision")
    second = queued(encode([event(listing,"C6", source="revision", band="20_or_more")]),revised,job_id=2)
    third = queued(encode([event(listing,"C6", source="unassigned")]),revised,job_id=3)
    row = project(manifest,[first,second,third])["rows"][0]
    assert row["categories"]["Company/governance"] == 80 and row["extreme"]
    assert row["category_assessments"]["C6"]["source_id"] == "revision"
    assert [entry["Disposition"] for entry in row["evidence"]] == ["Superseded by newer frozen evidence","Accepted","Excluded: Source is outside the assigned listing/category evidence"]
    assert row["evidence"][1]["Source"].endswith("/two")


def test_venue_source_stays_exact_and_unsafe_price_basis_has_no_score():
    listing = "NASDAQ:AB-C"
    bundle = packet(listing, "C8")
    source = bundle["sources"]["filing"]
    source.update(kind="venue_sessions", listing="NYSE:AB-C", observations={"comparable_price_basis": True})
    manifest = {"stocks":[{"listing":listing}],"as_of":CUTOFF}
    job = queued(encode([event(listing,"C8")]), bundle)
    assert project(manifest,[job])["rows"][0]["assessed"] == 0
    source.update(listing=listing, observations={"comparable_price_basis": False})
    assert project(manifest,[job])["rows"][0]["assessed"] == 0
    source.update(observations={"comparable_price_basis": True})
    assert project(manifest,[job])["rows"][0]["categories"]["Liquidity/positioning"] == 48


def test_archived_markdown_keeps_accepted_source_and_rejects_nonclear_zero():
    listing = "NSE:ABC"
    bundle = packet(listing, "C3", "C6")
    bundle.pop("threat_protocol")
    bundle["sources"]["macro"] = {**bundle["sources"]["filing"],"kind":"official_release",
                                  "url":"https://example.org/releases/macro"}
    bundle["matrix"][listing]["C6"].append("macro")
    manifest = {"stocks":[{"listing":listing}],"as_of":CUTOFF}
    accepted = {"category":"C6","source_id":"filing","scenario_id":"outage","trigger":"Output suspended",
                "impact":3,"likelihood":4,"confidence":"high","downside":"5% to 10%","rationale":"Loss of production"}
    evidence = [accepted,{**accepted,"source_id":"macro"},{**accepted,"category":"C3","scenario_id":"zero","impact":0}]
    headers = HEADERS["threats"]
    response = "\n".join("| "+" | ".join(cells)+" |" for cells in
                        [headers,["---"]*len(headers),["NSE","ABC",*["—"]*8,"Outage","—",json.dumps(evidence)]])
    row = project(manifest,[queued(response,bundle)])["rows"][0]
    verified = [entry for entry in row["evidence"] if entry["Disposition"] == "Accepted"]
    assert len(verified) == 1 and verified[0]["source_id"] == "filing"
    assert verified[0]["Source"] == "https://example.org/filings/one"
    assert row["categories"]["Domestic economy"] is None


def _inconclusive_fillers(key, category, source="filing"):
    return {"id":key+"/"+category,"status":"inconclusive","reason":"No verified issuer exposure",
            "source_id":source,"scenario_id":None,"trigger":None,"likelihood":None,"band":None,
            "confidence":None,"evidence_quote":None,"exposure_source_id":None,"exposure_quote":None,
            "event_date":None,"clear_quote":None}


@pytest.mark.parametrize("venue", ["NSE", "NASDAQ"])
def test_uniform_provider_inconclusive_records_render_without_fabricating_scores(venue):
    listings = [f"{venue}:E{i}" for i in range(10)]
    bundle = packet(listings[0], "C6")
    bundle["targets"] = {key:["C6"] for key in listings}
    bundle["matrix"] = {key:{"C6":["filing"]} for key in listings}
    reply = encode([_inconclusive_fillers(key,"C6") for key in listings])
    decisions, issues = protocol.parse_records(reply, bundle["targets"])
    assert len(decisions) == 10 and not issues
    assert set(decisions[listings[0],"C6"]) == {"id","status","reason","source_id"}
    manifest = {"stocks":[{"listing":key} for key in listings],"as_of":CUTOFF}
    result = project(manifest,[queued(reply,bundle)])
    assert result["threat_counts"]["returned_cells"] == 10 and result["threat_counts"]["verified_cells"] == 0
    for row in result["rows"]:
        assert row["score"] is None and row["evidence"] == []
        assert row["category_assessments"]["C6"] == {
            "status":"inconclusive","reason":"No verified issuer exposure","source_id":"filing"}


def test_null_fillers_preserve_required_data_identity_and_duplicate_checks():
    key = "NSE:ABC"
    targets = {key:["C1","C2","C3","C4","C5","C6","C7"]}
    response = encode([
        event(key,"C1",clear_quote=None),
        event(key,"C2",clear_quote="An unrelated quoted claim"),
        event(key,"C3",unknown_placeholder=None),
        event(key,"C4",scenario_id=None),
        {**_inconclusive_fillers(key,"C5"),"likelihood":4},
        _inconclusive_fillers(key,"C6"),
        _inconclusive_fillers("NASDAQ:ABC","C7"),
    ]).replace('"scenario_id":null,"trigger":null,"likelihood":null',
               '"scenario_id":null,"trigger":null,"likelihood":null,"likelihood":null')
    decisions, issues = protocol.parse_records(response,targets)
    assert set(decisions) == {(key,"C1")}
    assert set(issues) == {None,*((key,cat) for cat in ("C2","C3","C4","C5","C6"))}


def test_inconclusive_diagnostic_source_must_still_be_assigned_and_point_in_time():
    key = "NASDAQ:ABC"
    bundle = packet(key,"C6","C7","C8")
    bundle["sources"]["late"] = {**bundle["sources"]["filing"],"received_at":"2026-12-02T12:30:01Z"}
    bundle["matrix"][key]["C7"] = ["late"]
    reply = encode([_inconclusive_fillers(key,"C6",source="unknown"),_inconclusive_fillers(key,"C7",source="late"),
                    _inconclusive_fillers(key,"C8",source=None)])
    result = project({"stocks":[{"listing":key}],"as_of":CUTOFF},[queued(reply,bundle)])
    states = result["rows"][0]["category_assessments"]
    assert all(states[category]["status"] == "evidence_rejected" for category in ("C6","C7"))
    assert states["C8"]["status"] == "inconclusive" and "source_id" not in states["C8"]
    assert result["threat_counts"]["verified_cells"] == 0
