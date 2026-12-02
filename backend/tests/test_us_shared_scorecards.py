from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.domains.scorecards import prompts, threat_us, us_market
from app.domains.scorecards.threat_coverage import plan
from test_auto_rebalance_audit_durability import audit_db, anyio_backend


def test_us_session_cutoff_uses_early_close():
    before = us_market.sessions(datetime.fromisoformat("2026-11-27T17:59:59+00:00"), 5)
    after = us_market.sessions(datetime.fromisoformat("2026-11-27T18:00:00+00:00"), 5)
    assert "2026-11-26" not in after
    assert "2026-11-27" not in before
    assert after["2026-11-27"] == "2026-11-27T13:00:00-05:00"


@pytest.mark.asyncio
async def test_us_threats_use_frozen_shared_contract(monkeypatch):
    stamp = "2026-11-25T15:00:00-05:00"
    filing = {"url": "https://www.sec.gov/Archives/issuer.htm", "as_of": stamp,
              "title": "10-Q", "excerpt": "The company's semiconductor business is subject to new export restrictions. Its funding costs may rise."}
    fed = {"kind": "official_release", "url": "https://www.federalreserve.gov/release.htm",
           "as_of": stamp, "title": "Release", "excerpt": "The committee set a new target range.", "categories": ["C2"]}

    async def issuers(*args, **kwargs):
        return {"NASDAQ:ONE": {"cik": 42, "documents": [filing]}}

    async def histories(*args, **kwargs):
        return {"2026-11-25": stamp}, {}

    async def releases(*args):
        return [fed]

    monkeypatch.setattr(us_market, "issuer_packets", issuers)
    monkeypatch.setattr(us_market, "histories", histories)
    monkeypatch.setattr(threat_us, "fed_releases", releases)
    monkeypatch.setattr(threat_us, "independent_releases", AsyncMock(return_value=[]))
    manifest = {"market": "us", "as_of": "2026-11-27T18:00:00+00:00",
                "stocks": [{"listing": "NASDAQ:ONE"}, {"listing": "NYSE:TWO"}]}
    result = await threat_us.collect(manifest)
    assert set(plan(result)["NASDAQ:ONE"]) == {"C1", "C2", "C5", "C6"}
    assert "NYSE:TWO" not in plan(result)
    assert result["history_gaps"]["NYSE:TWO"]["missing_sessions"] == ["2026-11-25"]
    result["targets"] = plan(result)
    prompt = prompts.build_prompt(SimpleNamespace(id=7, digest="hash", manifest=manifest),
                                  "threats", ["NASDAQ:ONE"], [], result)
    assert prompt.startswith("[INDEPENDENT_SCORECARD:us:threats:7]")
    assert "[ENABLE_WEB_SEARCH]" not in prompt
    assert "exposure_quote" in prompt


def verified_history(key, schedule):
    return {day: {"as_of": timestamp, "listing": key, "kind": "daily_bar",
                  "url": "https://example.test/prices", "basis": "provider-split-adjusted",
                  "open": 100+i, "high": 104+i, "low": 99+i, "close": 103+i,
                  "volume": 100_000 + i * 1_000}
            for i, (day, timestamp) in enumerate(schedule.items())}


@pytest.mark.asyncio
async def test_active_technical_and_pairwise_share_verified_us_inputs(monkeypatch):
    from app.domains.scorecards import pair_evidence, pair_plan, technical_us, technical_v3

    cutoff = datetime.fromisoformat("2026-11-27T18:00:00+00:00")
    schedule = us_market.sessions(cutoff, 60)
    first, second = "NASDAQ:ONE", "NYSE:TWO"
    manifest = {"market": "us", "owner_id": 7, "as_of": cutoff.isoformat(),
                "stocks": [{"listing": first}, {"listing": second}]}

    async def histories(keys, *_args, **_kwargs):
        return schedule, {key: verified_history(key, schedule) if key != second else {} for key in keys}

    monkeypatch.setattr(us_market, "histories", histories)
    data = await technical_us.collect(manifest)
    ledger = data["technical"][first]
    assert ledger["coverage"] == "Complete"
    assert ledger["benchmark"] == us_market.BENCHMARK
    assert ledger["factors"]["Relative strength"]["value"] == 50
    assert set(ledger["factors"]) == set(technical_v3.WEIGHTS)
    assert data["technical"][second]["score"] is None
    assert first in data["legacy_baselines"]
    packet = pair_evidence.reconcile(manifest, data, {})
    assert pair_plan.ready(packet["packets"][first])
    assert not pair_plan.ready(packet["packets"][second])
    assert pair_plan.plan([first, second], packet, "full")[0] == []


def test_us_bottom_requires_all_eight_factors():
    from app.domains.bottom_fishing import strategy
    from app.domains.scorecards import bottom_us
    from test_us_bottom_scorecard import sessions_and_prices

    days, prices, benchmark = sessions_and_prices()
    keys = [day.isoformat() for day in days]
    prices = {day.isoformat(): bar for day, bar in prices.items()}
    benchmark = {day.isoformat(): bar for day, bar in benchmark.items()}
    sparse = bottom_us.shared_score("NASDAQ:TEST", keys, prices, benchmark)
    assert sparse["score"] is None
    assert set(sparse["points"]) == {"bounce", "proximity", "strength", "recovery"}
    current = bottom_us.shared_score("NASDAQ:TEST", keys, prices, benchmark,
                                     {"roce": 18., "sales": 20., "profit": 12., "leverage": 0.1})
    assert set(current["points"]) == set(strategy.WEIGHTS)
    assert current["score"] == round(sum(current["points"].values()), 2)
    assert bottom_us.shared_score("NASDAQ:TEST", keys, benchmark, benchmark)["setup_state"] == "no_setup"


def test_us_fundamentals_respect_the_cutoff_and_comparable_basis():
    from app.domains.scorecards import financials_us

    def fact(start, end, filed, value, accession):
        return {"start": start, "end": end, "filed": filed, "val": value, "form": "10-Q", "accn": accession}

    earlier = fact("2025-07-01", "2025-09-30", "2025-10-15", 100, "old")
    closed = fact("2026-07-01", "2026-09-30", "2026-10-17", 125, "recent")
    future = fact("2026-07-01", "2026-09-30", "2026-11-27", 180, "future")
    issuer = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [earlier, closed, future]}}}}}
    cutoff = datetime.fromisoformat("2026-11-27T18:00:00+00:00")
    result = financials_us.bottom_facts(issuer, cutoff)
    assert result["sales"] == 25 and result["accessions"]["sales"] == ["recent", "old"]
    assert "profit" not in result and "leverage" not in result


def test_us_rebalance_prompt_and_frozen_trade_validation():
    from app.domains.scorecards import rebalance_output

    packet = {"units": 2.75, "settled": 2.75, "price": 75}
    assert rebalance_output.trade({"action": "Sell All"}, packet) == (-2.75, [])
    packet["settled"] = None
    assert rebalance_output.trade({"action": "Sell All"}, packet)[1] == ["settled"]
    assert rebalance_output.instructions(7, {"as_of": "cutoff", "listings": {}}, market="us").startswith(
        "[INDEPENDENT_SCORECARD:us:rebalance:7]")
    assert rebalance_output.instructions(7, {"as_of": "cutoff", "listings": {}}).startswith(
        "[INDEPENDENT_SCORECARD:india:rebalance:7]")


def test_final_redistributes_missing_us_weights_preserving_india():
    from app.domains.scorecards.final import score_listing
    from app.domains.scorecards.investor_profiles import VERSION

    key = "NASDAQ:ONE"
    tables = {"threats": {key: {"score": 70, "coverage": "Complete", "assessed": 8}}}
    attempts = {"threats": {"assessment_version": 3, "shared_method_version": 1}}
    config = {"weights": {"rebalance": 35, "technical": 25, "threats": 20, "pairwise": 20},
              "factors": {}, "formula_version": VERSION}
    us, complete = score_listing(key, "us", tables, attempts, config)
    india, _ = score_listing(key, "india", tables, attempts, config)
    assert us["final"] == 70 and us["available_weight"] == 100 and not complete
    assert india["final"] == 54 and india["available_weight"] == 20


@pytest.mark.anyio
async def test_us_normal_entry_points_snapshot_shared_versions(audit_db, monkeypatch):
    from unittest.mock import AsyncMock

    from app.domains.scorecards import rebalance_readiness, router, storage, technical_sources, technical_us

    monkeypatch.setenv("CREDX_US_SHARED_SCORECARDS", "technical,pairwise,rebalance")
    stamp = "2026-11-27T18:00:00+00:00"
    cutoff = datetime.fromisoformat(stamp)
    schedule = us_market.sessions(cutoff, 60)
    listing = "NASDAQ:ONE"

    async def histories(keys, *_args, **_kwargs):
        return schedule, {key: verified_history(key, schedule) for key in keys}

    monkeypatch.setattr(us_market, "histories", histories)
    monkeypatch.setattr(us_market, "issuer_packets", AsyncMock(return_value={}))
    launch = AsyncMock()
    monkeypatch.setattr(router.CreateRunUseCase, "execute", launch)
    owner = SimpleNamespace(id=7, username="test")
    targets = [{"provider": "deepseek", "model": "deepseek-v4-flash"}]
    stocks = [{"listing": listing, "exchange": "NASDAQ", "symbol": "ONE", "name": "One", "units": 0,
               "origin": "contender", "settled": 0}]
    manifest = {"market": "us", "owner_id": 7, "as_of": stamp, "stocks": stocks, "evidence": [],
                "sequence": 42, "currency": "USD"}
    metrics = await technical_us.collect(manifest)

    async def history(*_args, **_kwargs):
        return metrics

    monkeypatch.setattr(technical_sources, "collect", history)

    async with audit_db.sessions() as db:
        db.add(storage.Workflow(id=7002, user_id=7, portfolio="indmoney_us", sequence=42, label="US Run #42"))
        await db.commit()
        rev = await storage.append(db, 7002, "revision", "parity", {"manifest": manifest, "digest": "test"})
        await db.commit()
        rebalance_packet = {"version": 4, "readiness_version": 1, "notices": [],
                            "packets": {listing: {"units": 0, "settled": 0, "refs": {}, "allowed": {}}}}
        frozen = await storage.append(db, 7002, "packet", "rebalance-preflight-v1", {"research": rebalance_packet}, revision_id=rev.id)
        await db.commit()
        monkeypatch.setattr(rebalance_readiness, "prepare", AsyncMock(return_value=frozen))

        for card, version, value in (("technical", "scoring_version", 3), ("pairwise", "pair_protocol", 3),
                                     ("rebalance", "rebalance_version", 2)):
            req = router.Start(request_key=card, sequence=42, targets=targets, evidence_only=True)
            response = await router.start_scorecard("indmoney_us", rev.id, card, req, db, owner)
            assert response["run_id"] is None
            result = await router.attempt_result("indmoney_us", response["id"], db, owner)
            assert result[version] == value and result["shared_method_version"] == 1
            assert result["rows"][0]["listing"] == listing
        launch.assert_not_awaited()


def test_nasdaq_fallback_keeps_a_continuous_closed_window():
    cutoff = datetime.fromisoformat("2026-11-27T18:00:00+00:00")
    schedule = us_market.sessions(cutoff, 5)
    days = list(schedule)
    candles = [
        {"date": datetime.fromisoformat(day).strftime("%m/%d/%Y"),
         "open": f"${price}", "high": f"${price+2}", "low": f"${price-2}",
         "close": f"${price}", "volume": "100,000"}
        for day, price in zip(days, (50, 51, 100, 102, 103))
    ]
    payload = {"symbol": "SPY", "tradesTable": {"rows": candles}}
    fallback = us_market.nasdaq_records(payload, us_market.BENCHMARK, cutoff, schedule, "https://api.nasdaq.com/")
    assert list(fallback) == days[2:]
    assert fallback[days[-1]]["as_of"] == "2026-11-27T13:00:00-05:00"
    assert us_market.nasdaq_records({**payload, "symbol": "OTHER"}, us_market.BENCHMARK,
                                    cutoff, schedule, "https://api.nasdaq.com/") == {}


def test_us_debt_includes_separately_reported_short_borrowings():
    from app.domains.scorecards.financials_us import bottom_facts

    def point(value):
        return {"units": {"USD": [{"end": "2026-09-30", "filed": "2026-10-17", "val": value,
                                    "form": "10-K", "accn": "filing"}]}}

    tags = {"StockholdersEquity": point(100), "LongTermDebtCurrent": point(12),
            "LongTermDebtNoncurrent": point(25), "CommercialPaper": point(8)}
    cutoff = datetime.fromisoformat("2026-11-27T18:00:00+00:00")
    assert bottom_facts({"facts": {"us-gaap": tags}}, cutoff)["leverage"] == .45
    tags["DebtCurrent"] = point(20)
    assert bottom_facts({"facts": {"us-gaap": tags}}, cutoff)["leverage"] == .45


@pytest.mark.anyio
async def test_bottom_fishing_us_library_and_method_share_the_local_market(audit_db, monkeypatch):
    from app.domains.scorecards import board

    monkeypatch.setenv("CREDX_US_SHARED_SCORECARDS", "bottom")
    async with audit_db.sessions() as db:
        settings = await board.read_board(db, 7, "indmoney_us")
        catalogue = await board.present(db, 7, settings, portfolio="indmoney_us")
    summary = next(item["summary"] for item in catalogue["catalog"] if item["id"] == "bottom")
    us = board.methodology("bottom", "indmoney_us")
    assert us["summary"] == summary and "eight factors" in summary
    assert "SPY" in summary and "SEC" in summary and "NSE" not in summary
    assert "ROCE" in us["prompt"] and "NSE" in board.methodology("bottom", "india")["summary"]
