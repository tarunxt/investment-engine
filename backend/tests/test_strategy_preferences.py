import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.recovery import RecoveryMiddleware
from app.core.security import PasswordUtils
from app.domains.auth.models import ActivityLog, AuthSessionFamily, User, UserProfile
from app.domains.auth.router import router
from app.infrastructure.database.session import get_async_db


@pytest.mark.asyncio
async def test_strategy_preferences_are_private_market_scoped_and_revisioned(tmp_path, monkeypatch):
    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/strategies.db")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        for model in (User, UserProfile, ActivityLog, AuthSessionFamily):
            await conn.run_sync(model.__table__.create)
    password = "StrategyFixture2026"
    async with sessions.begin() as db:
        for name in ("investor", "other"):
            db.add(User(email=f"{name}@example.com", username=name,
                        password_hash=PasswordUtils.hash_password(password), profile=UserProfile()))

    async def database():
        async with sessions() as db:
            yield db

    app = FastAPI()
    app.include_router(router)
    app.add_middleware(RecoveryMiddleware)
    app.dependency_overrides[get_async_db] = database
    transport = httpx.ASGITransport(app=app)
    path = "/auth/profile/strategy-preferences"
    india, us = f"{path}?market=india", f"{path}?market=us"
    default = {"revision": 0, "hidden": [], "templates": []}
    template_id = "strategy-template-d4c7454f-1f75-44ae-a37f-06cb97e7f9e9"
    template = {"id": template_id, "screeners": [{"id": "trend", "name": "Trend & Pullback"}], "scorecards": []}

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        async def login(username):
            response = await client.post("/auth/login", json={"username": username, "password": password})
            assert response.status_code == 200, response.text
            return {"Authorization": f"Bearer {response.json()['access_token']}"}

        assert (await client.get(india)).status_code == 401
        assert (await client.put(india, json=default)).status_code == 401
        first = await login("investor")
        second = await login("investor")
        other = await login("other")
        assert (await client.get(india, headers=first)).json() == default
        assert (await client.get(path + "?market=invalid", headers=first)).status_code == 422
        assert (await client.put(india, headers=first, json={**default, "hidden": ["typo"]})).status_code == 422

        initial = {"revision": 0, "hidden": ["bfs", "swing", template_id], "templates": [template]}
        response = await client.put(india, headers=first, json=initial)
        saved = {**initial, "revision": 1, "hidden": sorted(initial["hidden"])}
        assert response.status_code == 200, response.text
        assert response.json() == saved
        response = await client.get(india, headers=second)
        assert response.json() == saved
        assert response.headers["cache-control"] == "private, no-store"
        assert (await client.get(india, headers=other)).json() == default
        assert (await client.get(us, headers=second)).json() == default

        # A second browser can't overwrite a saved market during its local import.
        assert (await client.put(india, headers=second, json=default)).status_code == 409
        assert (await client.put(india, headers=second, json=initial)).json() == saved
        us_selection = {**default, "hidden": ["ogs"]}
        assert (await client.put(us, headers=second, json=us_selection)).json() == {**us_selection, "revision": 1}

        # An explicit all-visible save has a revision and survives migration attempts.
        all_visible = {**saved, "hidden": []}
        assert (await client.put(india, headers=second, json=all_visible)).json() == {**all_visible, "revision": 2}
        assert (await client.put(india, headers=first, json=initial)).status_code == 409
        assert (await client.get(india, headers=first)).json() == {**all_visible, "revision": 2}
        assert (await client.get(us, headers=first)).json() == {**us_selection, "revision": 1}
    await engine.dispose()
