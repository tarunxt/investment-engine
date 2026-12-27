"""Exercise both private editions, including archived input reads and immutable retries."""

import asyncio
from datetime import datetime, timezone
import hashlib
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Column, Integer, JSON, MetaData, Table
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
import pytest
from pydantic import ValidationError

from app.domains.auth.models import User
from app.domains.dashboard import market_reviews as api, market_review_access as access
from app.domains.dashboard.market_review_v2 import (
    CombinedEdition,
    US_GROUPS,
    grant_digest,
)
from app.domains.portfolio_events.native_threat_model import NativeThreatRequest
from app.domains.portfolio_events.protective_models import (
    ProtectiveEvent,
    ProtectivePosition,
)
from app.domains.portfolio_events.risk_models import PortfolioRiskSnapshot
from app.domains.portfolio_events.risk_service import CAPTURE_MODELS
from test_market_reviews import edition

DAY = "2024-06-08"


def test_combined_private_publication(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/both.db")
    sessions = async_sessionmaker(engine)

    def tables(conn):
        meta = MetaData()
        Table("jobs", meta, Column("id", Integer, primary_key=True))
        Table(
            "protective_level_revisions", meta, Column("id", String, primary_key=True)
        )
        for model in [
            User,
            *CAPTURE_MODELS.values(),
            NativeThreatRequest,
            PortfolioRiskSnapshot,
            ProtectivePosition,
            ProtectiveEvent,
            api.Publication,
        ]:
            table = model.__table__.to_metadata(meta)
            if model is api.Publication:
                table.c.payload.type = JSON()
        meta.create_all(conn)

    from sqlalchemy import String

    async def seed():
        async with engine.begin() as conn:
            await conn.run_sync(tables)
        async with sessions() as db:
            db.add(
                User(
                    id=9,
                    email=access.OWNER_EMAIL,
                    username="review-owner",
                    password_hash="fixture",
                    is_active=True,
                    is_verified=True,
                )
            )
            db.add(
                CAPTURE_MODELS["india"](
                    user_id=9,
                    snapshot_date=datetime(2024, 6, 1).date(),
                    captured_at=datetime(2024, 6, 1, tzinfo=timezone.utc),
                    holdings_count=1,
                    holdings=[
                        {
                            "exchange": "NSE",
                            "tradingsymbol": "FIXTURE",
                            "isin": "INE000A01012",
                            "quantity": 1,
                        }
                    ],
                )
            )
            await db.commit()

    asyncio.run(seed())

    async def db():
        async with sessions() as session:
            yield session

    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api.get_async_db] = db
    grants = {}
    worker = "a" * 64

    async def lookup(key):
        return grants.get(key)

    class Clock(datetime):
        @classmethod
        def now(cls, zone):
            return instant.astimezone(zone)

    async def owner_push(path, expected):
        return (
            grants[path.removeprefix("receipts/").removesuffix(".sha256")] == expected
        )

    monkeypatch.setattr(access, "datetime", Clock)
    monkeypatch.setattr(access, "owner_created_grant", owner_push)
    monkeypatch.setattr(api, "authorized_digest", lookup)
    base = "/market-reviews"
    with TestClient(app) as client:
        assert client.get(base + "/archive").status_code == 401
        for slot, hour in [("morning", 6), ("evening", 18)]:
            stamp = f"{DAY}T{hour:02d}:00:00+05:30"
            instant = datetime.fromisoformat(stamp)
            path = f"/{DAY}/{slot}"
            header = {"Authorization": f"Bearer {worker}"}
            assert client.get(base + "/context" + path).status_code == 401
            assert (
                client.get(base + "/context" + path, headers=header).status_code == 403
            )
            grants[f"{DAY}.{slot}.worker"] = grant_digest(DAY, slot, worker)
            response = client.get(base + "/context" + path, headers=header)
            assert response.status_code == 200, response.text
            portfolios = response.json()
            assert portfolios["india"]["listings"] == ["NSE:FIXTURE"]
            assert portfolios["india"]["freshness"] == "stale"
            assert portfolios["us"]["captured_at"] is None
            for p in portfolios.values():
                p.update(
                    coverage="unassessed",
                    coverage_note="Fixture coverage gap",
                    checked={},
                )
            data = {
                "version": 2,
                "date": DAY,
                "slot": slot,
                "cutoff": stamp,
                "portfolios": portfolios,
                "india": {**edition(), "cutoff": stamp},
                "us": {
                    "session": "2024-06-07",
                    "context": "Fixture",
                    "sections": {k: [] for k in US_GROUPS},
                    "gaps": {k: "Unavailable" for k in US_GROUPS},
                },
            }
            for market in ("india", "us"):
                portfolios[market]["coverage"] = "verified"
                with pytest.raises(ValidationError):
                    CombinedEdition.model_validate(data)
                portfolios[market]["coverage"] = "unassessed"
            raw = json.dumps(data).encode()
            sha = hashlib.sha256(raw).hexdigest()

            def post(action, body=raw):
                return client.post(
                    base + "/" + action + path, content=body, headers=header
                )

            preflight = post("preflight")
            assert preflight.status_code == 200, preflight.text
            assert preflight.json()["sha256"] == sha
            assert (
                post("preflight", raw.replace(b"NSE:FIXTURE", b"NSE:OTHER")).status_code
                == 409
            )
            receipt = base + f"/receipts/{DAY}?slot={slot}"
            assert client.get(receipt).status_code == 404
            assert post("publish").status_code == 403
            grants[f"{DAY}.{slot}"] = sha
            published = post("publish").json()
            assert client.get(receipt).json() == published == post("publish").json()
            assert (
                set(published) == {"sha256", "slot", "date", "published_at"}
                and published["sha256"] == sha
            )
            assert post("publish", raw + b" ").status_code == 409
            assert client.post(base + "/publish", content=raw).status_code == 422
        legacy = json.dumps(edition()).encode()
        grants[DAY] = hashlib.sha256(legacy).hexdigest()
        assert client.post(base + "/publish", content=legacy).status_code == 409
        assert client.get(base + f"/receipts/{DAY}?slot=daily").status_code == 404
        detail = base + f"/{DAY}?slot=evening"
        assert client.get(detail).status_code == 401
        user = SimpleNamespace(
            id=8, email="someone@example.test", is_active=True, is_verified=True
        )
        app.dependency_overrides[api.get_current_user] = lambda: user
        assert client.get(detail).status_code == 403
        assert client.get(base + "/archive?q=FIXTURE").json() == []
        user.email = access.OWNER_EMAIL
        assert client.get(detail).status_code == 404
        user.id = 9
        assert [r["slot"] for r in client.get(base + "/archive?q=FIXTURE").json()] == [
            "evening",
            "morning",
        ]
        assert CombinedEdition.model_validate(
            client.get(detail).json()["edition"]
        ) == CombinedEdition.model_validate(data)
        assert (
            client.get(base + f"/{DAY}?slot=morning").json()["edition"]["slot"]
            == "morning"
        )
    asyncio.run(engine.dispose())


def test_partial_check_and_direction_contract():
    from app.domains.dashboard.market_review_v2 import Portfolio, PortfolioItem
    from app.domains.dashboard.market_review_schema import Edition

    stamp = "2024-06-08T06:00:00+05:30"
    portfolio = dict(captured_at=stamp, freshness="current", holdings_count=2,
                     listings=["NSE:FIXTURE"], checked={},
                     partial_checks={"NSE:FIXTURE": {"sources": ["https://example.com/filing"], "gap": "Issuer IR unavailable"}},
                     coverage="partial", coverage_note="One unresolved identity",
                     notifications={"status": "checked", "as_of": stamp, "detail": "Ledger only"},
                     threats={"status": "partial", "as_of": stamp, "detail": "Incomplete"},
                     items=[dict(subject="NSE:FIXTURE", severity="Watch", fact="Filed record",
                                 interpretation="Possible effect", uncertainty="Unknown financial impact",
                                 as_of=stamp, sources=["https://example.com/filing"], impact="Mixed")])
    assert Portfolio.model_validate(portfolio).items[0].impact == "Mixed"
    for altered in [
        {**portfolio, "checked": {"NSE:FIXTURE": ["https://example.com/filing"]}},
        {**portfolio, "partial_checks": {"NSE:OTHER": portfolio["partial_checks"]["NSE:FIXTURE"]}},
        {**portfolio, "coverage": "verified"},
        {**portfolio, "partial_checks": {"NSE:FIXTURE": {"sources": [], "gap": "Unavailable"}}},
    ]:
        with pytest.raises(ValidationError):
            Portfolio.model_validate(altered)
    with pytest.raises(ValidationError):
        PortfolioItem.model_validate({**portfolio["items"][0], "impact": "Buy"})
    legacy = edition()
    assert Edition.model_validate(legacy).sections["macro"][0].impact is None
    legacy["sections"]["macro"][0]["impact"] = "Bearish"
    legacy["headline_impacts"] = {"fact": "Mixed"}
    legacy["section_impacts"] = {"macro": "Neutral"}
    assert Edition.model_validate(legacy).sections["macro"][0].impact == "Bearish"
    legacy["section_impacts"]["missing"] = "Bullish"
    with pytest.raises(ValidationError):
        Edition.model_validate(legacy)


def test_periodic_roster_reuse_is_exact_and_cutoff_bounded():
    from datetime import timedelta
    from app.domains.dashboard.market_review_context import periodic_registry_entries
    from app.domains.scorecards.universe import digest

    cutoff = datetime(2024, 6, 8, 6, tzinfo=timezone.utc)
    roster = [{"listing": "NASDAQ:FIXTURE", "identity": 'us:["1234","XNAS","common"]',
               "held": True}, {"listing": "NASDAQ:OTHER", "identity": 'us:["5678","XNAS","common"]',
                               "held": False}]
    original = dict(trigger="periodic", capture_id=3, capture_digest="exact",
                    requested_at=cutoff - timedelta(hours=1),
                    published_at=cutoff, roster=roster, roster_digest=digest(roster))
    entries = periodic_registry_entries([SimpleNamespace(**original)], "exact", 3, cutoff)
    assert [entry["instrument"] for entry in entries] == ["NASDAQ:FIXTURE"]
    for override in [{"trigger": "stage2"}, {"capture_id": 4}, {"capture_digest": "old"},
                     {"published_at": cutoff + timedelta(seconds=1)}, {"published_at": None},
                     {"requested_at": cutoff + timedelta(seconds=1)}, {"roster_digest": "altered"}]:
        assert not periodic_registry_entries([SimpleNamespace(**{**original, **override})], "exact", 3, cutoff)



def test_portfolio_materiality_retains_context_and_fails_closed(monkeypatch):
    from fastapi import HTTPException
    from app.domains.dashboard import market_review_context
    from app.domains.dashboard.market_review_v2 import PortfolioItem, Portfolio

    stamp = "2024-06-08T06:00:00+05:30"
    original = dict(subject="NSE:FIXTURE", severity="Information", fact="Routine filing",
                    interpretation="Administrative notice", uncertainty="None identified",
                    as_of=stamp, sources=["https://example.com/filing"])
    legacy = PortfolioItem.model_validate(original)
    assert legacy.materiality is None
    routine = {**original, "impact": "Neutral", "materiality": "immaterial",
               "materiality_reason": "Routine administrative change, no significant implication"}
    assert PortfolioItem.model_validate(routine).materiality == "immaterial"
    for bad in [
        {**routine, "materiality_reason": None},
        {**routine, "materiality": None},
        {**routine, "materiality_reason": " "},
        {**routine, "materiality": "unknown"},
        {**routine, "severity": "Urgent"},
        {**routine, "severity": "High"},
    ]:
        with pytest.raises(ValidationError):
            PortfolioItem.model_validate(bad)
    assert PortfolioItem.model_validate({**routine, "severity": "High", "materiality": "unresolved"}).materiality == "unresolved"

    base = dict(captured_at=stamp, freshness="current", holdings_count=1,
                listings=["NSE:FIXTURE"], checked={}, coverage="partial",
                coverage_note="Fixture", notifications={"status": "checked", "as_of": stamp, "detail": "Ledger only"},
                threats={"status": "partial", "as_of": stamp, "detail": "Incomplete"}, items=[original])
    actual = Portfolio.model_validate(base).model_dump()
    async def context(*args):
        return actual
    monkeypatch.setattr(market_review_context, "market_context", context)

    def submitted(items):
        p = Portfolio.model_validate({**base, "items": items})
        return SimpleNamespace(portfolios=SimpleNamespace(india=p, us=p), cutoff=datetime.fromisoformat(stamp))

    asyncio.run(api.verify_archived_inputs(None, 1, submitted([routine])))
    for items in [[], [{**routine, "fact": "Changed original fact"}]]:
        with pytest.raises(HTTPException) as error:
            asyncio.run(api.verify_archived_inputs(None, 1, submitted(items)))
        assert error.value.status_code == 409
