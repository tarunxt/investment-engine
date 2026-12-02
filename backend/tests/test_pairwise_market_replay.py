from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest

from app.domains.runs.models import AutoRebalanceWorkflow
from app.domains.scorecards import storage, us_market
from app.domains.scorecards.evaluation import compare_dates, evaluate, saved_decision
from app.domains.scorecards.final import calculate_final
from app.domains.scorecards.investor_profiles import VERSION
from app.domains.scorecards.pair_plan import pair_schedule, project_rows
from app.domains.scorecards.pair_trial import archived_balanced_votes, compare, saved_trials, trial_attempt
from app.domains.scorecards.research import INDIA, NEW_YORK
from test_auto_rebalance_audit_durability import anyio_backend, audit_db


def archive(venue):
    keys = [f"{venue}:S{i:02}" for i in range(12)]
    focal = keys[0]
    chosen = set(pair_schedule(keys, "balanced"))
    votes = {}
    for edge in pair_schedule(keys):
        winner = edge[0]
        if focal in edge and edge in chosen:
            winner = edge[1]
        votes[edge] = {1: {"result": winner, "slot": 1}}
    packets = {k: {"features": {"return_5_pct": i / 10, "relative_20_pct": i / 10,
                              "volatility_20_pct": 2, "distance_sma50_pct": i / 10},
                   "sources": {"1": {"url": "https://example.test/source"}}} for i, k in enumerate(keys)}
    return keys, project_rows(votes, keys), packets


def scenario(venue, market):
    keys, rows, packets = archive(venue)
    manifest = {"stocks": [{"listing": k, "settled": 0, "units": 0} for k in keys], "market": market}
    core = {"rows": [{"listing": k, "score": 90, "coverage": "Complete"} for k in keys]}
    method = {"shared_method_version": 1} if market == "us" else {}
    pair = {**method, "rows": rows, "pair_counts": {"mode": "full"}}
    outputs = {"rebalance": core, "technical": core, "threats": core, "pairwise": pair}
    policy = {"weights": {"rebalance": 20, "technical": 20, "threats": 20, "pairwise": 40},
              "factors": {}, "actions": {}, "formula_version": VERSION}
    return keys, packets, manifest, outputs, policy


@pytest.mark.parametrize("venue,market", [("NSE", "india"), ("NASDAQ", "us")])
def test_replay_projects_actual_sample_counts_into_stage4(venue, market):
    keys, packets, manifest, outputs, policy = scenario(venue, market)
    focal = keys[0]
    pair = outputs["pairwise"]
    archive_subset = archived_balanced_votes(pair["rows"], keys)
    trial = trial_attempt(pair, archive_subset, keys)
    row = next(r for r in trial["rows"] if r["listing"] == focal)
    assert (row["wins"], row["losses"], row["valid"], row["expected"]) == (0, 8, 8, 8)
    assert trial.get("shared_method_version") == pair.get("shared_method_version")
    assert trial["pair_counts"]["mode"] == "balanced"

    initial = next(r for r in calculate_final(manifest, outputs, policy) if r["listing"] == focal)
    changed = next(r for r in calculate_final(manifest, {**outputs, "pairwise": trial}, policy) if r["listing"] == focal)
    assert initial["action"] == "Buy New" and changed["action"] == "Hold"
    assert changed["coverage"]["pairwise"] == "Balanced trial"
    assert changed["score_details"]["pairwise"]["used"] == pytest.approx(100 * 2 / 12)

    replay = compare(manifest, outputs, policy, packets=packets)
    assert focal in replay["action_changes"]
    assert replay["balanced_pairs"] == 48
    shadow = replay["shadow"]
    assert shadow["archive_only"] and shadow["deterministic"]["paid_pairs_simulated"] == 0
    assert 0 < shadow["selective"]["paid_pairs_simulated"] <= 16
    assert shadow["selective"]["judged"] == 48

    pair["rows"][0]["comparisons"].append(pair["rows"][0]["comparisons"][0])
    pair["rows"][0]["comparisons"].extend(
        {"opponent": opponent, "verdict": focal} for edge in archive_subset
        if focal in edge for opponent in edge if opponent != focal
    )
    assert compare(manifest, outputs, policy) is None


def test_performance_uses_local_date_and_explicit_market_benchmark():
    stamp = datetime(2026, 11, 25, 2, 15, tzinfo=timezone.utc)
    technical = [{"listing": "NASDAQ:US", "technical_v3": {"version": 3}, "score": 90, "legacy_score": 80}]
    decision = saved_decision(stamp, 1, technical, [], {"technical": 20, "pairwise": 10}, NEW_YORK)
    assert decision["day"] == "2026-11-24"
    assert saved_decision(stamp, 1, [], [], {}, INDIA)["day"] == "2026-11-25"
    days = [(stamp.date() + timedelta(days=i)).isoformat() for i in range(22)
            if (stamp.date() + timedelta(days=i)).weekday() < 5]
    prices = {k: {day: {"open": 100, "close": 100} for day in days}
              for k in ("NASDAQ:US", "NYSEARCA:SPY")}
    modes = compare_dates([decision], prices, 1, 10, benchmark_listing="NYSEARCA:SPY",
                          sessions=days, require_pairwise=False)
    assert modes[0]["matured_cohorts"] == 1
    assert modes[2]["mean_net_pct"] == modes[1]["mean_net_pct"]
    assert compare_dates([decision], prices, 1, 10, benchmark_listing="NYSEARCA:SPY")[0]["matured_cohorts"] == 0

    del prices["NYSEARCA:SPY"][days[3]]
    assert compare_dates([decision], prices, 1, 10, benchmark_listing="NYSEARCA:SPY",
                         sessions=days, require_pairwise=False)[0]["matured_cohorts"] == 0


@pytest.mark.anyio
async def test_saved_trials_and_performance_are_scoped_to_us_broker(audit_db):
    async with audit_db.sessions() as db:
        db.add(AutoRebalanceWorkflow(id=7002, user_id=7, portfolio="indmoney_us", sequence=42, label="US Run #42"))
        await db.flush()
        _, packets, manifest, outputs, policy = scenario("NASDAQ", "us")
        revision = await storage.append(db, 7002, "revision", "us-revision", {"manifest": manifest})
        research = await storage.append(db, 7002, "packet", "us-packet", {
            "research": {"version": 2, "benchmark_listing": "NYSEARCA:SPY", "packets": packets}
        }, revision_id=revision.id)
        refs = {}
        for card, output in outputs.items():
            doc = await storage.append(db, 7002, "attempt", card, {
                "card": card, "result": output, "settings": {"packet_id": research.id, "targets": []},
            }, revision_id=revision.id)
            refs[card] = doc.id
        await storage.append(db, 7002, "final", "us-final", {
            "result": {"attempts": refs, "policy": policy}
        }, revision_id=revision.id)
        await db.commit()

        assert await saved_trials(db, 7, "india") == []
        assert await saved_trials(db, 8, "indmoney_us") == []
        trials = await saved_trials(db, 7, "indmoney_us")
        assert trials[0]["portfolio"] == "indmoney_us"
        assert trials[0]["shadow"]["archive_only"] is True
        performance = await evaluate(db, 7, "indmoney_us", 5, 10)
        assert performance["benchmark"] == "NYSEARCA:SPY"
        assert performance["session_timezone"] == "America/New_York"
        assert performance["eligible_workflows"] == 1


@pytest.mark.anyio
async def test_sec_diagnostics_distinguish_empty_and_unavailable_sources(monkeypatch):
    @asynccontextmanager
    async def cache_client():
        yield None

    async def directory(*_):
        return {"NASDAQ:EMPTY": 1, "NASDAQ:INDEX": 2, "NASDAQ:DOC": 3}

    async def download(_, __, url, *___, **____):
        if "/Archives/" in url or "CIK0000000002" in url:
            raise OSError("network issue")
        cik = 1 if "CIK0000000001" in url else 3
        index = dict(acceptanceDateTime=[], form=[], accessionNumber=[], primaryDocument=[])
        if cik == 3:
            index = dict(acceptanceDateTime=["2026-12-01T14:00:00Z"], form=["8-K"],
                         accessionNumber=["0000000003-26-000001"], primaryDocument=["listing.htm"])
        return {"cik": cik, "filings": {"recent": index}}

    monkeypatch.setattr(us_market, "redis_client", cache_client)
    monkeypatch.setattr(us_market, "sec_directory", directory)
    monkeypatch.setattr(us_market, "sec_download", download)
    listings = ["NASDAQ:EMPTY", "NASDAQ:INDEX", "NASDAQ:DOC", "NASDAQ:UNRESOLVED"]
    cutoff = datetime(2026, 12, 2, tzinfo=timezone.utc)
    packets = await us_market.issuer_packets(listings, cutoff, documents=True)
    assert {listing: value["catalyst_status"] for listing, value in packets.items()} == {
        "NASDAQ:EMPTY": "no_recent_filings", "NASDAQ:INDEX": "issuer_index_unavailable",
        "NASDAQ:DOC": "filing_documents_unavailable", "NASDAQ:UNRESOLVED": "issuer_identity_unresolved",
    }

    async def failed_directory(*_):
        raise OSError("network issue")

    monkeypatch.setattr(us_market, "sec_directory", failed_directory)
    packets = await us_market.issuer_packets(listings, cutoff, documents=True)
    assert all(value["catalyst_status"] == "issuer_directory_unavailable" for value in packets.values())


def test_archived_indian_calendar_shares_year_coverage_with_venue_specific_closures():
    from app.domains.scorecards.technical_sources import session_calendar, verified_calendar_events

    cutoff = datetime(2027, 1, 27, 16, tzinfo=INDIA)
    archive = [
        {"date": "2027-01-26", "closed_exchanges": ["NSE"]},
        {"date": "2027-01-27", "closed_exchanges": 7, "open_exchanges": [None, {"exchange": "BSE", "end_time": 1}]},
        {"date": "2027-02-30", "closed_exchanges": ["BSE"]},
    ]
    verified = list(verified_calendar_events(archive).values())
    assert len(verified) == 1
    assert session_calendar(cutoff, "NSE", []) == {}
    assert "2027-01-26" not in session_calendar(cutoff, "NSE", verified)
    assert "2027-01-27" in session_calendar(cutoff, "NSE", verified)
    assert session_calendar(cutoff, "BSE", []) == {}
    assert "2027-01-26" in session_calendar(cutoff, "BSE", verified)


def test_us_exchange_cutoff_respects_early_closes_and_dst():
    from app.domains.scorecards.us_market_sessions import completed_sessions

    pre_close = datetime(2026, 11, 27, 12, 59, tzinfo=NEW_YORK)
    post_close = datetime(2026, 11, 27, 13, 1, tzinfo=NEW_YORK)
    assert completed_sessions(pre_close, 1)[0][-1].isoformat() == "2026-11-25"
    assert completed_sessions(post_close, 1)[0][-1].isoformat() == "2026-11-27"
    early_march = datetime(2026, 3, 6, 16, tzinfo=NEW_YORK)
    later_march = datetime(2026, 3, 9, 16, tzinfo=NEW_YORK)
    assert completed_sessions(early_march, 1)[1].astimezone(timezone.utc).hour == 21
    assert completed_sessions(later_march, 1)[1].astimezone(timezone.utc).hour == 20
