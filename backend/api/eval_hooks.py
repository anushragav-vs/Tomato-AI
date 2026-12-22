"""Mandatory automated evaluation test contract endpoints (Section 15).

Gated by ENABLE_EVAL_HOOKS=true.
- POST /api/eval/team
- GET  /api/eval/providers
"""

from __future__ import annotations

import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import get_settings
from backend.database.models import APIKey, BudgetRecord, ProviderConfig, Team
from backend.database.seed import generate_api_key
from backend.database.session import get_db
from backend.providers.registry import provider_registry
from backend.redis_client import redis_client

router = APIRouter(prefix="/api/eval", tags=["Evaluation Hooks"])


def _ensure_enabled() -> None:
    if not get_settings().enable_eval_hooks:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"message": "Evaluation hooks are disabled."}},
        )


class EvalTeamRequest(BaseModel):
    name: Optional[str] = None
    rpm: Optional[int] = Field(default=60, ge=1)
    budget_inr: Optional[float] = Field(default=500.0, ge=0.0)
    token_budget: Optional[int] = Field(default=1_000_000, ge=0)
    blocked_topics: Optional[List[str]] = Field(default_factory=list)
    routing_policy: Optional[str] = Field(default=None)


@router.post("/team")
async def create_eval_team(
    payload: EvalTeamRequest = EvalTeamRequest(),
    db: AsyncSession = Depends(get_db),
):
    _ensure_enabled()
    settings = get_settings()

    suffix = uuid.uuid4().hex[:8]
    team_name = payload.name or f"Eval Team {suffix}"
    rpm = payload.rpm if payload.rpm is not None else 60
    budget_inr = payload.budget_inr if payload.budget_inr is not None else 500.0
    token_budget = payload.token_budget if payload.token_budget is not None else 1_000_000
    blocked_topics = payload.blocked_topics or []
    routing_policy = payload.routing_policy or settings.default_routing_policy

    team = Team(
        name=team_name,
        description="Auto-provisioned via /api/eval/team contract.",
        rpm_limit=rpm,
        token_budget=token_budget,
        inr_budget=budget_inr,
        routing_policy=routing_policy,
        blocked_topics=blocked_topics,
        is_active=True,
    )
    db.add(team)
    await db.flush()

    db.add(
        BudgetRecord(
            team_id=team.id,
            period="monthly",
            token_limit=token_budget,
            tokens_used=0,
            inr_limit=budget_inr,
            inr_spent=0.0,
        )
    )
    raw_key, key_hash, key_prefix = generate_api_key()
    db.add(
        APIKey(
            team_id=team.id,
            name="Eval API Key",
            key_hash=key_hash,
            key_prefix=key_prefix,
            rpm_limit=rpm,
            is_active=True,
        )
    )
    await db.commit()
    await redis_client.sync_team_usage(team.id, 0, 0.0)

    # Exact mandatory contract shape
    return {"api_key": raw_key}


@router.get("/providers")
async def get_eval_providers(db: AsyncSession = Depends(get_db)):
    _ensure_enabled()
    rows = (
        await db.execute(select(ProviderConfig).where(ProviderConfig.is_enabled == True))  # noqa: E712
    ).scalars().all()
    registered = set(provider_registry.list_names())
    names = [r.name for r in rows if r.name in registered]
    if not names:
        names = provider_registry.list_names()
    return {"providers": names}
