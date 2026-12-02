from copy import deepcopy

import pytest

from app.domains.scorecards import storage, technical_output, technical_shadow_replay
from app.domains.scorecards.final import calculate_final, technical_stage4_score
from app.domains.scorecards.technical_shadow import candidate
from app.domains.scorecards.technical_sources import archive_url
from test_auto_rebalance_audit_durability import anyio_backend, audit_db

SESSIONS = ["2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30", "2026-12-01"]
CUTOFF = "2026-12-02T09:00:00+05:30"


def packet(listing="NSE:HELD", *, split=False):
    venue = listing.partition(":")[0]
    instrument = "INE001A01036"
    closes = {day: f"{day}T15:30:00+05:30" for day in ["2026-11-23", *SESSIONS, "2026-12-02"]}
    records = []
    for index, day in enumerate(SESSIONS):
        factor = 2 if split and index < 2 else 1
        price = 100 + index * 4
        records.append({"kind": "daily_bar", "basis": "venue-raw", "isin": instrument,
                        "as_of": closes[day], "url": archive_url(venue, day),
                        "published_at": f"{day}T18:00:00+05:30", "open": factor * price,
                        "high": factor * (price + 4), "low": factor * (price - 1),
                        "close": factor * (price + 3), "volume": 5000})
    actions = [{"date": SESSIONS[2], "kind": "split", "multiplier": 2}] if split else []
    ledger = {"listing": listing, "input_hash": "frozen-ledger", "vintage": "prospective", "as_of": CUTOFF,
              "observed_at": CUTOFF, "session": SESSIONS[-1], "score": 72, "coverage": "Complete", "factors": {},
              "reason": "", "readiness": {}, "sources": {"stock": {
                  "instrument": instrument, "action_url": "exchange actions", "actions": actions}}}
    return {"version": 3, "technical": {listing: ledger}, "calendars": {venue: closes}, "listings": {listing: records}}, ledger


@pytest.mark.parametrize("listing", ["NSE:HELD", "BSE:500325", "NSE:M_M"])
def test_shadow_uses_frozen_sessions_and_adjusts_price_changing_actions(listing):
    research, ledger = packet(listing, split=True)
    original = deepcopy(research)
    adjusted = candidate(research, listing, ledger)
    plain, plain_ledger = packet(listing)
    unbroken = candidate(plain, listing, plain_ledger)
    assert adjusted["sessions"] == SESSIONS
    assert adjusted["score"] == unbroken["score"] == 100
    assert adjusted["net_move"] == unbroken["net_move"]
    assert adjusted["evidence_hash"] == unbroken["evidence_hash"]
    assert research == original


@pytest.mark.parametrize(("edit", "reason"), [
    ({"basis": "unverified-provider"}, "Exact exchange bar unavailable"),
    ({"isin": "INE009A01036"}, "identity or close conflicts"),
    ({"as_of": "2026-12-01T15:29:00+05:30"}, "identity or close conflicts"),
    ({"volume": 0}, "common price basis unavailable"),
    ({"volume": True}, "Invalid exchange price or volume"),
    ({"close": float("nan")}, "common price basis unavailable"),
    ({"published_at": "2026-12-02T09:01:00+05:30"}, "Exact exchange bar unavailable"),
])
def test_shadow_declines_unverified_missing_or_invalid_candles(edit, reason):
    listing = "NSE:HELD"
    research, ledger = packet(listing)
    research["listings"][listing][-1].update(edit)
    result = candidate(research, listing, ledger)
    assert result["score"] is None
    assert reason in result["reason"]


def test_shadow_never_replaces_a_missing_session_and_marks_reconstruction():
    listing = "NSE:HELD"
    research, ledger = packet(listing)
    latest = research["listings"][listing][-1]
    latest["published_at"] = "2026-12-02T09:01:00+05:30"
    ledger["observed_at"] = "2026-12-02T09:05:00+05:30"
    assert candidate(research, listing, ledger)["score"] is None
    ledger["vintage"] = "later reconstruction"
    result = candidate(research, listing, ledger)
    assert result["score"] == 100 and result["vintage"] == "later reconstruction"
    closes = research["calendars"]["NSE"]
    closes[SESSIONS[1]] = "invalid"
    assert candidate(research, listing, ledger)["reason"] == "Invalid exchange close for an expected session"


def test_conflicting_candles_and_unresolved_actions_decline_scoring():
    listing = "NSE:HELD"
    research, ledger = packet(listing, split=True)
    bars = research["listings"][listing]
    bars.append({**bars[-1], "close": bars[-1]["close"] - 1})
    assert candidate(research, listing, ledger)["score"] is None
    bars.pop()
    ledger["sources"]["stock"]["actions"][0]["multiplier"] = None
    assert candidate(research, listing, ledger)["score"] is None


def basket(listing="NSE:HELD"):
    research, ledger = packet(listing)
    manifest = {"market": "india", "as_of": CUTOFF, "stocks": [{"listing": listing, "settled": 2, "units": 2}]}
    output = technical_output.saved_rows(manifest, research, {}, [], [], compact_grades={listing: (-3, 100)})
    output["stage4_method"] = "legacy"
    outputs = {"technical": output}
    policy = {"weights": {"technical": 100}, "factors": {}, "actions": {}}
    saved = {"policy": policy, "rows": calculate_final(manifest, outputs, policy)}
    return saved, manifest, outputs, research


def test_basket_replay_keeps_published_grade_immutable_and_reports_eligibility_drift():
    saved, manifest, outputs, research = basket()
    incumbent = outputs["technical"]["rows"][0]
    assert incumbent["legacy_shadow"]["score"] == 100
    assert technical_stage4_score(incumbent, outputs["technical"]) == 0
    assert saved["rows"][0]["action"] == "Sell All"
    snapshot = deepcopy((saved, manifest, outputs, research))
    result = technical_shadow_replay.compare_basket(saved, manifest, outputs, research)
    assert (result["paired"], result["exact_grade"], result["mean_absolute_change"]) == (1, 0, 100)
    assert (result["action_changed"], result["lost_eligibility"], result["quantity_changed"]) == (1, 1, 1)
    assert (saved, manifest, outputs, research) == snapshot
    saved["rows"][0]["action"] = "Hold"
    stale = technical_shadow_replay.compare_basket(saved, manifest, outputs, research)
    assert stale["status"] == "Published baseline could not be reproduced"
    assert stale["baseline_difference"]["field"] == "action"
    assert "action_changed" not in stale


def test_basket_tracks_coverage_losses_only_when_original_evidence_is_available():
    saved, manifest, outputs, research = basket()
    research = deepcopy(research)
    research["listings"]["NSE:HELD"].pop()
    full = technical_shadow_replay.compare_basket(saved, manifest, outputs, research)
    assert (full["status"], full["shadow_scored"], full["lost_eligibility"]) == ("Compared", 0, 1)
    assert full["comparison_kind"] == "Coverage loss only"
    research["technical"]["NSE:HELD"]["input_hash"] = "different"
    incomplete = technical_shadow_replay.compare_basket(saved, manifest, outputs, research)
    assert incomplete["status"] == "Original evidence incomplete for full basket comparison"
    assert "lost_eligibility" not in incomplete


@pytest.mark.anyio
async def test_shadow_report_is_owner_scoped_and_uses_original_packet(audit_db):
    async with audit_db.sessions() as db:
        async def publish(workflow_id, sequence, *, version="old"):
            saved, manifest, outputs, research = basket()
            rev = await storage.append(db, workflow_id, "revision", version,
                                       {"manifest": manifest, "digest": version})
            source = await storage.append(db, workflow_id, "packet", version,
                                          {"research": research}, revision_id=rev.id)
            tech = await storage.append(db, workflow_id, "attempt", version, {
                "card": "technical", "settings": {"packet_id": source.id}, "result": outputs["technical"],
            }, revision_id=rev.id)
            return await storage.append(db, workflow_id, "final", version, {"result": {
                **saved, "attempts": {"technical": tech.id}, "revision_id": rev.id, "sequence": sequence,
                "manifest_hash": rev.digest,
            }}, revision_id=rev.id)

        db.add(storage.Workflow(id=7002, user_id=8, portfolio="india", sequence=42, label="Other owner"))
        db.add(storage.Workflow(id=7003, user_id=7, portfolio="indmoney_us", sequence=42, label="US basket"))
        await db.flush()
        await publish(7001, 42)
        latest = await publish(7001, 42, version="new")
        await publish(7002, 42)
        await publish(7003, 42)
        report = await technical_shadow_replay.report(db, 7)
        assert report["status"] == "Shadow only"
        assert report["compared_baskets"] == 1
        assert report["grade_comparisons"] == 1
        assert report["coverage_only_comparisons"] == 0
        assert [row["final_id"] for row in report["baskets"]] == [latest.id]
        assert report["baskets"][0]["prospective_scored"] == 1
