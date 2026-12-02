from datetime import date, timedelta
from types import SimpleNamespace

from app.domains.scorecards import technical_output as output
from app.domains.scorecards import technical_records as records
from app.domains.scorecards.prompts import build_prompt


CUT = "2026-12-02T09:00:00+05:30"
KEY, OTHER, THIRD = "NSE:TEST", "NSE:SECOND", "NSE:THIRD"
DAYS = [(date(2026, 11, 27) + timedelta(days=i)).isoformat() for i in range(5)]


def fixture(keys=(KEY, OTHER, THIRD)):
    manifest = {"market": "india", "as_of": CUT, "stocks": [{"listing": key} for key in keys]}
    bars = [{"kind": "daily_bar", "as_of": day+"T15:30:00+05:30",
             "open": 20 + i, "high": 25 + i, "low": 19 + i, "close": 21 + i} for i, day in enumerate(DAYS)]
    ledger = {
        "score": 0, "coverage": "Complete", "reason": "", "as_of": CUT,
        "factors": {"Trend": {"value": 80, "points": 7.5},
                    "Relative strength": {"value": 20, "points": -6}},
        "readiness": {"setup": "20-session range", "entry": "Waiting"},
        "sources": {"stock": {"last_bar": bars[-1]}},
    }
    research = {"version": 3, "technical": {key: {**ledger, "input_hash": key} for key in keys},
                "calendars": {"NSE": DAYS}, "listings": {key: bars for key in keys}}
    return SimpleNamespace(id=1, manifest=manifest), research


def test_missing_packet_keeps_frozen_listing_and_real_zero():
    revision, research = fixture((KEY, OTHER))
    del research["technical"][OTHER]
    result = output.saved_rows(revision.manifest, research, {}, [], [])
    complete, pending = result["rows"]
    assert complete["listing"] == KEY and complete["score"] == 0
    assert complete["reason"] == "Trend +7.5 pts · Relative strength -6.0 pts"
    assert pending["listing"] == OTHER and pending["score"] is None
    assert pending["coverage"] == "Insufficient data"
    assert pending["technical_v3"]["input_hash"]
    assert result["technical_counts"]["commentary_eligible"] == 1
    assert result["technical_counts"]["commentary_missing"] == 1
    assert result["technical_counts"]["evidence_gaps"] == {
        "Technical evidence packet unavailable for this listing": [OTHER],
    }


def test_compact_records_bind_unique_ids_and_keep_isolated_valid_lines():
    revision, research = fixture()
    keys = (KEY, OTHER, THIRD)
    allowed = output.assignment_contract(keys, research, "commentary")
    response = '\n'.join((
        '[1,"T","R"]', '[2,"T","R"]', '[2,"T","R"]', '[99,"T","R"]',
        '[3,"T","V"]', '[3,', 'wrapper',
    ))
    assert records.response_records(response, allowed) == {KEY: ("T", "R")}
    prompt = build_prompt(revision, "technical", keys, [], research, technical_mode="commentary")
    old = build_prompt(revision, "technical", keys, [], research)
    assert output.HEADER in old and output.HEADER not in prompt
    assert len(prompt) < len(old)/2
    job = SimpleNamespace(id=9, status="partial", response=response, prompt=prompt)
    result = output.project(revision.manifest, [(job, 0, keys, [], research)])
    assert [row["score"] for row in result["rows"]] == [0, 0, 0]
    assert result["rows"][0]["raw_rows"][0]["Strongest driver"] == "Trend +7.5 pts"
    assert result["rows"][1]["raw_rows"] == []
    assert result["technical_counts"]["commentary"] == 1


def test_legacy_grader_is_separate_and_requires_frozen_candles():
    revision, research = fixture((KEY, OTHER))
    research["listings"][OTHER] = research["listings"][OTHER][1:]
    assert output.legacy_eligible(research, KEY)
    assert not output.legacy_eligible(research, OTHER)
    allowed = output.assignment_contract([KEY, OTHER], research, "legacy")
    assert records.response_records("[1,true]\n[2,1]", allowed) == {}
    prompt = build_prompt(revision, "technical", [KEY], [], research, technical_mode="legacy")
    assert records.MODE_MARKERS["legacy"] in prompt
    assert '"trend"' not in prompt.lower()
    job = SimpleNamespace(id=12, status="completed", response="[1,0]", prompt=prompt)
    result = output.project(revision.manifest, [(job, 0, [KEY], [], research)])
    graded, waiting = result["rows"]
    assert graded["score"] == 0 and graded["legacy_score"] == 50
    assert graded["legacy_grade_job"] == 12 and graded["raw_rows"] == []
    assert waiting["legacy_score"] is None
    assert result["technical_counts"]["commentary"] == 0
    assert result["technical_counts"]["legacy_scored"] == 1


def test_retries_only_carry_fields_bound_to_unchanged_evidence():
    revision, research = fixture((KEY, OTHER))
    previous = {"rows": [
        {"listing": KEY, "technical_v3": {"input_hash": KEY}, "commentary_job": 3,
         "raw_rows": [{"Strongest driver": "Trend +7.5 pts"}], "legacy_score": 50},
        {"listing": OTHER, "technical_v3": {"input_hash": "different"}, "commentary_job": 4,
         "raw_rows": [{"Strongest driver": "changed"}], "legacy_score": 60},
    ]}
    merged = output.carry_parent(research, previous)
    saved = output.saved_rows(revision.manifest, merged, merged["carried_comments"], [], [])
    assert saved["rows"][0]["commentary_job"] == 3 and saved["rows"][0]["legacy_score"] == 50
    assert saved["rows"][1]["commentary_job"] is None and saved["rows"][1]["legacy_score"] is None
    assert "carried_comments" not in research


def test_old_markdown_jobs_keep_valid_siblings():
    good = [KEY, "0", "Complete", "Range", "Waiting", "Trend", "Volume", "", "PRICE", "0"]
    separator = "| " + " | ".join(["---"]*len(output.COLUMNS)) + " |"
    row = "| " + " | ".join(good) + " |"
    accepted, _ = output.annotations(f"{output.HEADER}\n{separator}\n{row}\n| {OTHER} | 0 |",
                                     {KEY: ["PRICE"], OTHER: ["PRICE"]})
    assert set(accepted) == {KEY}
