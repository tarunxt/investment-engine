import hashlib
import json
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # Register the application ORM relationships as at startup.
from app.domains.dashboard import market_reviews as api
from app.domains.dashboard.market_review_schema import COLUMNS, DASHBOARD, INDICES, SECTORS, Edition
from app.infrastructure.database.outbox.models import OutboxMessage


def edition():
    keys = {"indices": sorted(INDICES), "levels": ["Nifty 50", "Bank Nifty"], "sectors": SECTORS,
            "risks": list("ABCDE"), "dashboard": sorted(DASHBOARD)}
    sections = {key: [{"cells": [item] + ["Neutral"] * (len(cols)-1), "sources": [1]}
                      for item in keys.get(key, [key])] for key, cols in COLUMNS.items()}
    return dict(version=1, date="2024-06-08", cutoff="2024-06-08T06:00:00+05:30", session="2024-06-07",
                bias="Neutral", character="Stock-specific", participation="Test scope", fact="Fact", expectation="Poll",
                inference="View", breadth=dict(scope="NSE", advances=10, declines=5, sources=[1]),
                sources=[dict(publisher="Exchange", title="Test", url="https://www.nseindia.com/", as_of="7 June")],
                sections=sections)


def test_contract_refuses_wrong_day_missing_sectors_and_unknown_sources():
    from pydantic import ValidationError
    for change in [lambda e: e.update(cutoff="2024-06-08T22:00:00Z"), lambda e: e["sections"]["sectors"].pop(),
                   lambda e: e["sections"]["macro"][0].update(sources=[2])]:
        payload = edition()
        change(payload)
        with pytest.raises(ValidationError):
            Edition.model_validate(payload)


def test_publish_retry_read_archive_and_conflict(tmp_path, monkeypatch):
    app = FastAPI()
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/reviews.db")
    sessions = async_sessionmaker(engine)
    async def db():
        async with sessions() as session:
            yield session
    def create_fixture(connection):
        from sqlalchemy import Column, Integer, JSON, MetaData, Table
        metadata = MetaData()
        Table("jobs", metadata, Column("id", Integer, primary_key=True))
        ledger = OutboxMessage.__table__.to_metadata(metadata)
        ledger.c.payload.type = JSON()
        metadata.create_all(connection)
    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(create_fixture)
    import asyncio
    asyncio.run(setup())
    app.include_router(api.router)
    app.dependency_overrides[api.get_async_db] = db
    raw = json.dumps(edition()).encode()
    expected = hashlib.sha256(raw).hexdigest()
    async def authorized(day):
        assert day in ("2024-06-08", "2024-06-08.early")
        return expected
    monkeypatch.setattr(api, "authorized_digest", authorized)
    with TestClient(app) as client:
        url = "/market-reviews"
        assert client.get(url).status_code == 401
        assert client.post(url+"/publish", content=raw+b" ").status_code == 403
        early = json.dumps({**edition(), "cutoff": "2024-06-08T02:00:00+05:30", "bias": "Cautious"}).encode()
        expected_daily = expected
        expected = hashlib.sha256(early).hexdigest()
        assert client.post(url+"/publish", content=early).status_code == 200
        assert client.get(url+"/receipts/2024-06-08").status_code == 404
        assert client.get(url+"/receipts/2024-06-08?slot=early").json()["sha256"] == expected
        expected = expected_daily
        posted = client.post(url+"/publish", content=raw)
        assert posted.status_code == 200, posted.text
        assert client.post(url+"/publish", content=raw).json() == posted.json()
        assert client.post(url+"/publish", content=raw+b" ").status_code == 409
        assert client.get(url+"/receipts/2024-06-08").json()["sha256"] == expected
        assert client.post(url+"/publish", content=b"x"*(api.MAX_BYTES+1)).status_code == 413
        app.dependency_overrides[api.get_current_user] = lambda: object()
        assert client.get(url+"/2024-06-08?slot=early").json()["edition"]["bias"] == "Cautious"
        assert client.get(url+"/2024-06-08").json()["edition"]["bias"] == "Neutral"
        assert len(client.get(url+"?q=nifty").json()) == 1
        assert client.get(url+"?q=namemissing").json() == []
        assert client.get(url+"/2024-06-08").json()["edition"]["sections"] == edition()["sections"]
        assert client.get(url+"/2024-06-09").status_code == 404
    asyncio.run(engine.dispose())
