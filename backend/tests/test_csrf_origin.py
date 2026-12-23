"""Tests for CSRF Origin validation on login and cookie-authenticated admin mutations."""

from __future__ import annotations

import os
import tempfile

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.config import get_settings
from backend.database.base import Base
from backend.database.session import get_db


@pytest.mark.asyncio
async def test_origin_csrf_protection_on_login_and_admin_mutations(monkeypatch):
    fd, db_path = tempfile.mkstemp(suffix="_csrf.db")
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
    monkeypatch.setattr(settings, "admin_api_key", "prod-csrf-test-key")
    monkeypatch.setattr(settings, "cors_origins", "https://tomato-ai.vercel.app")

    from backend.main import app
    app.dependency_overrides[get_db] = _override_get_db

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://tomato-ai.vercel.app") as client:
            # 1. Missing Origin on login -> 403
            r_no_orig = await client.post("/api/auth/login", json={"admin_key": "prod-csrf-test-key"})
            assert r_no_orig.status_code == 403

            # 2. Untrusted Origin on login -> 403
            r_bad_orig = await client.post(
                "/api/auth/login",
                headers={"Origin": "https://evil.example.com"},
                json={"admin_key": "prod-csrf-test-key"},
            )
            assert r_bad_orig.status_code == 403

            # 3. Trusted Origin on login -> 200 with SameSite=Lax HttpOnly cookie
            r_ok = await client.post(
                "/api/auth/login",
                headers={"Origin": "https://tomato-ai.vercel.app"},
                json={"admin_key": "prod-csrf-test-key"},
            )
            assert r_ok.status_code == 200
            set_cookie = r_ok.headers.get("set-cookie", "").lower()
            assert "httponly" in set_cookie
            assert "samesite=lax" in set_cookie
            assert "secure" in set_cookie

            # 4. Cookie-auth DELETE with missing Origin -> 403
            r_del_no_orig = await client.delete("/api/cache")
            assert r_del_no_orig.status_code == 403

            # 5. Cookie-auth DELETE with untrusted Origin -> 403
            r_del_bad_orig = await client.delete("/api/cache", headers={"Origin": "https://evil.example.com"})
            assert r_del_bad_orig.status_code == 403

            # 6. Cookie-auth DELETE with valid Origin -> 200
            r_del_ok = await client.delete("/api/cache", headers={"Origin": "https://tomato-ai.vercel.app"})
            assert r_del_ok.status_code == 200

            # 7. Public eval hook remains accessible without cookie or Origin
            r_eval = await client.get("/api/eval/providers")
            assert r_eval.status_code == 200
    finally:
        app.dependency_overrides.pop(get_db, None)
        await eng.dispose()
        if os.path.exists(db_path):
            os.remove(db_path)
