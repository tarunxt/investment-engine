"""Actual authenticated endpoint, separate sessions, and exact containment scope."""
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
@pytest.mark.parametrize("recovery", ["0", "1"])
async def test_theme_is_account_owned_and_does_not_unlock_general_profile(tmp_path, monkeypatch, recovery):
    monkeypatch.setenv("CREDX_RECOVERY_MODE", recovery)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/theme.db")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        for model in (User, UserProfile, ActivityLog, AuthSessionFamily):
            await conn.run_sync(model.__table__.create)
    password = "ThemeFixture2026"
    async with sessions.begin() as db:
        for name in ("investor", "other", "missing"):
            profile = None if name == "missing" else UserProfile(
                theme_preference="light", timezone="Asia/Calcutta",
                notification_preferences="important", zerodha_buy_threshold=2.25,
                indmoney_buy_threshold=1.75, bio="Fixture untouched",
            )
            db.add(User(email=f"{name}@example.com", username=name,
                        full_name=f"Fixture {name}",
                        password_hash=PasswordUtils.hash_password(password), profile=profile))

    async def database():
        async with sessions() as db:
            yield db

    app = FastAPI()
    app.include_router(router)
    app.add_middleware(RecoveryMiddleware)
    app.dependency_overrides[get_async_db] = database
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            async def login(username):
                response = await client.post("/auth/login", json={"username": username, "password": password})
                assert response.status_code == 200, response.text
                return {"Authorization": f"Bearer {response.json()['access_token']}"}

            profile_path, theme_path = "/auth/profile", "/auth/profile/theme"
            assert (await client.put(theme_path, json={"theme_preference": "dark"})).status_code == 401
            first = await login("investor")
            second = await login("investor")
            other = await login("other")
            missing = await login("missing")
            assert (await client.put(theme_path, headers=missing, json={"theme_preference": "dark"})).status_code == 404
            old = (await client.get(profile_path, headers=first)).json()
            assert old["theme_writable"] is True
            assert old["preferences_writable"] is (recovery == "0")
            for bad in ({}, {"theme_preference": "DARK"}, {"theme_preference": None},
                        {"theme_preference": ["dark"]}, {"theme_preference": "dark", "timezone": "UTC"},
                        {"theme_preference": "dark", "user_id": 2},
                        {"theme_preference": "dark", "notification_preferences": "none"}):
                assert (await client.put(theme_path, headers=first, json=bad)).status_code == 422
            assert (await client.get(profile_path, headers=second)).json() == old
            for theme in ("dark", "system", "light", "dark"):
                response = await client.put(theme_path, headers=first, json={"theme_preference": theme})
                assert response.status_code == 200, response.text
                assert response.json() == {"theme_preference": theme}
                assert response.headers["cache-control"] == "private, no-store"
                assert (await client.get(profile_path, headers=second)).json() == {**old, "theme_preference": theme}
                assert (await client.get(profile_path, headers=other)).json()["theme_preference"] == "light"
            # Idempotent same-value retry, without modification of any other profile field.
            assert (await client.put(theme_path, headers=second, json={"theme_preference": "dark"})).status_code == 200
            if recovery == "1":
                for method, path in (
                    ("PUT", profile_path), ("PATCH", profile_path), ("POST", theme_path),
                    ("PATCH", theme_path), ("DELETE", theme_path),
                    ("PUT", theme_path + "/"), ("PUT", theme_path + "/extra"),
                ):
                    response = await client.request(method, path, headers=first, json={"theme_preference": "light"})
                    assert response.status_code == 503, (method, path, response.text)
            assert (await client.get(profile_path, headers=first)).json() == {**old, "theme_preference": "dark"}
    finally:
        await engine.dispose()
