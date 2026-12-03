from datetime import date, datetime, timezone

import httpx
import pytest

from app.domains.bottom_fishing import upstox_data as provider


ISIN = "INE002A01018"
KEY = f"NSE_EQ|{ISIN}"
TOKEN = "test-read-only-token"


class Guard:
    def __init__(self, admitted=True):
        self.admitted = admitted
        self.backoffs = []
        self.calls = 0

    async def admit(self):
        self.calls += 1
        return self.admitted

    async def backoff(self, value):
        self.backoffs.append(value)


def success(data):
    return httpx.Response(200, json={"status": "success", "data": data})


def statement(**fields):
    return {"type": "consolidated", "units_in": "crore", "time_period": "yearly", **fields}


def history(*periods):
    return [{"period": period, "value": value} for period, value in periods]


def test_owner_token_is_not_shared_with_the_existing_display_allowlist(monkeypatch):
    monkeypatch.delenv("BFS2_PRIVATE_UPSTOX_OWNER_USER_ID", raising=False)
    monkeypatch.setenv("UPSTOX_LTP_OWNER_USER_ID", "3")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", TOKEN)
    monkeypatch.setenv("UPSTOX_LTP_ALLOWED_USERNAMES", "other-account")
    assert provider.owner_token(3) == TOKEN
    assert provider.owner_token(4) is None


@pytest.mark.asyncio
async def test_v3_quote_uses_verified_keys_units_and_batch_limit():
    keys = [f"NSE_EQ|INE{i:09}" for i in range(501)]
    observed = datetime(2026, 12, 3, 6, 25, tzinfo=timezone.utc)
    requests = []

    def respond(request):
        assert request.url.path == "/v3/market-quote/quotes"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        batch = request.url.params["instrument_key"].split(",")
        requests.append(batch)
        row = {"last_price": 90, "prev_close_price": 100, "year_low": 80, "year_high": 150,
               "last_trade_time": str(int(observed.timestamp() * 1000)), "net_change": 4}
        return success({str(i): {**row, "instrument_token": key} for i, key in enumerate(batch + ["BSE_EQ|alien"])})

    guard = Guard()
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await provider.quotes(client, guard, TOKEN, keys)
    assert [len(batch) for batch in requests] == [500, 1]
    assert set(result) == set(keys) and guard.calls == 2
    assert result[keys[0]] == {"price": 90, "price_at": observed.isoformat(),
                               "low_52w": 80, "high_52w": 150, "day_return": pytest.approx(-10)}


@pytest.mark.asyncio
async def test_upstox_errors_keep_earlier_evidence_and_back_off():
    guard = Guard()

    def respond(request):
        if request.url.path.endswith("/key-ratios"):
            return success([{"name": "ROCE", "company_value": "10.39%"}])
        return httpx.Response(429, headers={"Retry-After": "73"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        assert await provider.fundamentals(client, guard, TOKEN, ISIN, {"roce", "leverage"}) == {"roce": 10.39}
        with pytest.raises(provider.UpstoxUnavailable) as error:
            await provider.fundamentals(client, guard, TOKEN, ISIN, {"leverage"})
    assert error.value.code == "rate_limit"
    assert guard.backoffs == ["73", "73"]


@pytest.mark.asyncio
async def test_fundamentals_omit_unsupported_share_and_debt_substitutes():
    called = []

    def respond(request):
        endpoint = request.url.path.rsplit("/", 1)[1]
        called.append(endpoint)
        if endpoint == "income-statement":
            return success(statement(income_statement=[
                {"category": "revenue", "history": history(("Mar 2023", 100), ("Mar 2026", 172.8))},
                {"category": "net_profit", "history": history(("Mar 2023", -10), ("Mar 2026", 5))},
            ]))
        if endpoint == "cash-flow":
            return success(statement(cash_flow=[{"category": "operating", "history": history(("Mar 2026", -1))}]))
        assert endpoint == "balance-sheet"
        assert request.url.params["fs"] == "true"
        return success(statement(history=[{"period": "Mar 2026", "total_asset": 2000, "total_liability": 1200}],
                                 full_statement=[{"particular": "Equity Capital", "history": history(("Mar 2026", 800))}]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await provider.fundamentals(client, Guard(), TOKEN, ISIN,
                                             {"sales_3y", "profit_3y", "operating_cash", "cap", "leverage"})
    assert result == {"sales_3y": pytest.approx(20), "operating_cash": -1}
    assert called == ["income-statement", "cash-flow", "balance-sheet"]


@pytest.mark.parametrize("action,mapped", [(None, True), ("Dividend", True), ("Split", False), ("Unknown", False)])
@pytest.mark.asyncio
async def test_explicit_shares_require_current_corporate_action_evidence(action, mapped):
    def respond(request):
        if request.url.path.endswith("/corporate-actions"):
            return success([{"name": action, "expiry_date": "05 Aug 2026"}] if action else [])
        return success(statement(history=[{"period": "Mar 2026", "total_asset": 2000, "total_liability": 1200}],
                                 full_statement=[
                                     {"particular": "Total Borrowings", "history": history(("Mar 2026", 400))},
                                     {"particular": "Equity Capital", "history": history(("Mar 2026", 800))},
                                     {"particular": "Equity Shares Outstanding", "unit": "shares",
                                      "history": history(("Mar 2026", 10_000_000))},
                                 ]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        values = await provider.fundamentals(client, Guard(), TOKEN, ISIN, {"cap", "leverage"}, as_of=date(2026, 12, 3))
    expected = {"leverage": 0.5}
    if mapped:
        expected.update(shares=10_000_000, shares_period="2026-03-31", shares_as_of="2026-12-03")
    assert values == expected


def test_paid_up_capital_is_not_assumed_to_be_shareholders_equity():
    reported = statement(history=[{"period": "Mar 2026", "total_asset": 2000, "total_liability": 1200}],
                         full_statement=[{"particular": "Total Borrowings", "history": history(("Mar 2026", 400))},
                                         {"particular": "Equity Capital", "history": history(("Mar 2026", 80))}])
    assert provider._balance(reported) == {}
    reported["full_statement"].append({"particular": "Total Equity", "history": history(("Mar 2026", 800))})
    assert provider._balance(reported) == {"leverage": 0.5}


@pytest.mark.asyncio
async def test_qualified_history_retains_only_requested_completed_dates():
    def respond(request):
        assert request.url.path == f"/v3/historical-candle/{KEY}/days/1/2026-12-02/2025-11-27"
        return success({"candles": [["2026-12-03T00:00:00+05:30", 30, 31, 26, 28, 200],
                                     ["2026-12-02T00:00:00+05:30", 30, 31, 26, 29, 200]]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        values = await provider.history(client, Guard(), TOKEN, KEY, date(2026, 12, 2))
    assert values == {date(2026, 12, 2): 29}
