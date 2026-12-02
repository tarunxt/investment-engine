"""Synthetic fixtures exercise the protocol and never populate production reports."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
import json

import pytest

from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing import store
from app.domains.scorecards import bottom_validation as validation, storage, us_bfs
from test_auto_rebalance_audit_durability import audit_db, anyio_backend

DAY = date(2026, 12, 2)


def close(day, market):
    return datetime.combine(day, time(15, 30) if market == "india" else time(16), validation.ZONE[market])


def observations(market):
    us = market == "indmoney_us"
    a, b = ("NASDAQ:ONE", "NASDAQ:TWO") if us else ("NSE:ONE", "NSE:TWO")
    ids = ["us:SEC:1:ONE", "us:SEC:2:TWO"] if us else ["INE000A01011", "INE000A01012"]
    field = "identity" if us else "isin"
    rows = [
        {"listing": a, "score": 80, "points": {}, "evidence": {"financial_shadow": {"version": 2, "score": 60}}},
        {"listing": b, "score": 70, "points": {}, "evidence": {"financial_shadow": {"version": 2, "score": 95}}},
    ]
    cut = close(DAY, market)
    return {"id": 1, "published": cut + timedelta(minutes=3), "started": cut, "as_of": cut,
            "stocks": {a: {field: ids[0]}, b: {field: ids[1]}}, "rows": rows,
            "shadow": {a: {"score": 60}, b: {"score": 95}}}


def archive(market, receipt):
    us = market == "indmoney_us"
    days = [DAY + timedelta(days=i) for i in (0, 1, 2, 5, 6, 7)]
    dates = {d.isoformat(): close(d, market).isoformat() for d in days}
    asset = validation.BENCHMARK[market]
    keys = [*receipt["stocks"], asset]
    ids = [validation.listing_identity(s, us=us) for s in receipt["stocks"].values()]
    sources = [{"instrument": x, "action_url": "https://fixture.test/actions", "actions": []}
               for x in [*ids, asset if us else "INF000A01013"]]
    histories = {
        key: [
            {"kind": "daily_bar", "as_of": close(day, market).isoformat(),
             "received_at": (close(day, market) + timedelta(seconds=1)).isoformat(),
             "basis": "provider-split-adjusted" if us else "venue-raw", "feed": "fixture-feed",
             "isin": source["instrument"] if not us else None, "url": "https://fixture.test/bars",
             "listing": key, "security_identity": source["instrument"] if us else None,
             "open": 100, "low": 99, "high": 125, "close": (100 + i * rise), "volume": 1_000}
            for i, day in enumerate(days)
        ] for key, source, rise in zip(keys, sources, [1, 3, 0])
    }
    return close(days[-1], market) + timedelta(minutes=4), {
        "version": 3, "calendars": {k.partition(":")[0]: dates for k in keys}, "listings": histories,
        "benchmark": histories[asset],
        "technical": {k: {"sources": {"stock": source, "benchmark": sources[-1]}}
                      for k, source in zip(keys, sources)},
    }


@pytest.mark.parametrize("market", ["india", "indmoney_us"])
def test_exact_matured_next_session_costed_labels_for_both_markets(market):
    source = observations(market)
    decision = validation.parse_receipt(source, market)
    price_archive = archive(market, source)
    readiness = {h: defaultdict(int) for h in validation.HORIZONS}
    reports = validation.statistics([decision], [price_archive], report_at=price_archive[0],
                                    portfolio=market, top=1, cost_bps=10, readiness=readiness)
    active = reports["holdout", 5, "active"][0]
    shadow = reports["holdout", 5, "shadow"][0]
    assert active["net"] == pytest.approx(1.05 * .999 / 1.001 - 1)
    assert shadow["excess"] > active["excess"]
    assert shadow["adverse"] == pytest.approx(-.01)
    assert not reports["holdout", 10, "active"]
    assert readiness[5]["labeled_dates"] == 1
    assert readiness[10]["maturity_unconfirmed_dates"] == 1
    assert not validation.statistics([decision], [price_archive], report_at=price_archive[0] - timedelta(seconds=1),
                                     portfolio=market, top=1, cost_bps=10)


@pytest.mark.parametrize("market", ["india", "indmoney_us"])
@pytest.mark.parametrize("defect", ["identity", "bar_identity", "unknown_action", "missing_entry", "late_price"])
def test_unknown_labels_are_excluded_for_both_variants(market, defect):
    source = observations(market)
    decision = validation.parse_receipt(source, market)
    at, prices = archive(market, source)
    key = source["rows"][0]["listing"]
    if defect == "identity":
        prices["technical"][key]["sources"]["stock"]["instrument"] = "different"
    elif defect == "bar_identity":
        field = "isin" if market == "india" else "security_identity"
        prices["listings"][key][1][field] = "different"
    elif defect == "unknown_action" and market == "india":
        prices["technical"][key]["sources"]["stock"]["actions"] = [{"date": "2026-12-04", "multiplier": None}]
    elif defect == "unknown_action":
        prices["listings"][key][3]["basis"] = "nasdaq-continuous"
    elif defect == "missing_entry":
        prices["listings"][key].pop(1)
    else:
        prices["listings"][key][1]["received_at"] = (at + timedelta(seconds=1)).isoformat()
    assert not validation.statistics([decision], [(at, prices)], report_at=at, portfolio=market, top=1, cost_bps=10)


def test_earliest_genuine_publication_wins_when_separate_days_share_entry_session():
    source = observations("india")
    decision = validation.parse_receipt(source, "india")
    at, packet = archive("india", source)
    calendar = packet["calendars"]["NSE"]
    entry = (DAY + timedelta(days=5)).isoformat()
    earlier = {**decision, "published": close(DAY + timedelta(days=2), "india"), "receipt_id": 2}
    later = {**earlier, "published": close(DAY + timedelta(days=4), "india"), "receipt_id": 3}
    assert validation.anchored_entry([(at, packet)], earlier["published"], "india") == entry
    assert validation.anchored_entry([(at, packet)], later["published"], "india") == entry
    assert entry in calendar
    # Distinct horizons are irrelevant for this shortened calendar. Readiness
    # still counts only the earliest of the two publications.
    readiness = {h: defaultdict(int) for h in validation.HORIZONS}
    validation.statistics([later, earlier], [(at, packet)], report_at=at, portfolio="india", top=1,
                          cost_bps=10, readiness=readiness)
    assert readiness[5]["paired_score_dates"] == 1


def test_original_freeze_rejects_us_replay_of_old_market_session_and_duplicate_inputs():
    receipt = observations("indmoney_us")
    assert validation.parse_receipt(receipt, "indmoney_us") is not None
    later = receipt["published"] + timedelta(days=1)
    assert validation.parse_receipt({**receipt, "started": later, "published": later}, "indmoney_us") is None
    receipt["rows"].append(receipt["rows"][0])
    assert validation.parse_receipt(receipt, "indmoney_us") is None


def test_gate_requires_predeclared_cost_top_and_matured_paired_sample_with_no_auto_promotion():
    params = {"top": 5, "start": validation.DEVELOPMENT_START, "cost_bps": 10, "portfolio": "india", "limited": False}
    result = defaultdict(list)
    assert validation.review_gate(result, [], **params)["status"] == "awaiting_maturity"
    result["holdout", 20, "active"] = [{"excess": 0.0}] * 10
    result["holdout", 20, "shadow"] = [{"excess": .01}] * 10
    assert validation.review_gate(result, [], **params)["status"] == "insufficient_evidence"
    decision = validation.parse_receipt(observations("india"), "india")
    result["holdout", 20, "active"] *= 4
    result["holdout", 20, "shadow"] *= 4
    view = validation.review_gate(result, [decision], **params)
    assert view["eligible_for_review"] is True
    assert view["promoted"] is False
    assert validation.review_gate(result, [decision], **{**params, "top": 4})["status"] == "exploratory"


@pytest.mark.anyio
async def test_owner_and_market_filter_across_og_and_paper_receipts(audit_db):
    stamp = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    as_of = stamp.astimezone(validation.ZONE["india"]).date()
    if as_of < validation.DEVELOPMENT_START:
        pytest.skip("The prospective trial is not yet open for this environment clock")
    pairs = {"symbol": "NSE:ONE", "score": 80}
    shadow = {"version": 2, "rows": [pairs]}
    async with audit_db.sessions() as db:
        db.add_all([storage.Workflow(id=9011, user_id=8, portfolio="india", sequence=521, label="Outside owner"),
                    storage.Workflow(id=9012, user_id=7, portfolio="indmoney_us", sequence=522, label="Outside market")])
        await db.flush()
        for workflow in (7001, 9011, 9012):
            rev = await storage.append(db, workflow, "revision", "inputs", {"manifest": {"stocks": []}})
            result = {"as_of": stamp.isoformat(), "native_output": {"state": {"setup_shadow": shadow}},
                      "rows": [{**pairs, "listing": pairs["symbol"]}]}
            attempt = await storage.append(db, workflow, "attempt", "review",
                                           {"card": "bottom", "settings": {"setup_shadow": True}, "result": result},
                                           revision_id=rev.id)
            attempt.row.status = "completed"
            attempt.row.created_at = attempt.row.updated_at = stamp.replace(tzinfo=None)
            for i in range(2):
                packet = await storage.append(db, workflow, "packet", f"research-{i}", {"research": {"version": 3}})
                packet.row.created_at = (stamp - timedelta(seconds=i)).replace(tzinfo=None)
        for owner, action, request in ((7, store.STAGE_OUTPUT + "score", 10), (7, store.REVIEW, 10),
                                       (7, store.REVIEW, 11), (8, store.STAGE_OUTPUT + "score", 12)):
            db.add(ActivityLog(user_id=owner, action=action, created_at=stamp.replace(tzinfo=None),
                       details=json.dumps({"request_id": request, "state": {"rows": [pairs],
                                           "market_as_of": stamp.isoformat(), "setup_shadow": shadow}})))
        db.add(ActivityLog(user_id=7, action=us_bfs.FINISHED, created_at=stamp.replace(tzinfo=None),
                           details=json.dumps({"state": {"rows": [pairs], "setup_shadow": shadow}})))
        await db.commit()
        og = await validation.evaluate(db, 7, "india", as_of)
        paper = await validation.evaluate(db, 7, "india", as_of, scope="paper")
        with_packet = await validation.evaluate(db, 7, "india", as_of, top=1)
    assert with_packet["evidence"]["technical_packets"] == 1
    assert og["evidence"]["attempts"] == 1 and paper["evidence"]["attempts"] == 2
    assert og["evidence"]["scope"] == "og" and paper["evidence"]["scope"] == "paper"
    assert og["status"] == paper["status"] == "awaiting_maturity"
    assert og["metrics"] == paper["metrics"] == []
