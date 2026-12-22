"""Short-TTL in-process hot-path cache for read-mostly gateway configuration.

Caches:
- ProviderConfig list (invalidated on PATCH /api/providers/{name})
- RoutingPolicy map (invalidated on PATCH /api/routing-policies/{name})
- Team budget LIMITS only (token_limit, inr_limit) — NEVER mutable spend balances.
  Atomic Redis Lua scripts remain 100% authoritative for live budget & RPM enforcement.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.database.models import BudgetRecord, ProviderConfig, RoutingPolicy, Team

DEFAULT_TTL_SECONDS = 15.0


@dataclass
class _CacheEntry:
    value: object
    expires_at: float


class HotPathConfigCache:
    def __init__(self, ttl_seconds: float = DEFAULT_TTL_SECONDS) -> None:
        self._ttl = ttl_seconds
        self._providers: Optional[_CacheEntry] = None
        self._policies: Optional[_CacheEntry] = None
        self._budget_limits: Dict[str, _CacheEntry] = {}

    async def get_providers(self, db: AsyncSession) -> List[ProviderConfig]:
        now = time.monotonic()
        if self._providers is not None and now < self._providers.expires_at:
            return self._providers.value  # type: ignore[return-value]
        rows = (await db.execute(select(ProviderConfig))).scalars().all()
        # Detach values so cached ORM instances are safe across sessions
        for r in rows:
            db.expunge(r)
        self._providers = _CacheEntry(value=rows, expires_at=now + self._ttl)
        return rows

    async def get_policy(self, db: AsyncSession, name: str) -> Optional[RoutingPolicy]:
        now = time.monotonic()
        if self._policies is not None and now < self._policies.expires_at:
            return self._policies.value.get(name)  # type: ignore[union-attr]
        rows = (await db.execute(select(RoutingPolicy))).scalars().all()
        policy_map: Dict[str, RoutingPolicy] = {}
        for r in rows:
            db.expunge(r)
            policy_map[r.name] = r
        self._policies = _CacheEntry(value=policy_map, expires_at=now + self._ttl)
        return policy_map.get(name)

    async def get_budget_limits(self, db: AsyncSession, team: Team) -> Tuple[int, float]:
        """Return (token_limit, inr_limit). Mutable balances ALWAYS stay in Redis."""
        now = time.monotonic()
        entry = self._budget_limits.get(team.id)
        if entry is not None and now < entry.expires_at:
            return entry.value  # type: ignore[return-value]
        stmt = select(BudgetRecord).where(
            BudgetRecord.team_id == team.id, BudgetRecord.period == "monthly"
        )
        record = (await db.execute(stmt)).scalar_one_or_none()
        if record is None:
            record = BudgetRecord(
                team_id=team.id,
                period="monthly",
                token_limit=team.token_budget,
                tokens_used=0,
                inr_limit=team.inr_budget,
                inr_spent=0.0,
            )
            db.add(record)
            await db.flush()
        limits = (int(record.token_limit), float(record.inr_limit))
        self._budget_limits[team.id] = _CacheEntry(value=limits, expires_at=now + self._ttl)
        return limits

    def invalidate_providers(self) -> None:
        self._providers = None

    def invalidate_policies(self) -> None:
        self._policies = None

    def invalidate_team_budget(self, team_id: str) -> None:
        self._budget_limits.pop(team_id, None)

    def clear_all(self) -> None:
        self._providers = None
        self._policies = None
        self._budget_limits.clear()


config_cache = HotPathConfigCache()
