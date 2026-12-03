from datetime import date, datetime, timedelta

import httpx
import pytest

from app.domains.bottom_fishing import private_india as india


LISTING = "NSE:RELIANCE"
ISIN = "INE002A01018"
WINDOW = tuple((date(2026, 11, 1) + timedelta(days=i)).isoformat() for i in range(21))
PRICES = [120] + [90] * 13 + [85, 84, 83, 82, 80, 79, 83]


class BookedGuard:
    def __init__(self, admitted=True):
        self.admitted = admitted
        self.backoffs = []

    async def admit(self):
        return self.admitted

    async def backoff(self, retry):
        self.backoffs.append(retry)


def history(days=WINDOW):
    return {"status": "success", "data": {"candles": [
        [f"{day}T00:00:00+05:30", price, price + 1, price - 1, price, 5000]
        for day, price in zip(days, PRICES)
    ]}}


async def run_assessment(respond, guard=None):
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        return await india.assess(client, guard or BookedGuard(), {"Authorization": "Bearer test"},
                                  LISTING, {"isin": ISIN, "name": "Reliance"}, WINDOW)


@pytest.mark.asyncio
async def test_exact_candles_and_actions_produce_a_ready_reversal():
    received = []

    def respond(request):
        received.append(request)
        if request.url.path.endswith("/corporate-actions"):
            return httpx.Response(200, json={"status": "success", "data": []})
        return httpx.Response(200, json=history())

    result = await run_assessment(respond)
    assert [request.url.host for request in received] == ["api.upstox.com", "api.upstox.com"]
    assert all(request.method == "GET" for request in received)
    assert received[1].url.path == f"/v3/historical-candle/NSE_EQ|{ISIN}/days/1/{WINDOW[-1]}/{WINDOW[0]}"
    assert result["outcome"] == "matched"
    assert result["close"] == 83.0
    report = india.summary([result], [LISTING])
    assert report["complete"] and report["total"] == 1


@pytest.mark.asyncio
async def test_stale_close_and_quota_are_unassessed():
    def respond(request):
        if request.url.path.endswith("/corporate-actions"):
            return httpx.Response(200, json={"status": "success", "data": []})
        return httpx.Response(200, json=history(WINDOW[:-1]))

    result = await run_assessment(respond)
    assert result["reason"] == "daily_close_missing"
    report = india.summary([result], [LISTING])
    assert not report["complete"] and report["total"] is None and report["rows"] == []
    assert report["query_coverage"]["unresolved"] == 1

    guard = BookedGuard()
    limited = await run_assessment(lambda _: httpx.Response(429, headers={"Retry-After": "120"}), guard)
    assert limited["reason"] == "upstox_rate_limit"
    assert guard.backoffs == ["120"]


@pytest.mark.asyncio
async def test_corporate_action_exclusion_differs_from_missing_evidence():
    def respond(request):
        assert request.url.path.endswith("/corporate-actions")
        return httpx.Response(200, json={"status": "success", "data": [
            {"name": "Split", "expiry_date": "13 Nov 2026"},
        ]})

    exclusion = await run_assessment(respond)
    assert exclusion["reason"] == "corporate_action_in_window" and exclusion["outcome"] == "excluded"
    report = india.summary([exclusion], [LISTING])
    assert report["complete"] and report["total"] == 0

    malformed = await run_assessment(lambda _: httpx.Response(200, json={"status": "success", "data": [
        {"name": "Split", "expiry_date": None},
    ]}))
    assert malformed["reason"] == "corporate_actions_unverified" and malformed["outcome"] == "unassessed"


@pytest.mark.asyncio
async def test_shared_quote_allowlist_cannot_fetch_private_watchlist(monkeypatch):
    monkeypatch.setenv("UPSTOX_LTP_OWNER_USER_ID", "7")
    monkeypatch.setenv("UPSTOX_LTP_ALLOWED_USERNAMES", "shared-user")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "fake-test-only")
    assert india.configured_for(7)
    assert not india.configured_for(8)
    # The denied call exits without accessing the database, Redis or Upstox.
    limited = await india.evaluate(None, 8, datetime(2026, 11, 21, 15, 35), [LISTING])
    assert not limited["complete"] and limited["total"] is None


def test_dedicated_analytics_access_does_not_adopt_the_legacy_owner(monkeypatch):
    monkeypatch.setenv("UPSTOX_LTP_OWNER_USER_ID", "7")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "legacy-test-only")
    monkeypatch.setenv("BFS2_PRIVATE_UPSTOX_OWNER_USER_ID", "8")
    monkeypatch.delenv("BFS2_PRIVATE_UPSTOX_ANALYTICS_TOKEN", raising=False)
    assert not india.configured_for(8)
    monkeypatch.setenv("BFS2_PRIVATE_UPSTOX_ANALYTICS_TOKEN", "private-test-only")
    assert india._owner_token(8) == "private-test-only"
    assert india._owner_token(7) == "legacy-test-only"
    assert not india.configured_for(9)
