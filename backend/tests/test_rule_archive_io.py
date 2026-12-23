from unittest.mock import AsyncMock

import pytest

from app.domains.scorecards import market_archive, rule_archive_io, us_rule_recovery


@pytest.mark.anyio
async def test_partitioned_archive_read_retains_completed_groups(monkeypatch):
    monkeypatch.setattr(rule_archive_io, "READ_LISTINGS", 2)
    monkeypatch.setattr(rule_archive_io, "monotonic", lambda: 0)
    identities = {key: key for key in "ABCDE"}
    reader = AsyncMock(side_effect=[{"A": {"day": 1}, "B": {"day": 2}}, {}, {"E": {"day": 3}}])
    monkeypatch.setattr(market_archive, "read_cached", reader)
    stats = {}
    observed = await rule_archive_io.read(identities, {}, "cutoff", stats)
    assert set(observed) == {"A", "B", "E"}
    assert stats["archive_read_listings_attempted"] == 5
    assert all(call.kwargs["timeout"] <= 4 for call in reader.await_args_list)
    assert [list(call.args[2]) for call in reader.await_args_list] == [["A", "B"], ["C", "D"], ["E"]]


@pytest.mark.anyio
async def test_partitioned_archive_write_preserves_committed_chunks_and_reports_uncertainty(monkeypatch):
    monkeypatch.setattr(rule_archive_io, "WRITE_LISTINGS", 2)
    monkeypatch.setattr(rule_archive_io, "monotonic", lambda: 0)
    histories = {key: {"day": {}} for key in "ABCDE"}
    writer = AsyncMock(side_effect=[2, 0, 1])
    monkeypatch.setattr(market_archive, "write_cached", writer)
    stats = {}
    written = await rule_archive_io.write(dict.fromkeys(histories, "identity"), histories, stats)
    assert written == 3
    assert stats["archive_unconfirmed_listings"] == ["C", "D"]
    assert all(call.kwargs["timeout"] <= 6 for call in writer.await_args_list)


@pytest.mark.anyio
async def test_partition_deadline_stops_new_work_and_marks_unattempted_writes(monkeypatch):
    clock = iter([0, 0, 26, 26])
    monkeypatch.setattr(rule_archive_io, "monotonic", lambda: next(clock))
    monkeypatch.setattr(rule_archive_io, "WRITE_LISTINGS", 1)
    writer = AsyncMock(return_value=1)
    monkeypatch.setattr(market_archive, "write_cached", writer)
    stats = {}
    assert await rule_archive_io.write({"A": "a", "B": "b"}, {"A": {"day": {}}, "B": {"day": {}}}, stats) == 1
    writer.assert_awaited_once()
    assert stats["archive_unconfirmed_listings"] == ["B"]


@pytest.mark.anyio
async def test_warmup_does_not_mark_unconfirmed_database_writes_ready(monkeypatch):
    async def history(owner, candidates, cutoff, *, observed_at, evidence):
        assert owner is None  # Do not send private broker data into the public archive.
        evidence.update(first_trades={}, window_quality={"NASDAQ:A": (1, 1), "NASDAQ:B": (1, 1)},
                        provider_stats={"archive_unconfirmed_listings": ["NASDAQ:B"]})
        return {"day": "close"}, {}

    monkeypatch.setattr(us_rule_recovery.rules, "daily_history", history)
    data = {"universe": [{"identity": {"instrument": f"NASDAQ:{symbol}"}} for symbol in "AB"]}
    _, missing, _ = await us_rule_recovery.warm(7, data, None, None)
    assert missing == ["NASDAQ:B"]


def test_progress_retry_retains_backoff_for_provider_errors_and_no_progress():
    delay = us_rule_recovery.retry_delay
    assert delay(2, 8, ["A", "B"], {}, None) == 30
    assert delay(2, None, ["A", "B"], {}, None) == 120
    assert delay(2, 3, ["A", "B"], {}, None) == 120
    assert delay(2, 8, ["A", "B"], {"provider_outcomes": {"sip": {"http_429": 1}}}, None) == 120
    assert delay(2, 8, ["A", "B"], {"history_deadline_exceeded": 2}, None) == 120
    assert delay(2, 8, ["A", "B"], {}, "timeout") == 120


@pytest.mark.anyio
async def test_rule_batch_uses_the_frozen_exact_directory_without_retrying_it(monkeypatch):
    from datetime import datetime, timedelta
    import httpx
    from app.domains.indmoney_us import alpaca_quotes
    from app.domains.scorecards import us_technical
    monkeypatch.setenv("ALPACA_LTP_OWNER_USER_ID", "7")
    monkeypatch.setenv("ALPACA_LTP_ENABLED", "true")
    monkeypatch.setenv("ALPACA_DATA_KEY_ID", "fixture")
    monkeypatch.setenv("ALPACA_DATA_SECRET_KEY", "fixture")
    monkeypatch.setenv("ALPACA_LTP_LISTINGS_JSON", "[]")
    directory = AsyncMock(side_effect=TimeoutError)
    monkeypatch.setattr(alpaca_quotes, "resolve_display_listings", directory)
    key = "NASDAQ:ABC"
    row = dict(instrument=key, symbol="ABC", listing_mic="XNAS", share_class="ABC", security_id="SEC:1:ABC")
    close = datetime.fromisoformat("2026-12-22T16:00:00-05:00")
    now = close + timedelta(minutes=20)
    calls = []
    def request(req):
        calls.append(req.url.params["symbols"])
        return httpx.Response(200, json={"bars": {"ABC": [{"t": "2026-12-22T05:00:00Z", "o": 1, "h": 2, "l": 1, "c": 2, "v": 100}]}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
        result = await us_technical.alpaca_history(client, 7, {key}, now, {close.date(): close}, feed="sip",
            identities={key: 'us:["SEC:1:ABC","XNAS","ABC"]'}, discover_verified=True, verified_roster={key: row})
        assert result[key][close.date()]["close"] == 2
        assert not await us_technical.alpaca_history(client, 7, {key}, now, {close.date(): close}, feed="sip",
            identities={key: 'us:["SEC:2:ABC","XNAS","ABC"]'}, discover_verified=True, verified_roster={key: row})
        assert not await us_technical.alpaca_history(client, 8, {key}, now, {close.date(): close}, feed="sip",
            identities={key: 'us:["SEC:1:ABC","XNAS","ABC"]'}, discover_verified=True, verified_roster={key: row})
    directory.assert_not_awaited()
    assert calls == ["ABC"]
    assert not alpaca_quotes.frozen_rule_listings(7, [key], {key: row, "NYSE:ABC": {**row, "instrument": "NYSE:ABC"}})
