"""Tests for ₹0 cloud deployment preparation:
- Neon asyncpg SSL URL normalization (preserves extra query params)
- Signed HttpOnly admin session cookie login/verify/expiry
- Production mode rejects unauthenticated admin API requests with 401
- Public eval hooks remain accessible even in APP_ENV=production
"""

from __future__ import annotations

import os
import tempfile
import time

import httpx
import pytest

from backend.config import get_settings, normalize_async_database_url
from backend.middleware.auth import create_admin_session_token, verify_admin_session_token


def test_normalize_neon_async_database_url_preserves_params():
    neon_url = "postgresql://user:pass@ep-cool.neon.tech/tomato?sslmode=require&application_name=tomato&channel_binding=require"
    norm = normalize_async_database_url(neon_url)
    assert norm.startswith("postgresql+asyncpg://user:pass@ep-cool.neon.tech/tomato?")
    assert "ssl=require" in norm
    assert "sslmode=" not in norm
    assert "channel_binding=" not in norm
    assert "application_name=tomato" in norm

    assert normalize_async_database_url("sqlite+aiosqlite:///./local.db") == "sqlite+aiosqlite:///./local.db"


def test_admin_session_token_sign_verify_and_expiry():
    token = create_admin_session_token(ttl_seconds=60)
    assert verify_admin_session_token(token) is True
    assert verify_admin_session_token(token + "tamper") is False
    assert verify_admin_session_token(None) is False

    expired = create_admin_session_token(ttl_seconds=-10)
    assert verify_admin_session_token(expired) is False


@pytest.mark.asyncio
async def test_production_admin_login_cookie_and_eval_hooks_remain_public(monkeypatch):
    from backend.database.session import dispose_engine, init_db
    from backend.database.base import Base
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from backend.database.session import get_db

    fd, db_path = tempfile.mkstemp(suffix="_cloud_prep.db")
    os.close(fd)
    eng = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

    async def _override_get_db():
        async with sm() as s:
            yield s

    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "admin_api_key", "test-prod-admin-key-123")
    monkeypatch.setattr(settings, "cors_origins", "https://tomato-ai.vercel.app")

    from backend.main import app
    app.dependency_overrides[get_db] = _override_get_db

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            # Unauthenticated control-plane request MUST return 401 in production
            unauth = await client.get("/api/teams")
            assert unauth.status_code == 401

            # Public eval hooks MUST still be accessible
            ev = await client.get("/api/eval/providers")
            assert ev.status_code == 200

            # Invalid login rejected
            bad_login = await client.post(
                "/api/auth/login",
                headers={"Origin": "https://tomato-ai.vercel.app"},
                json={"admin_key": "wrong"},
            )
            assert bad_login.status_code == 401

            # Valid login issues signed HttpOnly cookie
            ok_login = await client.post(
                "/api/auth/login",
                headers={"Origin": "https://tomato-ai.vercel.app"},
                json={"admin_key": "test-prod-admin-key-123"},
            )
            assert ok_login.status_code == 200
            assert ok_login.json()["authenticated"] is True
            cookie_val = ok_login.cookies.get(settings.admin_cookie_name)
            assert cookie_val is not None
            assert verify_admin_session_token(cookie_val) is True
            assert "test-prod-admin-key-123" not in cookie_val

            # Logout clears cookie
            logout = await client.post("/api/auth/logout")
            assert logout.status_code == 200
            assert logout.json()["authenticated"] is False
    finally:
        app.dependency_overrides.pop(get_db, None)
        await eng.dispose()
        if os.path.exists(db_path):
            os.remove(db_path)
