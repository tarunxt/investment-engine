import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from fakeredis.aioredis import FakeRedis
from lxml import html

from app.domains.bottom_fishing import cloud_score, issuer, market, store
from app.domains.bottom_fishing.column_facts import sheet
from app.domains.bottom_fishing.strategy import WEIGHTS, evaluate


STAMP = datetime(2026, 11, 26, 14, 45, tzinfo=market.INDIA)
ISIN = "INE179A01014"


def support():
    return dict(low=100, high=140, width=40, breakout=103, stop=96, target=136,
                discovery=100.5, previous=102, tick=.05, member=True, bounce=.9, isin=ISIN)


def test_disabled_score_factors_need_no_evidence_and_nan_cannot_score():
    weights = {field: 100 if field == "bounce" else 0 for field in WEIGHTS}
    scored = evaluate(support(), 104, 102, None, None, weights)
    assert scored["score"] == 90 and scored["reason_code"] == "qualified"
    assert len(scored["points"]) == 8 and scored["points"]["roce"] == 0
    unknown = evaluate(support(), 104, 102, 0, dict(roce=float("nan"), sales=25, profit=25, leverage=0), WEIGHTS)
    assert "score" not in unknown and "roce" not in unknown["points"]
    assert unknown["reason_code"] == "missing_score_evidence"
    assert evaluate(support(), 99, 98, None, None, weights)["reason_code"] == "support_broken"


@pytest.mark.anyio
async def test_native_and_selected_inputs_are_retained_and_shadow_reuses_quotes(monkeypatch):
    settings = store.Settings().model_dump()
    settings["setup_shadow"] = True
    settings["score_inputs"] = dict(current=True, sources={"NSE:OTHER": ["external"]},
                                   runs={"external": [12]}, fingerprint="parity")
    report = dict(complete=True, rows=[dict(exchange=exchange, symbol=symbol) for exchange, symbol in
                                      [("NSE", "GO"), ("NSE", "NO"), ("BSE", "ONLY")]])

    async def daily(client, cache, stamp, observations, discovery):
        for row in observations:
            if row["symbol"] == "OTHER":
                row["evidence_reason"] = "missing_daily_history"
            else:
                row.update(identity_matches=True, universe=row["symbol"] == "GO", liquidity=True,
                           low=100, high=140, rebound=True, touches=True)
        return {"NSE:GO": support()}, 100, {"universe": 3, "covered": 2}

    async def candles(client, key, stamp, guard):
        closes = (100, 100) if key == "benchmark" else (100.5, 104)
        return [{"end": end.isoformat(), "close": close} for end, close in
                zip((stamp - timedelta(minutes=5), stamp), closes, strict=True)]

    monkeypatch.setattr(market, "daily", daily)
    quote = AsyncMock(side_effect=candles)
    finance = AsyncMock(return_value=dict(roce=25, sales=25, profit=25, leverage=0))
    monkeypatch.setattr(market, "candles", quote)
    monkeypatch.setattr(market, "facts", finance)
    result = await cloud_score.finish_screen(None, None, None, {"NSE:GO": "stock", market.BENCH: "benchmark"},
                                             settings, STAMP, {}, report, {})
    rows = {row["symbol"]: row for row in result["rows"]}
    assert set(rows) == {"NSE:GO", "NSE:NO", "BSE:ONLY", "NSE:OTHER"}
    assert rows["NSE:GO"]["points"]["recovery"] == 0
    assert rows["NSE:NO"]["setup_state"] == "no_setup"
    assert rows["BSE:ONLY"]["reason_code"] == "unsupported_venue"
    assert rows["NSE:OTHER"]["sources"] == ["external"]
    assert rows["NSE:OTHER"]["reason_code"] == "missing_daily_history"
    shadow = {row["symbol"]: row for row in result["setup_shadow"]["rows"]}
    assert shadow["NSE:GO"]["points"]["recovery"] == 3.5
    assert quote.await_count == 2 and finance.await_count == 1


@pytest.mark.anyio
async def test_later_cached_candle_does_not_suppress_historical_gap_repair(monkeypatch):
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "fixture")
    later = (STAMP + timedelta(minutes=5)).isoformat()
    history = [(STAMP - timedelta(minutes=n)).isoformat() for n in (10, 5)]
    instrument = "NSE_EQ|" + ISIN
    cache_key = f"upstox:five-minute:v1:{instrument}:{STAMP.date()}"

    def provider(request):
        return httpx.Response(200, json={"data": {"candles": [[at, 100, 102, 98, 101, 500] for at in history]}})

    async with FakeRedis(decode_responses=True) as cache, httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
        await cache.set(cache_key, json.dumps({later: {"end": later, "close": 111}}))
        guard = AsyncMock()
        guard.redis = cache
        guard.admit.return_value = True
        rows = await market.candles(client, instrument, STAMP, guard)
        assert rows[-1]["end"] == STAMP.isoformat() and rows[-1]["close"] == 101
        assert rows == await market.candles(client, instrument, STAMP, guard)
        guard.admit.assert_awaited_once()


@pytest.mark.anyio
async def test_historical_financials_use_observed_vintage_and_frozen_issuer_identity():
    async with FakeRedis(decode_responses=True) as cache:
        history = issuer.verified_facts_key("NSE:A", ISIN) + ":history"
        old = {"isin": ISIN, "quarter": "Sep 2026", "roce": 10}
        new = {"isin": ISIN, "quarter": "Sep 2026", "roce": 30}
        await cache.zadd(history, {json.dumps(old): (STAMP - timedelta(days=1)).timestamp(),
                                   json.dumps(new): (STAMP + timedelta(days=1)).timestamp()})
        assert await issuer.facts(None, cache, "NSE:A", isin=ISIN, cutoff=STAMP) == old
        failed = await issuer.facts(None, cache, "NSE:A", isin="INE121A01024", cutoff=STAMP)
        assert "historical cutoff" in failed["error"]


def test_shifted_and_duplicate_rows_cannot_supply_financial_values():
    root = html.fromstring("""<section id='quarters'><table><thead><tr><th></th><th>Sep 2026</th><th>Sep 2025</th></tr>
     </thead><tbody><tr><td>Sales</td><td>10</td></tr><tr><td>Profit</td><td>1</td><td>2</td></tr>
     <tr><td>Profit</td><td>3</td><td>4</td></tr><tr><td>Other</td><td>(1,200)</td><td>2</td></tr>
     </tbody></table></section>""")
    assert sheet(root, "quarters", strict=True) == {"Other": {"Sep 2026": -1200, "Sep 2025": 2}}


@pytest.mark.asyncio
async def test_adjusted_setup_cache_requires_matching_evidence_and_rules(monkeypatch):
    from unittest.mock import Mock
    from fakeredis.aioredis import FakeRedis
    from app.domains.bottom_fishing import market
    from app.domains.bottom_fishing.discovery import Discovery

    method = Mock(return_value=({"trend": True}, {"isin": "INE000A01001"}))
    monkeypatch.setattr(market, "daily_pattern", method)
    rows = {"NSE:ONE": ([{"close": 100, "as_of": "2026-11-30T15:30:00+05:30"}], .05, "INE000A01001", True)}
    async with FakeRedis() as cache:
        await market.prepared_patterns(cache, Discovery(), "rules-a", rows)
        again = await market.prepared_patterns(cache, Discovery(), "rules-a", rows)
        assert again["NSE:ONE"][1]["isin"] == "INE000A01001"
        assert method.call_count == 1
        await market.prepared_patterns(cache, Discovery(), "rules-b", rows)
        rows["NSE:ONE"][0][0]["close"] = 101
        await market.prepared_patterns(cache, Discovery(), "rules-a", rows)
        assert method.call_count == 3
