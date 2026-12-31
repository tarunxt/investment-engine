"""US OG directory contract: synthetic, free and independent of broker data."""
import asyncio
import json
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from time import monotonic
from unittest.mock import AsyncMock

import httpx
import pytest

from app.domains.scorecards import us_rule_directory as directory, us_rule_screeners as rules
from app.domains.scorecards import us_rule_recovery as recovery

NOW = datetime(2026, 12, 25, 7, tzinfo=timezone.utc)
LAST_CLOSE = date(2026, 12, 24)
VENUE_SYMBOLS = {"NASDAQ": ["ABC", "DEF"], "NYSE": ["XYZ", "UVW"], "NYSEAMERICAN": ["MNO", "PQR"]}
SEC_EXCHANGE = {"NASDAQ": "Nasdaq", "NYSE": "NYSE", "NYSEAMERICAN": "NYSE American"}


class Cache:
    def __init__(self):
        self.data = {}
        self.expires = {}
        self.mutex = asyncio.Lock()

    @asynccontextmanager
    async def lock(self, key, **kwargs):
        async with self.mutex:
            yield

    async def get(self, key):
        if key in self.expires and self.expires[key] <= monotonic():
            self.data.pop(key, None)
            self.expires.pop(key)
        return self.data.get(key)

    async def set(self, key, value, **kwargs):
        if kwargs.get("nx") and await self.get(key) is not None:
            return False
        self.data[key] = value
        if kwargs.get("px"):
            self.expires[key] = monotonic() + kwargs["px"] / 1000
        return True


@pytest.fixture(autouse=True)
def synthetic_coverage(monkeypatch):
    monkeypatch.setattr(directory, "MIN_ROWS", dict.fromkeys(VENUE_SYMBOLS, 2))
    monkeypatch.setattr(directory, "MIN_MATCHED", dict.fromkeys(VENUE_SYMBOLS, 1))
    monkeypatch.setattr(directory, "RETRY_DELAY", 0)


def response_data(symbols):
    return {"data": {"totalrecords": len(symbols),
                     "rows": [{"symbol": symbol, "marketCap": "1000000000", "name": f"{symbol} Common Stock"}
                              for symbol in symbols]}}


def sources(calls, failures=None):
    failures = failures or {}

    def mock(req):
        source = "SEC" if req.url.host == "www.sec.gov" else next(
            venue for venue, path in directory.VENUES.items() if req.url.params["exchange"] == path)
        calls.append(source)
        if source in failures:
            response = failures[source]
            if isinstance(response, list):
                response = response.pop(0)
            if isinstance(response, BaseException):
                raise response
            if response is not None:
                return httpx.Response(response)
        if source == "SEC":
            return httpx.Response(200, json={"fields": ["cik", "ticker", "exchange"],
                "data": [[i + 1, symbol, SEC_EXCHANGE[venue]]
                         for venue, symbols in VENUE_SYMBOLS.items() for i, symbol in enumerate(symbols)]})
        return httpx.Response(200, json=response_data(VENUE_SYMBOLS[source]))
    return httpx.MockTransport(mock)


async def acquire(cache, *, now=NOW, earliest=LAST_CLOSE, calls=None, failures=None, refresh=False, receipt=None, prefer_cached=False):
    async with httpx.AsyncClient(transport=sources(calls if calls is not None else [], failures)) as client:
        return await directory.acquire(client, cache, now, earliest, limit=6,
                                       receipt=receipt if receipt is not None else {}, refresh=refresh,
                                       observed_at=now, prefer_cached=prefer_cached)


@pytest.mark.asyncio
async def test_concurrent_acquisition_uses_one_complete_directory_and_persists_provenance():
    cache, calls, a, b = Cache(), [], {}, {}
    first, second = await asyncio.gather(acquire(cache, calls=calls, receipt=a),
                                         acquire(cache, calls=calls, receipt=b))
    assert first == second
    assert sorted(calls) == ["NASDAQ", "NYSE", "NYSEAMERICAN", "SEC"]
    assert {a["status"], b["status"]} == {"live", "cached-current"}
    assert a["sha256"] == b["sha256"]
    assert all(x["eligible_exact_matches"] == 2 for x in a["coverage"].values())
    assert first[0][0]["identity"]["instrument"].startswith("NASDAQ:")
    assert first[0][0]["identity"]["security_id"].startswith("SEC:")


@pytest.mark.asyncio
async def test_previous_verified_complete_snapshot_falls_back_without_relabeling():
    cache, calls, receipt = Cache(), [], {}
    old = NOW - timedelta(hours=12)
    roster, _ = await acquire(cache, now=old, earliest=old.date())
    recovered, _ = await acquire(cache, calls=calls, failures={"SEC": 403}, receipt=receipt)
    assert recovered == roster
    assert receipt["status"] == "last-known-good"
    assert receipt["observed_at"] == old.isoformat()
    assert receipt["sources"]["SEC"][-1]["status"] == "HTTP 403"
    assert calls.count("SEC") == 1
    assert all(row["as_of"] == old.date().isoformat() for row in recovered)


@pytest.mark.asyncio
async def test_bounded_retry_and_clear_terminal_failure_without_snapshot():
    cache, calls, receipt = Cache(), [], {}
    with pytest.raises(directory.DirectoryUnavailable, match="Nasdaq/NASDAQ: HTTP 503"):
        await acquire(cache, calls=calls, failures={"NASDAQ": [503, 503], "SEC": 429}, receipt=receipt)
    assert calls.count("NASDAQ") == 2
    assert calls.count("SEC") == 1
    assert receipt["status"] == "failed"
    assert directory.CACHE_KEY not in cache.data
    calls.clear()
    cache.data.pop("distribution:sec:cooldown")  # Simulate the cooldown TTL expiring.
    await acquire(cache, calls=calls, failures={"NASDAQ": [503, None]}, receipt=receipt)
    assert calls.count("NASDAQ") == 2
    assert receipt["status"] == "live"


@pytest.mark.asyncio
@pytest.mark.parametrize("corruption", ["stale", "checksum", "invalid_schema", "post_cutoff"])
async def test_no_stale_corrupt_or_future_fallback(corruption):
    cache, receipt = Cache(), {}
    old = NOW - timedelta(days=5 if corruption == "stale" else 1)
    await acquire(cache, now=old, earliest=old.date())
    envelope = json.loads(cache.data[directory.CACHE_KEY])
    if corruption == "checksum":
        envelope["payload"]["nasdaq"]["NASDAQ"][0]["cap"] = 1
    elif corruption == "invalid_schema":
        envelope["payload"]["nasdaq"]["NASDAQ"][0]["venue"] = "NYSE"
        envelope["sha256"] = directory.digest(envelope["payload"])
    elif corruption == "post_cutoff":
        envelope["payload"]["observed_at"] = (NOW + timedelta(hours=1)).isoformat()
        envelope["sha256"] = directory.digest(envelope["payload"])
    cache.data[directory.CACHE_KEY] = json.dumps(envelope)
    with pytest.raises(directory.DirectoryUnavailable):
        await acquire(cache, failures={"SEC": 403}, receipt=receipt)
    assert receipt["status"] == "failed"
    assert receipt["cache_error"]


@pytest.mark.asyncio
async def test_historical_cutoff_never_fetches_or_uses_later_directory():
    cache, calls, receipt = Cache(), [], {}
    await acquire(cache)
    async with httpx.AsyncClient(transport=sources(calls)) as client:
        with pytest.raises(directory.DirectoryUnavailable):
            await directory.acquire(client, cache, NOW - timedelta(days=1), LAST_CLOSE,
                                    limit=6, receipt=receipt, observed_at=NOW)
    assert calls == []
    assert receipt["live_skip"]


@pytest.mark.asyncio
async def test_frozen_same_day_replay_uses_first_verified_observation_without_network():
    cache, calls, receipt = Cache(), [], {}
    initial, _ = await acquire(cache, now=NOW - timedelta(hours=1))
    await acquire(cache, now=NOW + timedelta(hours=1), refresh=True)
    async with httpx.AsyncClient(transport=sources(calls)) as client:
        results = await directory.acquire(client, cache, NOW, LAST_CLOSE, limit=6,
                                           receipt=receipt, observed_at=NOW + timedelta(hours=2), retained_only=True)
    assert results == (initial, set())
    assert receipt["archived_session"] == LAST_CLOSE.isoformat()
    assert datetime.fromisoformat(receipt["available_at"]) <= NOW
    assert calls == []


@pytest.mark.asyncio
async def test_foreground_uses_complete_archive_if_live_cache_is_unusable():
    cache, calls, receipt = Cache(), [], {}
    initial, _ = await acquire(cache, now=NOW - timedelta(hours=1))
    cache.data[directory.CACHE_KEY] = "unreadable"
    recovered = await acquire(cache, calls=calls, receipt=receipt, prefer_cached=True)
    assert recovered == (initial, set())
    assert receipt["status"] == "last-known-good"
    assert receipt["archived_session"] == LAST_CLOSE.isoformat()
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("available", ["late", "missing"])
async def test_frozen_same_day_replay_rejects_late_or_unverifiable_publication(available):
    cache, calls, receipt = Cache(), [], {}
    await acquire(cache, now=NOW - timedelta(minutes=1))
    key = directory.session_archive_key(LAST_CLOSE)
    envelope = json.loads(cache.data[key])
    if available == "late":
        envelope["payload"]["available_at"] = (NOW + timedelta(seconds=1)).isoformat()
    else:
        envelope["payload"].pop("available_at")
    envelope["sha256"] = directory.digest(envelope["payload"])
    cache.data[key] = cache.data[directory.CACHE_KEY] = json.dumps(envelope)
    async with httpx.AsyncClient(transport=sources(calls)) as client:
        with pytest.raises(directory.DirectoryUnavailable, match="Fallback availability was unverified"):
            await directory.acquire(client, cache, NOW, LAST_CLOSE, limit=6,
                                    receipt=receipt, observed_at=NOW + timedelta(minutes=1), retained_only=True)
    assert receipt["status"] == "failed"
    assert calls == []


@pytest.mark.asyncio
async def test_post_close_refresh_replaces_pre_close_cache_and_preserves_first_complete_snapshot():
    cache, calls, receipt = Cache(), [], {}
    before_close = datetime(2026, 12, 24, 17, tzinfo=timezone.utc)
    after_close = before_close + timedelta(hours=2)
    await acquire(cache, now=before_close, earliest=date(2026, 12, 23))
    await acquire(cache, now=after_close, calls=calls, prefer_cached=True, receipt=receipt)
    assert sorted(calls) == ["NASDAQ", "NYSE", "NYSEAMERICAN", "SEC"]
    assert receipt["status"] == "live" and receipt["observed_at"] == after_close.isoformat()
    archived = cache.data[directory.session_archive_key(LAST_CLOSE)]

    later = after_close + timedelta(hours=2)
    await acquire(cache, now=later, refresh=True)
    assert cache.data[directory.CACHE_KEY] != archived
    assert cache.data[directory.session_archive_key(LAST_CLOSE)] == archived

    async with httpx.AsyncClient(transport=sources(calls := [])) as client:
        await directory.acquire(client, cache, after_close + timedelta(minutes=1), LAST_CLOSE, limit=6,
                                receipt=receipt, observed_at=NOW, prefer_cached=True)
        assert receipt["archived_session"] == LAST_CLOSE.isoformat() and receipt["observed_at"] == after_close.isoformat()
        with pytest.raises(directory.DirectoryUnavailable, match="historical decision"):
            await directory.acquire(client, cache, after_close - timedelta(minutes=1), LAST_CLOSE, limit=6,
                                    receipt=receipt, observed_at=NOW, prefer_cached=True)
    assert not calls


@pytest.mark.asyncio
async def test_wrong_exchange_ambiguity_or_truncated_roster_never_becomes_valid_zero():
    cache = Cache()
    await acquire(cache)
    payload = directory.snapshot_payload(cache.data[directory.CACHE_KEY])
    # Duplicate provider-normalized ticker, conflicting exchange, wrong SEC MIC.
    payload["nasdaq"]["NASDAQ"].append({**payload["nasdaq"]["NASDAQ"][0]})
    payload["sec"]["NYSE:DEF"] = payload["sec"].pop("NASDAQ:DEF")
    payload["sources"]["Nasdaq/NASDAQ"][-1]["rows"] += 1
    with pytest.raises(ValueError, match="cross-verified directory coverage"):
        directory.validated(payload, NOW.date(), LAST_CLOSE, limit=None)
    with pytest.raises(ValueError, match="Incomplete"):
        directory.parse_nasdaq({"data": {"rows": [], "totalrecords": 123}}, "NYSE", NOW.date())


def test_verified_zero_is_distinct_from_unavailable():
    rows = [{"venue": "NASDAQ", "symbol": "ABC", "name": "ABC", "identity": {"instrument": "NASDAQ:ABC"}}]
    result = rules.capture("Current price > 100", rows, {"NASDAQ:ABC": {"current price": 20}},
                           "2026-12-24T13:00:00-05:00", NOW, set())
    assert result["status"] == "completed" and result["total"] == 0 and result["error"] is None


def test_legacy_archive_cannot_be_relabelled_as_validated_roster():
    assert not recovery.usable_prepared_roster({"universe": [{}]}, NOW, "2026-12-24T13:00:00-05:00")


@pytest.mark.asyncio
async def test_timeout_is_bounded_and_retains_exact_source_attempts():
    cache, calls, receipt = Cache(), [], {}
    with pytest.raises(directory.DirectoryUnavailable, match="Nasdaq/NYSE: timeout"):
        await acquire(cache, calls=calls, receipt=receipt,
                      failures={"NYSE": [httpx.ReadTimeout("synthetic"), httpx.ReadTimeout("synthetic")]})
    attempts = receipt["sources"]["Nasdaq/NYSE"]
    assert [attempt["status"] for attempt in attempts] == ["timeout", "timeout"]
    assert calls.count("NYSE") == 2


@pytest.mark.asyncio
async def test_prepared_closing_roster_checks_hash_and_observed_cutoff():
    receipt = {}
    rows, _ = await acquire(Cache(), receipt=receipt)
    prepared = {"universe": rows, "directory_provenance": receipt}
    assert not recovery.usable_prepared_roster(prepared, NOW, "2026-12-24T13:00:00-05:00")
    verified_cutoff = NOW + timedelta(seconds=1)
    assert recovery.usable_prepared_roster(prepared, verified_cutoff, "2026-12-24T13:00:00-05:00")
    prepared["universe"][0]["identity"]["share_class"] = "WRONG"
    assert not recovery.usable_prepared_roster(prepared, verified_cutoff, "2026-12-24T13:00:00-05:00")


@pytest.mark.parametrize("alias", ["AMEX", "NYSEAMER", "NYSE American LLC", "NYSE MKT", "NYSE MKT LLC", "NYSE Amex"])
def test_sec_amex_alias_is_exact_and_preserves_thresholds(alias):
    rows = [[i + 1, symbol, alias if venue == "NYSEAMERICAN" else SEC_EXCHANGE[venue]]
            for venue, symbols in VENUE_SYMBOLS.items() for i, symbol in enumerate(symbols)]
    payload = {"fields": ["cik", "ticker", "exchange"], "data": rows}
    assert directory.parse_sec(payload)["NYSEAMERICAN:MNO"] == 1
    rows[-1][-1] = "NYSE Arca"
    with pytest.raises(directory.IncompleteSecDirectory) as exc:
        directory.parse_sec(payload)
    assert exc.value.coverage == {"NASDAQ": 2, "NYSE": 2, "NYSEAMERICAN": 1}
    assert exc.value.raw_labels["NYSE Arca"] == 1


@pytest.mark.asyncio
async def test_usable_fallback_avoids_live_provider_and_refresh_lock():
    cache, calls, receipt = Cache(), [], {}
    close_day_observation = NOW - timedelta(hours=12)
    saved, _ = await acquire(cache, now=close_day_observation, earliest=LAST_CLOSE)
    async with cache.mutex:
        recovered, _ = await asyncio.wait_for(
            acquire(cache, calls=calls, receipt=receipt, prefer_cached=True), timeout=1)
    assert recovered == saved and calls == []
    assert receipt["status"] == "last-known-good"
    assert receipt["observed_at"] == close_day_observation.isoformat()
    assert receipt["sources"] == {} and receipt["snapshot_sources"]["SEC"]


@pytest.mark.asyncio
async def test_prefetch_single_fleet_attempt_uses_verified_cache_and_never_overwrites_failure():
    cache, calls = Cache(), []
    async with httpx.AsyncClient(transport=sources(calls)) as client:
        before_close = datetime(2026, 12, 24, 17, tzinfo=timezone.utc)
        assert await directory.prefetch(client, cache, before_close, date(2026, 12, 23)) == "live"
        calls.clear()
        assert await directory.prefetch(client, cache, NOW, LAST_CLOSE) == "live"
        assert await directory.prefetch(client, cache, NOW, LAST_CLOSE) == "deferred"
    assert sorted(calls) == ["NASDAQ", "NYSE", "NYSEAMERICAN", "SEC"]
    original = cache.data[directory.CACHE_KEY]
    cache.data.pop(f"{directory.PREFETCH_KEY}:{LAST_CLOSE.isoformat()}")
    async with httpx.AsyncClient(transport=sources(calls, {"SEC": 403})) as client:
        assert await directory.prefetch(client, cache, NOW + timedelta(days=1), LAST_CLOSE) == "last-known-good"
    assert cache.data[directory.CACHE_KEY] == original


@pytest.mark.asyncio
async def test_incomplete_sec_diagnostic_is_retained_after_source_attempt():
    receipt = {}
    async def incomplete():
        return directory.parse_sec({"fields": ["cik", "ticker", "exchange"],
                                    "data": [[1, "ABC", "Nasdaq"]]})
    assert await directory.fetch_source("SEC", incomplete, receipt) is None
    attempt = receipt["SEC"][0]
    assert attempt["status"] == "Incomplete SEC listing directory"
    assert attempt["coverage"] == {"NASDAQ": 1, "NYSE": 0, "NYSEAMERICAN": 0}
    assert attempt["raw_exchange_labels"] == {"Nasdaq": 1}



def official_file(rows, stamp="1224202618:01"):
    lines = ["|".join(directory.OTHERLISTED_FIELDS)]
    for symbol, exchange, etf, test in rows:
        lines.append(f"{symbol}|{symbol} Common Stock|{exchange}|{symbol}|{etf}|100|{test}|{symbol}")
    return ("\n".join([*lines, f"File Creation Time: {stamp}||||||"])+"\n").encode()


def test_official_venue_reconciliation_uses_only_unambiguous_exact_american_issues():
    raw = official_file([("MNO", "A", "N", "N"), ("PQR", "A", "N", "N"),
                         ("ABC", "A", "Y", "N"), ("DEF", "A", "N", "Y"),
                         ("CLASH", "A", "N", "N"), ("CLASH", "N", "N", "N"),
                         ("XYZ", "N", "N", "N")])
    symbols, receipt = directory.parse_official_american(raw, NOW, LAST_CLOSE)
    assert symbols == {"MNO", "PQR"}
    assert receipt["american_non_test_non_etf_rows"] == 3
    payload = {"fields": ["cik", "ticker", "exchange"],
               "data": [[i+1, symbol, "Nasdaq" if venue=="NASDAQ" else "NYSE"]
                        for venue, names in VENUE_SYMBOLS.items() for i, symbol in enumerate(names)]}
    with pytest.raises(directory.IncompleteSecDirectory):
        directory.parse_sec(payload)
    mapped = set()
    result = directory.parse_sec(payload, official_american=symbols, reconciled=mapped)
    assert mapped == {"NYSEAMERICAN:MNO", "NYSEAMERICAN:PQR"}
    assert result["NYSE:XYZ"] == 1 and result["NYSEAMERICAN:MNO"] == 1
    assert "NYSE:MNO" not in result
    # A conflicting issuer identity must still be absent after reconciliation.
    payload["data"].append([999, "MNO", "NYSE"])
    mapped.clear()
    result = directory.parse_sec(payload, official_american=symbols, reconciled=mapped)
    assert "NYSEAMERICAN:MNO" not in result and "NYSEAMERICAN:MNO" not in mapped


@pytest.mark.parametrize("stamp", ["1223202618:01", "1226202618:01", "1225202623:55", "invalid"])
def test_official_venue_evidence_rejects_old_future_or_bad_file(stamp):
    raw = official_file([("MNO", "A", "N", "N"), ("PQR", "A", "N", "N")], stamp)
    with pytest.raises(ValueError):
        directory.parse_official_american(raw, NOW, LAST_CLOSE)
    with pytest.raises(ValueError, match="Missing Nasdaq Trader"):
        directory.parse_official_american(raw.split(b"File Creation Time:")[0]+b"broken", NOW, LAST_CLOSE)


@pytest.mark.asyncio
@pytest.mark.parametrize("nasdaq_available", [True, False])
async def test_live_sec_collapsed_exchange_reconciles_but_never_substitutes_missing_caps(nasdaq_available):
    cache, receipt, calls = Cache(), {}, []
    raw = official_file([("MNO", "A", "N", "N"), ("PQR", "A", "N", "N"),
                         ("XYZ", "N", "N", "N"), ("UVW", "N", "N", "N")])

    def mock(req):
        calls.append(req.url.host)
        if req.url.host == "www.sec.gov":
            return httpx.Response(200, json={"fields": ["cik", "ticker", "exchange"],
                "data": [[i+1, symbol, "Nasdaq" if venue=="NASDAQ" else "NYSE"]
                         for venue, names in VENUE_SYMBOLS.items() for i, symbol in enumerate(names)]})
        if req.url.host == "www.nasdaqtrader.com":
            # Real production client inherits application/json; the exchange
            # text endpoint rejects it. Reproduce content negotiation precisely.
            if req.headers.get("accept") != "text/plain, */*;q=0.1":
                return httpx.Response(406)
            return httpx.Response(200, content=raw, headers={"Content-Type": "text/plain"})
        assert req.headers.get("accept") == directory.NASDAQ_HEADERS["Accept"]
        if not nasdaq_available:
            raise httpx.ReadTimeout("provider missing")
        venue = next(v for v,p in directory.VENUES.items() if req.url.params["exchange"] == p)
        return httpx.Response(200, json=response_data(VENUE_SYMBOLS[venue]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock),
                                 headers={"Accept": "application/json"}) as client:
        if nasdaq_available:
            rows, _ = await directory.acquire(client, cache, NOW, LAST_CLOSE, limit=6, receipt=receipt, observed_at=NOW)
            assert len(rows) == 6
            assert receipt["sec_venue_reconciliation"]["file_date"] == LAST_CLOSE.isoformat()
            assert receipt["sec_venue_reconciliation"]["reconciled_symbols"] == ["NYSEAMERICAN:MNO", "NYSEAMERICAN:PQR"]
            saved = directory.snapshot_payload(cache.data[directory.CACHE_KEY])
            # A stale official venue file cannot be presented as a fresh complete roster.
            with pytest.raises(ValueError, match="stale SEC venue"):
                directory.validated(saved, NOW.date(), NOW.date(), limit=None)
            saved["sec_venue_reconciliation"]["reconciled_symbols"] = ["NYSE:XYZ"]
            with pytest.raises(ValueError, match="Invalid or stale"):
                directory.validated(saved, NOW.date(), LAST_CLOSE, limit=None)
        else:
            with pytest.raises(directory.DirectoryUnavailable, match="Nasdaq/NASDAQ: timeout"):
                await directory.acquire(client, cache, NOW, LAST_CLOSE, limit=6, receipt=receipt, observed_at=NOW)
            assert receipt["sources"]["SEC"][-1]["status"] == "ok"
            assert receipt["attempted_sec_venue_reconciliation"]["reconciled_symbols"] == ["NYSEAMERICAN:MNO", "NYSEAMERICAN:PQR"]
            assert directory.CACHE_KEY not in cache.data
    assert calls.count("www.nasdaqtrader.com") == 1
