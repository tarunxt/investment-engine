import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from app.domains.zerodha.display_quotes import read_display_quotes, validate_instruments
from app.domains.zerodha import router


def test_exact_quote_batch_has_no_close_average_or_cross_venue_fallback():
    class Service:
        calls = []
        async def get_quotes(self, token, instruments):
            self.calls.append((token, instruments))
            return {'NSE:CDSL': {'last_price': 1234.5}, 'BSE:CDSL': {'last_price': 999}, 'NSE:ZERO': {'last_price': 0, 'close': 50}, 'NSE:AVG': {'average_price': 100}, 'NSE:NAN': {'last_price': float('nan')}, 'NSE:BOOL': {'last_price': True}}
    service = Service()
    keys = validate_instruments(['NSE:CDSL','NSE:CDSL','NSE:ZERO','NSE:AVG','NSE:NAN','NSE:BOOL'])
    result = asyncio.run(read_display_quotes(service, 'synthetic-token', keys))
    assert len(service.calls) == 1
    assert len(result['quotes']) == 1
    assert result['quotes'][0]['instrument'] == 'NSE:CDSL'
    assert result['quotes'][0]['price'] == 1234.5
    assert '+00:00' in result['quotes'][0]['as_of']
    assert 'server receipt' in result['quotes'][0]['source']
    assert set(result['missing']) == set(keys) - {'NSE:CDSL'}
    for invalid in [[], ['NSE:ABC']*501, ['NASDAQ:ABC'], ['NSE:ABC&BSE:OTHER'], ['NSE:'], ['NSE:ABC/DEF']]:
        with pytest.raises(ValueError): validate_instruments(invalid)


def test_basket_reference_uses_last_published_same_venue_close(monkeypatch):
    from app.domains.scorecards.market_archive import india_bar_url
    from app.domains.zerodha import basket_reference_prices as reference

    now = datetime(2026, 12, 14, 10, 12, tzinfo=timezone.utc)
    isin, missing_isin = "INE066F01020", "INE070A01015"
    calls = []

    async def directory(client):
        return {"NSE:HAL": {"isin": isin}, "BSE:HAL": {"isin": isin}, "NSE:OTHER": {"isin": missing_isin}}

    async def retained(db, day, kind):
        calls.append((day.isoformat(), kind))
        venue = kind.split(":")[1]
        return SimpleNamespace(observed_at=datetime(2026, 12, 11, 12, tzinfo=timezone.utc), payload={
            "source": india_bar_url(venue, day.isoformat()),
            "quotes": {f"{venue}_EQ|{isin}": {"price": 111 if venue == "BSE" else 112}},
        })

    monkeypatch.setattr(reference, "technical_instruments", directory)
    monkeypatch.setattr(reference, "get_session", retained)
    monkeypatch.setattr(reference, "redis_client", lambda: None)
    rows = {row["instrument"]: row for row in asyncio.run(reference.reference_prices(
        object(), ["BSE:HAL", "NSE:HAL", "NSE:OTHER", "NSE:RETIRED"], now,
    ))}
    # Monday's closing auction was still running. Use Friday's finished session.
    assert calls == [("2026-12-11", "close:BSE"), ("2026-12-11", "close:NSE")]
    assert rows["NSE:HAL"] == {"instrument": "NSE:HAL", "isin": isin, "price": 112,
                              "source": "NSE official closing price", "as_of": "2026-12-11T15:45:00+05:30"}
    assert rows["BSE:HAL"]["price"] == 111
    assert rows["NSE:OTHER"] == {"instrument": "NSE:OTHER", "isin": missing_isin}
    assert "NSE:RETIRED" not in rows


def test_saved_workflow_prices_are_recent_and_match_the_listing_and_currency():
    from app.domains.scorecards.basket_screeners import basket_price_references
    from app.domains.scorecards.screener_parameters import measures, receipt

    now = datetime(2026, 12, 14, 10, 45, tzinfo=timezone.utc)
    latest = "2026-12-14T09:21:00+00:00"
    inputs = [(112, "INR") if key == "current price" else (None, None) for key, _, _ in measures("india")]
    rows = [{"listing": f"NSE:{symbol}", "isin": "INE066F01020"}
            for symbol in ("ELIGIBLE", "WRONGVENUE", "STALE", "FUTURE", "WRONGCURRENCY")]
    prices = {
        "NSE:ELIGIBLE": receipt(1, latest, "NSE:ELIGIBLE", inputs),
        "NSE:WRONGVENUE": receipt(2, latest, "BSE:WRONGVENUE", inputs),
        "NSE:STALE": receipt(3, "2026-12-04T09:21:00+00:00", "NSE:STALE", inputs),
        "NSE:FUTURE": receipt(4, "2026-12-14T11:21:00+00:00", "NSE:FUTURE", inputs),
        "NSE:WRONGCURRENCY": receipt(5, latest, "NSE:WRONGCURRENCY",
                                      [(value, "USD") if value is not None else (None, None) for value, _ in inputs]),
    }
    basket_price_references(rows, prices, now)
    assert rows[0]["basket_reference"] == {"listing": "NSE:ELIGIBLE", "isin": "INE066F01020", "price": 112,
                                            "as_of": latest, "source": "Saved workflow price"}
    assert not any("basket_reference" in row for row in rows[1:])


def test_quote_route_uses_authenticated_owner_and_never_prepares_or_submits_orders(monkeypatch):
    owners = []
    class Repo:
        def __init__(self, db): pass
        async def get_plaintext_token(self, user_id): owners.append(user_id); return 'synthetic-token'
    class Service:
        async def get_quotes(self, token, instruments): return {'NSE:CDSL': {'last_price': 100}}
    monkeypatch.setattr(router, 'ZerodhaCredentialRepository', Repo)
    monkeypatch.setattr(router, '_svc', Service())
    result = asyncio.run(router.portfolio_display_quotes(['NSE:CDSL'], object(), SimpleNamespace(id=73)))
    assert owners == [73]
    assert result['quotes'][0]['price'] == 100
    class Disconnected(Repo):
        async def get_plaintext_token(self, user_id): return None
    monkeypatch.setattr(router, 'ZerodhaCredentialRepository', Disconnected)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(router.portfolio_display_quotes(['NSE:CDSL'], object(), SimpleNamespace(id=74)))
    assert exc.value.status_code == 401


def test_existing_recovery_read_boundary_remains_intact(monkeypatch):
    from app.core.recovery import recovery_http_allowed
    monkeypatch.setenv('CREDX_RECOVERY_MODE', '1')
    assert recovery_http_allowed('GET', '/zerodha/portfolio/quotes')
    assert not recovery_http_allowed('POST', '/zerodha/orders/prepare-basket')
    assert not recovery_http_allowed('POST', '/zerodha/portfolio/quotes')


def test_upstox_only_preview_uses_guarded_quotes_without_a_kite_session(monkeypatch):
    from app.domains.zerodha import upstox_quote_guard

    def unexpected_kite_access(*args):
        pytest.fail("An Upstox-only refresh accessed Kite")

    calls = []
    quote = {"instrument": "NSE:CDSL", "price": 100, "source": "Upstox fixture"}

    async def guarded(owner, instruments, fetch):
        calls.append((owner, instruments))
        return [quote]

    monkeypatch.setenv("UPSTOX_LTP_OWNER_USER_ID", "73")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "fixture")
    monkeypatch.delenv("UPSTOX_LTP_ALLOWED_USERNAMES", raising=False)
    monkeypatch.setattr(upstox_quote_guard, "guarded_quotes", guarded)
    monkeypatch.setattr(router, "ZerodhaCredentialRepository", unexpected_kite_access)
    monkeypatch.setattr(router, "service_for_user", unexpected_kite_access)

    keys = ["NSE:CDSL", "BSE:CDSL", "NSE:CDSL"]
    allowed = asyncio.run(router.portfolio_display_quotes(keys, object(), SimpleNamespace(id=73), upstox_only=True))
    assert allowed == {"quotes": [], "missing": ["BSE:CDSL"], "upstox_quotes": [quote]}
    denied = asyncio.run(router.portfolio_display_quotes(keys, object(), SimpleNamespace(id=74), upstox_only=True))
    assert denied == {"quotes": [], "missing": ["BSE:CDSL", "NSE:CDSL"], "upstox_quotes": []}
    assert calls == [("73", ["BSE:CDSL", "NSE:CDSL"])]


def test_quote_permission_failure_never_becomes_requested_limit_price(monkeypatch):
    class Repo:
        def __init__(self, db): pass
        async def get_plaintext_token(self, user_id): return 'synthetic-token'
    class Service:
        async def get_quotes(self, token, instruments): raise router.KiteError('Insufficient permission for that call.', 'PermissionException')
    monkeypatch.setattr(router, 'ZerodhaCredentialRepository', Repo)
    monkeypatch.setattr(router, '_svc', Service())
    with pytest.raises(HTTPException) as exc:
        asyncio.run(router.portfolio_display_quotes(['NSE:CDSL'], object(), SimpleNamespace(id=73)))
    assert exc.value.status_code == 403
    assert 'PermissionException' in exc.value.detail


@pytest.mark.parametrize('kind,status', [('PermissionException',403), ('TokenException',409), ('InputException',422), ('RateLimitException',429), ('NetworkException',502), ('DataException',502), ('GeneralException',502), ('unexpected-sensitive-type',502)])
def test_quote_failure_category_preserves_cause_without_raw_sensitive_message(kind, status):
    from app.domains.zerodha.display_quotes import quote_failure_detail
    error = router.KiteError('synthetic-secret-body-value', kind)
    code, detail = quote_failure_detail(error)
    assert code == status
    assert 'synthetic-secret-body-value' not in detail
    assert 'unexpected-sensitive-type' not in detail
    if kind != 'TokenException': assert 'reconnection' not in detail


def test_permission_error_without_explicit_type_is_still_not_an_expired_login():
    from app.domains.zerodha.display_quotes import quote_failure_detail
    code, detail = quote_failure_detail(router.KiteError('Insufficient permission for that call.'))
    assert code == 403
    assert 'PermissionException' in detail
    assert 'reconnection' not in detail


def test_slow_kite_does_not_hide_available_upstox_prices(monkeypatch):
    from app.domains.zerodha import display_quotes, upstox_quotes

    async def read():
        kite_started, fallback_called = asyncio.Event(), asyncio.Event()

        class Service:
            async def get_quotes(self, token, instruments):
                kite_started.set()
                await asyncio.Event().wait()

        async def upstox(owner, instruments):
            await kite_started.wait()
            fallback_called.set()
            return [{"instrument": instruments[0], "price": 123.45}]

        monkeypatch.setattr(display_quotes, "KITE_QUOTE_TIMEOUT_SECONDS", .05)
        monkeypatch.setattr(upstox_quotes, "read_upstox_quotes", upstox)
        async with asyncio.timeout(1):
            result = await read_display_quotes(Service(), "fixture", ["NSE:ABC"], user_id=73)
        assert fallback_called.is_set()
        assert result["quotes"] == result["upstox_quotes"] == [{"instrument": "NSE:ABC", "price": 123.45}]
        assert result["missing"] == []

    asyncio.run(read())
