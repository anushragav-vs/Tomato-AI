"""Unit tests for HotPathConfigCache: TTL expiry, invalidation, and isolation."""

from __future__ import annotations

import asyncio
import os
import tempfile

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.cache.config_cache import HotPathConfigCache
from backend.database.base import Base
from backend.database.seed import seed_database


@pytest.mark.asyncio
async def test_config_cache_hit_invalidation_and_expiry():
    fd, db_path = tempfile.mkstemp(suffix="_cfg_cache.db")
    os.close(fd)
    eng = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    try:
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sm = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

        async with sm() as db:
            await seed_database(db)

        cache = HotPathConfigCache(ttl_seconds=0.15)
        async with sm() as db:
            p1 = await cache.get_providers(db)
            p2 = await cache.get_providers(db)
            assert p1 is p2  # Served from cache

            cache.invalidate_providers()
            p3 = await cache.get_providers(db)
            assert p3 is not p1  # Refetched after explicit invalidation

            pol1 = await cache.get_policy(db, "cheapest")
            pol2 = await cache.get_policy(db, "cheapest")
            assert pol1 is not None
            assert pol1 is pol2

            # TTL expiry triggers refresh
            await asyncio.sleep(0.2)
            pol3 = await cache.get_policy(db, "cheapest")
            assert pol3 is not None
            assert pol3 is not pol1
    finally:
        await eng.dispose()
        if os.path.exists(db_path):
            os.remove(db_path)
