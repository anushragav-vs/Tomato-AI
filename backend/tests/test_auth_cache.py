"""Tests for Redis-backed auth metadata caching with immediate revocation semantics."""

from __future__ import annotations

import os
import tempfile

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.database.base import Base
from backend.database.models import APIKey, Team
from backend.database.seed import generate_api_key
from backend.middleware.auth import auth_cache_key, authenticate_api_key, invalidate_auth_cache
from backend.redis_client import redis_client


@pytest.mark.asyncio
async def test_auth_cache_hit_immediate_revocation_and_no_plaintext():
    fd, db_path = tempfile.mkstemp(suffix="_auth_cache.db")
    os.close(fd)
    eng = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    try:
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sm = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

        raw_key, key_hash, key_prefix = generate_api_key()
        async with sm() as db:
            team = Team(id="team_auth_test", name="Auth Cache Test Team")
            db.add(team)
            await db.flush()
            db.add(APIKey(team_id=team.id, name="Test Key", key_hash=key_hash, key_prefix=key_prefix))
            await db.commit()

        # First call populates cache
        async with sm() as db:
            k1, t1 = await authenticate_api_key(authorization=f"Bearer {raw_key}", db=db)
            assert k1.team_id == "team_auth_test"
            assert t1.name == "Auth Cache Test Team"

        # Plaintext key must NEVER appear in cached payload
        cached = await redis_client.get_json(auth_cache_key(key_hash))
        assert cached is not None
        assert raw_key not in str(cached)

        # Second call succeeds from cache
        async with sm() as db:
            k2, t2 = await authenticate_api_key(authorization=f"Bearer {raw_key}", db=db)
            assert k2.team_id == "team_auth_test"
            assert t2.id == "team_auth_test"

        # Revoke in DB AND invalidate cache immediately
        async with sm() as db:
            key_row = (await db.execute(select(APIKey).where(APIKey.key_hash == key_hash))).scalar_one()
            key_row.is_active = False
            await db.commit()
        await invalidate_auth_cache(key_hash)

        # Revoked key must be rejected IMMEDIATELY with 403
        async with sm() as db:
            with pytest.raises(HTTPException) as exc:
                await authenticate_api_key(authorization=f"Bearer {raw_key}", db=db)
            assert exc.value.status_code == 403
    finally:
        await eng.dispose()
        if os.path.exists(db_path):
            os.remove(db_path)
