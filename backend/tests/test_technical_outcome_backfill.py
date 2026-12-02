"""Independent forward outcomes use the frozen decision and dated observations."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from app.domains.scorecards import market_archive, storage, technical_validation
from app.domains.scorecards import technical_outcome_backfill as backfill
from app.domains.scorecards import technical_outcome_evidence as evidence
from app.domains.scorecards.technical_outcome_models import TechnicalOutcomeBatch
from test_auto_rebalance_audit_durability import anyio_backend, audit_db

NOW = datetime(2026, 9, 7, 20, 30, tzinfo=timezone.utc)
US_LISTING, US_ID = 'NASDAQ:NVDA', 'us:["NVDA","XNAS","common"]'
INDIA_LISTING, INDIA_ID = "BSE:TCS", "INE467B01029"


def reference(us):
    if us:
        return evidence.us_market.sessions(NOW, 21), US_LISTING, US_ID
    return evidence.technical_sources.session_calendar(NOW, "BSE", [], 21), INDIA_LISTING, INDIA_ID


def quotes(us, schedule, listing, identity, values, receipt):
    out = {}
    for day, (opening, close) in values.items():
        row = {"kind": "daily_bar", "as_of": schedule[day], "open": opening, "close": close,
               "high": max(opening, close) + 1, "low": min(opening, close) - 1, "volume": 1_300,
               "received_at": receipt.isoformat()}
        if us:
            row.update(listing=listing, security_identity=identity, basis="provider-split-adjusted",
                       feed="yahoo-venue-chart", url="https://query1.finance.yahoo.com/v8/finance/chart/NVDA")
        else:
            row.update(isin=identity, basis="venue-raw", url=market_archive.india_bar_url("BSE", day))
        out[day] = row
    return out


def fixture_row(us, schedule, listing, identity):
    day = next(iter(schedule))
    close = datetime.fromisoformat(schedule[day])
    last = quotes(us, schedule, listing, identity, {day: (95, 100)}, close + timedelta(minutes=1))[day]
    as_of = close + timedelta(minutes=3)
    return {"listing": listing, "score": 80, "legacy_score": None, "coverage": "Complete",
            "technical_v3": {"session": day, "vintage": "prospective", "as_of": as_of.isoformat(),
                             "observed_at": (as_of + timedelta(minutes=1)).isoformat(),
                             "direction": "Bullish", "momentum_baseline": .02, "input_hash": f"{day}/{identity}",
                             "sources": {"stock": {"instrument": identity, "last_bar": last,
                                                   "action_url": "https://www.nseindia.com/actions"}}}}


def actions(decision_day, exit_day, events, *, observed=NOW):
    date_format = lambda day: datetime.fromisoformat(day).strftime("%d-%m-%Y")
    url = ("https://www.nseindia.com/api/corporates-corporateActions?index=equities"
           f"&from_date={date_format(decision_day)}&to_date={date_format(exit_day)}")
    return {"actions": events, "url": url, "observed_at": observed.isoformat()}


def test_india_outcomes_use_bhavcopy_and_exact_entry_and_exit_share_units():
    schedule, listing, identity = reference(False)
    day, entry, later, *_, exit_day = list(schedule)
    row = fixture_row(False, schedule, listing, identity)
    frozen = evidence.freeze(row, us=False)
    assert evidence.horizon(frozen, dict(list(schedule.items())[:-1])) == {}
    assert evidence.horizon(frozen, schedule) == schedule
    bars = quotes(False, schedule, listing, identity, {day: (95, 100), entry: (48, 50), exit_day: (42, 40)}, NOW)
    events = [{"date": entry, "multiplier": 2.}, {"date": later, "multiplier": 1.5}]
    ledger = actions(day, exit_day, events)
    label = evidence.outcome(frozen, schedule, bars, ledger, us=False, observed_at=NOW)
    assert label["entry_session"] == entry and label["exit_session"] == exit_day
    assert label["decision_close_return"] == pytest.approx(.20)
    assert label["next_open_return"] == pytest.approx(.25)
    assert label["share_multiplier"] == 1.5

    assert evidence.outcome(frozen, schedule, bars, actions(entry, exit_day, events),
                            us=False, observed_at=NOW) is None
    assert evidence.outcome(frozen, schedule, bars, actions(day, exit_day, events, observed=NOW - timedelta(days=1)),
                            us=False, observed_at=NOW) is None
    events[1]["multiplier"] = None
    assert evidence.outcome(frozen, schedule, bars, ledger, us=False, observed_at=NOW) is None


def test_us_outcome_requires_exact_venue_and_single_comparable_adjusted_capture():
    schedule, listing, identity = reference(True)
    day, entry, *_, exit_day = schedule
    row = fixture_row(True, schedule, listing, identity)
    frozen = evidence.freeze(row, us=True)
    bars = quotes(True, schedule, listing, identity, {day: (95, 100), entry: (105, 110), exit_day: (130, 126)}, NOW)
    result = evidence.outcome(frozen, schedule, bars, None, us=True, observed_at=NOW)
    assert result["next_open_return"] == pytest.approx(.20)
    assert result["decision_close_return"] == pytest.approx(.26)
    assert result["share_multiplier"] is None

    rebased = deepcopy(bars)
    rebased[day].update(open=47.5, close=50, high=51, low=47)
    assert evidence.outcome(frozen, schedule, rebased, None, us=True, observed_at=NOW) is None
    mixed = deepcopy(bars)
    mixed[entry]["received_at"] = (NOW - timedelta(hours=1)).isoformat()
    assert evidence.outcome(frozen, schedule, mixed, None, us=True, observed_at=NOW) is None
    for bar in bars.values():
        bar.update(feed="nasdaq-history", basis="nasdaq-continuous",
                   url="https://api.nasdaq.com/api/quote/NVDA/historical")
    assert evidence.outcome(frozen, schedule, bars, None, us=True, observed_at=NOW) is None
    row["technical_v3"]["sources"]["stock"]["instrument"] = 'us:["NVDA","XNYS","common"]'
    assert evidence.freeze(row, us=True) is None


async def seed_attempt(db, rows, schedule, *, workflow_id=7001, identity="frozen", recovered_from=None, parent=None):
    listing = rows[0].get("listing", INDIA_LISTING)
    venue = listing.partition(":")[0]
    packet = await storage.append(db, workflow_id, "packet", f"packet-{identity}",
                                  {"research": {"calendars": {venue: schedule}}})
    attempt = await storage.append(
        db, workflow_id, "attempt", identity,
        {"card": "technical", "settings": {"packet_id": packet.id}, "recovered_from": recovered_from,
         "technical_evidence_id": parent,
         "result": {"scoring_version": 3, "rows": rows}},
    )
    attempt.row.status = "completed"
    attempt.row.created_at = NOW.replace(tzinfo=None) - timedelta(days=50)
    return attempt.id


@pytest.mark.anyio
@pytest.mark.parametrize("us", [False, True])
async def test_worker_persists_owner_scoped_outcomes_without_later_scorecard(audit_db, monkeypatch, us):
    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return NOW.astimezone(tz)

    monkeypatch.setattr(backfill, "datetime", Clock)
    schedule, listing, identity = reference(us)
    row = fixture_row(us, schedule, listing, identity)
    day, entry, *_, exit_day = schedule
    portfolio = "indmoney_us" if us else "india"
    workflow = 7002 if us else 7001
    async with audit_db.sessions.begin() as db:
        if us:
            db.add(storage.Workflow(id=workflow, user_id=7, portfolio=portfolio, sequence=43, label="US"))
            await db.flush()
        attempt = await seed_attempt(db, [row], schedule, workflow_id=workflow)
        await seed_attempt(db, [row], schedule, workflow_id=workflow, identity="recovery", recovered_from=attempt)
        await seed_attempt(db, [row], schedule, workflow_id=workflow, identity="analyst", parent=attempt)

    async def read_bars(_, market, identities, exact, known):
        assert market == ("us" if us else "india") and identities == {listing: identity} and known == NOW
        assert day in exact and entry in exact and exit_day in exact
        return {listing: quotes(us, exact, listing, identity, {day: (95, 100), entry: (105, 110), exit_day: (130, 126)}, NOW)}

    async def read_actions(*_):
        return {listing: actions(day, exit_day, [])}

    async def calendar_without_network(*_):
        return []

    async def provider_forbidden(*_, **__):
        pytest.fail("No provider call is required for already verified archived observations")

    monkeypatch.setattr(market_archive, "read_bars", read_bars)
    monkeypatch.setattr(market_archive, "read_action_windows", read_actions)
    monkeypatch.setattr(evidence, "india_calendar", calendar_without_network)
    monkeypatch.setattr(evidence, "india_prices", provider_forbidden)
    monkeypatch.setattr(evidence, "us_prices", provider_forbidden)
    assert await backfill.run_batch(audit_db.sessions) == {"claimed": True, "verified": 1}
    assert await backfill.run_batch(audit_db.sessions) == {"claimed": False, "verified": 0}
    async with audit_db.sessions() as db:
        batch = await db.get(TechnicalOutcomeBatch, attempt)
        assert batch.status == "complete" and batch.lease_token is None
        assert batch.observations[listing]["decision_hash"] == row["technical_v3"]["input_hash"]
        assert (await db.get(storage.Stage, attempt)).summary_json["result"]["rows"] == [row]
        assert not await backfill.has_due(db, NOW)

        local_date = NOW.astimezone(evidence.NEW_YORK if us else evidence.INDIA).date()
        report = await technical_validation.evaluate(db, 7, local_date, portfolio=portfolio)
        assert report["monitoring"]["labeled"] == 1
        assert report["independent_outcomes"]["verified"] == 1
        after = report["independent_outcomes"]["after_cost"]["candidate"]
        assert after["cohorts"] == after["selected"] == after["observed"] == 1
        assert after["mean_net_return"] == pytest.approx((126 / 105) * (.9975 / 1.0025) - 1)
        historical = await technical_validation.evaluate(db, 7, local_date, portfolio=portfolio,
                                                        evidence_cutoff=NOW - timedelta(seconds=1))
        assert historical["independent_outcomes"]["verified"] == 0
        inaccessible = await technical_validation.evaluate(db, 8, local_date, portfolio=portfolio)
        assert inaccessible["independent_outcomes"]["expected"] == 0


@pytest.mark.anyio
async def test_expired_worker_cannot_write_over_new_lease(audit_db):
    schedule, listing, identity = reference(False)
    async with audit_db.sessions.begin() as db:
        await seed_attempt(db, [fixture_row(False, schedule, listing, identity)], schedule)
    old = await backfill.claim(audit_db.sessions, NOW)
    assert old and not await backfill.claim(audit_db.sessions, NOW + timedelta(minutes=1))
    new = await backfill.claim(audit_db.sessions, NOW + timedelta(minutes=4))
    assert new and new.attempt_id == old.attempt_id and new.token != old.token
    assert not await backfill.finish(audit_db.sessions, old, {listing: {"bad": "stale"}}, 1, NOW)
    assert await backfill.finish(audit_db.sessions, new, {}, 1, NOW)
    async with audit_db.sessions() as db:
        batch = await db.get(TechnicalOutcomeBatch, new.attempt_id)
        assert batch.status == "pending" and batch.observations == {}
        assert not await backfill.has_due(db, NOW)
        assert await backfill.has_due(db, NOW + timedelta(hours=13))


def test_missing_highest_ranked_outcome_is_visible_and_cannot_be_replaced_by_lower_pick():
    def item(listing, score, result):
        return {"listing": listing, "issuer": listing, "candidate": score, "next_open_return": result}

    cohorts = {"2026-05-01": [item("A", 100, None), item("B", 80, .20), item("C", 70, .23)]}
    result = technical_validation.after_cost(cohorts, k=2)
    assert result["candidate"] == {"cohorts": 0, "selected": 2, "observed": 1, "mean_net_return": None}


def test_zero_model_cohort_reports_a_paired_momentum_comparison():
    rows = [{"issuer": f"issuer-{score}", "listing": f"NSE:STOCK{score}", "direction": "Bullish",
             "candidate": score, "momentum": 100 - score, "legacy": None, "outcome": score / 100}
            for score in range(70, 75)]
    result = technical_validation.report({"2026-04-10": rows})
    assert result["qualifying_dates"] == 0
    assert result["candidate_vs_momentum"] == {
        "qualifying_dates": 1, "candidate_mean_rank_ic": 1., "momentum_mean_rank_ic": -1.,
    }
