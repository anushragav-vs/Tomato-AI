"""Control Plane & Admin Dashboard REST APIs."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.agent.refund_agent import run_refund_agent, tool_check_eligibility
from backend.cache.config_cache import config_cache
from backend.cache.semantic_cache import invalidate_team_cache
from backend.config import get_settings
from backend.database.models import (
    APIKey,
    BudgetRecord,
    CacheEntry,
    EvaluationDataset,
    EvaluationRun,
    MockCustomer,
    MockOrder,
    PromptTemplate,
    PromptVersion,
    ProviderConfig,
    RefundTransaction,
    RequestTrace,
    RoutingPolicy,
    Team,
    UsageRecord,
)
from backend.database.seed import generate_api_key
from backend.database.session import get_db
from backend.evaluations.runner import execute_evaluation_run
from backend.middleware.auth import invalidate_auth_cache, verify_admin_key
from backend.providers.registry import provider_registry
from backend.redis_client import redis_client
from backend.routing.circuit_breaker import circuit_breaker
from backend.tracing.pipeline import flush_traces_once

router = APIRouter(prefix="/api", tags=["Control Plane"], dependencies=[Depends(verify_admin_key)])


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------

class TeamCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    description: str = ""
    rpm_limit: int = Field(default=60, ge=1)
    token_budget: int = Field(default=1_000_000, ge=0)
    inr_budget: float = Field(default=500.0, ge=0.0)
    routing_policy: str = "cheapest"
    blocked_topics: List[str] = Field(default_factory=list)


class TeamUpdate(BaseModel):
    description: Optional[str] = None
    rpm_limit: Optional[int] = Field(default=None, ge=1)
    token_budget: Optional[int] = Field(default=None, ge=0)
    inr_budget: Optional[float] = Field(default=None, ge=0.0)
    routing_policy: Optional[str] = None
    blocked_topics: Optional[List[str]] = None
    is_active: Optional[bool] = None


class APIKeyCreate(BaseModel):
    team_id: str
    name: str = "API Key"
    rpm_limit: Optional[int] = Field(default=None, ge=1)


class ProviderUpdate(BaseModel):
    default_model: Optional[str] = None
    input_price_inr_per_1m: Optional[float] = Field(default=None, ge=0.0)
    output_price_inr_per_1m: Optional[float] = Field(default=None, ge=0.0)
    avg_latency_ms: Optional[float] = Field(default=None, ge=1.0)
    quality_score: Optional[float] = Field(default=None, ge=0.0, le=10.0)
    priority: Optional[int] = Field(default=None, ge=1)
    is_enabled: Optional[bool] = None


class RoutingPolicyUpdate(BaseModel):
    display_name: Optional[str] = None
    strategy: Optional[str] = None
    description: Optional[str] = None
    provider_order: Optional[List[str]] = None
    fallback_enabled: Optional[bool] = None
    ab_test_enabled: Optional[bool] = None
    ab_split_ratio: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    ab_secondary_provider: Optional[str] = None


class PromptCreate(BaseModel):
    slug: str = Field(..., min_length=2, max_length=120)
    name: str = Field(..., min_length=2, max_length=160)
    description: str = ""
    team_id: Optional[str] = None
    system_prompt: str = ""
    user_template: str
    variables: List[str] = Field(default_factory=list)
    change_note: str = "Initial version"


class PromptVersionCreate(BaseModel):
    system_prompt: str = ""
    user_template: str
    variables: List[str] = Field(default_factory=list)
    change_note: str = ""
    created_by: str = "admin"


class EvalRunCreate(BaseModel):
    name: str = "Prompt & Model Comparison"
    dataset_id: str
    prompt_template_id: Optional[str] = None
    prompt_versions: List[int] = Field(default_factory=lambda: [1, 2])
    models: List[str] = Field(default_factory=list)


class RefundAgentChatRequest(BaseModel):
    message: str
    order_id: Optional[str] = None
    confirm_refund: bool = False
    history: List[Dict[str, Any]] = Field(default_factory=list)
    api_key: Optional[str] = None


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    sorted_vals = sorted(values)
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(sorted_vals[int(k)], 2)
    return round(sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f), 2)


# ---------------------------------------------------------------------------
# Overview / Analytics (M7)
# ---------------------------------------------------------------------------

@router.get("/overview")
async def get_overview(
    team_id: Optional[str] = Query(default=None),
    provider: Optional[str] = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    await flush_traces_once(consumer_name="dashboard-sync", count=100)

    trace_stmt = select(RequestTrace)
    if team_id:
        trace_stmt = trace_stmt.where(RequestTrace.team_id == team_id)
    if provider:
        trace_stmt = trace_stmt.where(RequestTrace.selected_provider == provider)
    traces = (await db.execute(trace_stmt.order_by(desc(RequestTrace.created_at)).limit(500))).scalars().all()

    total = len(traces)
    success = sum(1 for t in traces if t.status == "success")
    failed = total - success
    cache_hits = sum(1 for t in traces if t.cache_hit)
    fallbacks = sum(1 for t in traces if t.fallback_occurred)
    pii_redactions = sum(1 for t in traces if t.pii_redacted)
    latencies = [t.latency_ms for t in traces]
    total_spend = round(sum(t.cost_inr for t in traces), 4)
    total_tokens = sum(t.total_tokens for t in traces)

    spend_by_team: Dict[str, float] = defaultdict(float)
    requests_by_provider: Dict[str, int] = defaultdict(int)
    tokens_by_provider: Dict[str, int] = defaultdict(int)

    for t in traces:
        spend_by_team[t.team_name or t.team_id or "Unknown"] += t.cost_inr
        requests_by_provider[t.selected_provider] += 1
        tokens_by_provider[t.selected_provider] += t.total_tokens

    teams = (await db.execute(select(Team))).scalars().all()
    active_teams = sum(1 for t in teams if t.is_active)

    prov_rows = (await db.execute(select(ProviderConfig))).scalars().all()
    cb_statuses = {s["provider"]: s for s in await circuit_breaker.get_all_statuses([p.name for p in prov_rows])}
    adapters = {a.name: a for a in provider_registry.all()}

    provider_health = []
    for p in prov_rows:
        cb = cb_statuses.get(p.name, {})
        adapter = adapters.get(p.name)
        provider_health.append(
            {
                "name": p.name,
                "display_name": p.display_name,
                "is_enabled": p.is_enabled,
                "live_configured": adapter.is_configured() if adapter else False,
                "circuit_state": cb.get("state", "CLOSED"),
                "consecutive_failures": cb.get("consecutive_failures", 0),
                "total_failures": cb.get("total_failures", 0),
                "avg_latency_ms": cb.get("avg_latency_ms") or p.avg_latency_ms,
                "default_model": p.default_model,
            }
        )

    return {
        "total_requests": total,
        "successful_requests": success,
        "failed_requests": failed,
        "error_rate": round((failed / total) * 100, 2) if total else 0.0,
        "p50_latency_ms": _percentile(latencies, 50),
        "p95_latency_ms": _percentile(latencies, 95),
        "avg_latency_ms": round(sum(latencies) / total, 2) if total else 0.0,
        "total_spend_inr": total_spend,
        "total_tokens": total_tokens,
        "active_teams": active_teams,
        "cache_hit_rate": round((cache_hits / total) * 100, 2) if total else 0.0,
        "fallback_count": fallbacks,
        "pii_redactions": pii_redactions,
        "spend_by_team": [
            {"team": k, "spend_inr": round(v, 4)}
            for k, v in sorted(spend_by_team.items(), key=lambda x: -x[1])
        ],
        "provider_usage": [
            {
                "provider": k,
                "requests": v,
                "tokens": tokens_by_provider[k],
            }
            for k, v in requests_by_provider.items()
        ],
        "provider_health": provider_health,
        "recent_traces": [
            {
                "request_id": t.request_id,
                "team_name": t.team_name,
                "provider": t.selected_provider,
                "model": t.model,
                "route": t.selected_route,
                "latency_ms": t.latency_ms,
                "cost_inr": t.cost_inr,
                "total_tokens": t.total_tokens,
                "cache_hit": t.cache_hit,
                "fallback_occurred": t.fallback_occurred,
                "pii_redacted": t.pii_redacted,
                "status": t.status,
                "status_code": t.status_code,
                "is_mock": t.is_mock,
                "created_at": t.created_at.isoformat(),
            }
            for t in traces[:15]
        ],
    }


# ---------------------------------------------------------------------------
# Teams & API Keys (M3)
# ---------------------------------------------------------------------------

@router.get("/teams")
async def list_teams(db: AsyncSession = Depends(get_db)):
    teams = (await db.execute(select(Team).order_by(desc(Team.created_at)))).scalars().all()
    budgets = {
        b.team_id: b
        for b in (await db.execute(select(BudgetRecord).where(BudgetRecord.period == "monthly"))).scalars().all()
    }
    key_counts = dict(
        (await db.execute(select(APIKey.team_id, func.count(APIKey.id)).group_by(APIKey.team_id))).all()
    )
    return [
        {
            "id": t.id,
            "name": t.name,
            "description": t.description,
            "rpm_limit": t.rpm_limit,
            "token_budget": t.token_budget,
            "inr_budget": t.inr_budget,
            "routing_policy": t.routing_policy,
            "blocked_topics": t.blocked_topics,
            "is_active": t.is_active,
            "api_key_count": key_counts.get(t.id, 0),
            "tokens_used": budgets[t.id].tokens_used if t.id in budgets else 0,
            "inr_spent": round(budgets[t.id].inr_spent, 4) if t.id in budgets else 0.0,
            "created_at": t.created_at.isoformat(),
        }
        for t in teams
    ]


@router.post("/teams", status_code=201)
async def create_team(payload: TeamCreate, db: AsyncSession = Depends(get_db)):
    existing = (await db.execute(select(Team).where(Team.name == payload.name))).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail={"error": {"message": "Team name already exists."}})
    team = Team(
        name=payload.name,
        description=payload.description,
        rpm_limit=payload.rpm_limit,
        token_budget=payload.token_budget,
        inr_budget=payload.inr_budget,
        routing_policy=payload.routing_policy,
        blocked_topics=payload.blocked_topics,
    )
    db.add(team)
    await db.flush()
    db.add(
        BudgetRecord(
            team_id=team.id,
            period="monthly",
            token_limit=team.token_budget,
            inr_limit=team.inr_budget,
        )
    )
    raw_key, key_hash, key_prefix = generate_api_key()
    db.add(
        APIKey(
            team_id=team.id,
            name=f"{team.name} Primary Key",
            key_hash=key_hash,
            key_prefix=key_prefix,
            rpm_limit=team.rpm_limit,
        )
    )
    await db.commit()
    await redis_client.sync_team_usage(team.id, 0, 0.0)
    return {
        "id": team.id,
        "name": team.name,
        "api_key": raw_key,  # Returned once at creation time only
        "key_prefix": key_prefix,
    }


@router.patch("/teams/{team_id}")
async def update_team(team_id: str, payload: TeamUpdate, db: AsyncSession = Depends(get_db)):
    team = (await db.execute(select(Team).where(Team.id == team_id))).scalar_one_or_none()
    if not team:
        raise HTTPException(status_code=404, detail={"error": {"message": "Team not found."}})
    for field_name, val in payload.model_dump(exclude_unset=True).items():
        setattr(team, field_name, val)

    budget = (
        await db.execute(select(BudgetRecord).where(BudgetRecord.team_id == team_id, BudgetRecord.period == "monthly"))
    ).scalar_one_or_none()
    if budget:
        if payload.token_budget is not None:
            budget.token_limit = payload.token_budget
        if payload.inr_budget is not None:
            budget.inr_limit = payload.inr_budget
    await db.commit()
    config_cache.invalidate_team_budget(team_id)
    team_keys = (
        await db.execute(select(APIKey.key_hash).where(APIKey.team_id == team_id))
    ).scalars().all()
    for kh in team_keys:
        await invalidate_auth_cache(kh)
    return {"updated": True, "id": team.id}


@router.get("/api-keys")
async def list_api_keys(team_id: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    stmt = select(APIKey, Team.name).join(Team, APIKey.team_id == Team.id)
    if team_id:
        stmt = stmt.where(APIKey.team_id == team_id)
    rows = (await db.execute(stmt.order_by(desc(APIKey.created_at)))).all()
    return [
        {
            "id": k.id,
            "team_id": k.team_id,
            "team_name": tname,
            "name": k.name,
            "key_prefix": k.key_prefix,
            "rpm_limit": k.rpm_limit,
            "is_active": k.is_active,
            "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
            "created_at": k.created_at.isoformat(),
        }
        for k, tname in rows
    ]


@router.post("/api-keys", status_code=201)
async def create_api_key(payload: APIKeyCreate, db: AsyncSession = Depends(get_db)):
    team = (await db.execute(select(Team).where(Team.id == payload.team_id))).scalar_one_or_none()
    if not team:
        raise HTTPException(status_code=404, detail={"error": {"message": "Team not found."}})
    raw_key, key_hash, key_prefix = generate_api_key()
    key = APIKey(
        team_id=team.id,
        name=payload.name,
        key_hash=key_hash,
        key_prefix=key_prefix,
        rpm_limit=payload.rpm_limit or team.rpm_limit,
    )
    db.add(key)
    await db.commit()
    return {"id": key.id, "api_key": raw_key, "key_prefix": key_prefix, "team_id": team.id}


@router.post("/api-keys/{key_id}/revoke")
async def revoke_api_key(key_id: str, db: AsyncSession = Depends(get_db)):
    key = (await db.execute(select(APIKey).where(APIKey.id == key_id))).scalar_one_or_none()
    if not key:
        raise HTTPException(status_code=404, detail={"error": {"message": "API key not found."}})
    key.is_active = False
    await db.commit()
    await invalidate_auth_cache(key.key_hash)
    return {"revoked": True, "id": key_id}


# ---------------------------------------------------------------------------
# Providers & Routing Policies (M2)
# ---------------------------------------------------------------------------

@router.get("/providers")
async def list_providers(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(ProviderConfig).order_by(ProviderConfig.priority))).scalars().all()
    adapters = {a.name: a for a in provider_registry.all()}
    cb_map = {s["provider"]: s for s in await circuit_breaker.get_all_statuses([r.name for r in rows])}
    return [
        {
            "id": r.id,
            "name": r.name,
            "display_name": r.display_name,
            "default_model": r.default_model,
            "available_models": r.available_models,
            "input_price_inr_per_1m": r.input_price_inr_per_1m,
            "output_price_inr_per_1m": r.output_price_inr_per_1m,
            "avg_latency_ms": r.avg_latency_ms,
            "quality_score": r.quality_score,
            "priority": r.priority,
            "is_enabled": r.is_enabled,
            "supports_streaming": r.supports_streaming,
            "supports_tools": r.supports_tools,
            "live_configured": adapters[r.name].is_configured() if r.name in adapters else False,
            "circuit_breaker": cb_map.get(r.name, {"state": "CLOSED"}),
        }
        for r in rows
    ]


@router.patch("/providers/{name}")
async def update_provider(name: str, payload: ProviderUpdate, db: AsyncSession = Depends(get_db)):
    prov = (await db.execute(select(ProviderConfig).where(ProviderConfig.name == name))).scalar_one_or_none()
    if not prov:
        raise HTTPException(status_code=404, detail={"error": {"message": "Provider not found."}})
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(prov, k, v)
    await db.commit()
    config_cache.invalidate_providers()
    return {"updated": True, "name": name}


@router.post("/providers/{name}/reset-circuit")
async def reset_provider_circuit(name: str):
    await circuit_breaker.reset(name)
    return {"reset": True, "provider": name, "state": "CLOSED"}


@router.get("/routing-policies")
async def list_routing_policies(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(RoutingPolicy))).scalars().all()
    return [
        {
            "id": r.id,
            "name": r.name,
            "display_name": r.display_name,
            "strategy": r.strategy,
            "description": r.description,
            "provider_order": r.provider_order,
            "fallback_enabled": r.fallback_enabled,
            "ab_test_enabled": r.ab_test_enabled,
            "ab_split_ratio": r.ab_split_ratio,
            "ab_secondary_provider": r.ab_secondary_provider,
            "is_default": r.is_default,
        }
        for r in rows
    ]


@router.patch("/routing-policies/{name}")
async def update_routing_policy(name: str, payload: RoutingPolicyUpdate, db: AsyncSession = Depends(get_db)):
    pol = (await db.execute(select(RoutingPolicy).where(RoutingPolicy.name == name))).scalar_one_or_none()
    if not pol:
        raise HTTPException(status_code=404, detail={"error": {"message": "Routing policy not found."}})
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(pol, k, v)
    await db.commit()
    config_cache.invalidate_policies()
    return {"updated": True, "name": name}


# ---------------------------------------------------------------------------
# Semantic Cache (M4)
# ---------------------------------------------------------------------------

@router.get("/cache")
async def list_cache_entries(team_id: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    stmt = select(CacheEntry)
    if team_id:
        stmt = stmt.where(CacheEntry.team_id == team_id)
    entries = (await db.execute(stmt.order_by(desc(CacheEntry.created_at)).limit(100))).scalars().all()
    return [
        {
            "id": e.id,
            "team_id": e.team_id,
            "prompt_version": e.prompt_version,
            "routing_policy": e.routing_policy,
            "query_text_redacted": e.query_text_redacted,
            "provider": e.provider,
            "model": e.model,
            "hit_count": e.hit_count,
            "expires_at": e.expires_at.isoformat(),
            "created_at": e.created_at.isoformat(),
        }
        for e in entries
    ]


@router.delete("/cache")
async def clear_cache(team_id: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    deleted = await invalidate_team_cache(db, team_id=team_id)
    return {"deleted": deleted, "team_id": team_id}


# ---------------------------------------------------------------------------
# Prompt Registry (M6)
# ---------------------------------------------------------------------------

@router.get("/prompts")
async def list_prompts(db: AsyncSession = Depends(get_db)):
    templates = (await db.execute(select(PromptTemplate).order_by(desc(PromptTemplate.updated_at)))).scalars().all()
    output = []
    for t in templates:
        versions = (
            await db.execute(
                select(PromptVersion)
                .where(PromptVersion.template_id == t.id)
                .order_by(desc(PromptVersion.version_number))
            )
        ).scalars().all()
        output.append(
            {
                "id": t.id,
                "slug": t.slug,
                "name": t.name,
                "description": t.description,
                "team_id": t.team_id,
                "active_version_number": t.active_version_number,
                "active_version_id": t.active_version_id,
                "versions": [
                    {
                        "id": v.id,
                        "version_number": v.version_number,
                        "system_prompt": v.system_prompt,
                        "user_template": v.user_template,
                        "variables": v.variables,
                        "change_note": v.change_note,
                        "is_active": v.is_active,
                        "created_by": v.created_by,
                        "created_at": v.created_at.isoformat(),
                    }
                    for v in versions
                ],
            }
        )
    return output


@router.post("/prompts", status_code=201)
async def create_prompt(payload: PromptCreate, db: AsyncSession = Depends(get_db)):
    existing = (await db.execute(select(PromptTemplate).where(PromptTemplate.slug == payload.slug))).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail={"error": {"message": "Prompt slug already exists."}})
    tmpl = PromptTemplate(
        slug=payload.slug,
        name=payload.name,
        description=payload.description,
        team_id=payload.team_id,
        active_version_number=1,
    )
    db.add(tmpl)
    await db.flush()
    v1 = PromptVersion(
        template_id=tmpl.id,
        version_number=1,
        system_prompt=payload.system_prompt,
        user_template=payload.user_template,
        variables=payload.variables,
        change_note=payload.change_note,
        is_active=True,
        created_by="admin",
    )
    db.add(v1)
    await db.flush()
    tmpl.active_version_id = v1.id
    await db.commit()
    return {"id": tmpl.id, "slug": tmpl.slug, "version_number": 1}


@router.post("/prompts/{template_id}/versions", status_code=201)
async def add_prompt_version(
    template_id: str, payload: PromptVersionCreate, db: AsyncSession = Depends(get_db)
):
    tmpl = (await db.execute(select(PromptTemplate).where(PromptTemplate.id == template_id))).scalar_one_or_none()
    if not tmpl:
        raise HTTPException(status_code=404, detail={"error": {"message": "Prompt template not found."}})
    max_ver = (
        await db.execute(
            select(func.max(PromptVersion.version_number)).where(PromptVersion.template_id == template_id)
        )
    ).scalar() or 0
    ver = PromptVersion(
        template_id=tmpl.id,
        version_number=int(max_ver) + 1,
        system_prompt=payload.system_prompt,
        user_template=payload.user_template,
        variables=payload.variables,
        change_note=payload.change_note,
        is_active=False,
        created_by=payload.created_by,
    )
    db.add(ver)
    await db.commit()
    return {"id": ver.id, "version_number": ver.version_number}


@router.post("/prompts/{template_id}/promote/{version_number}")
async def promote_prompt_version(
    template_id: str, version_number: int, db: AsyncSession = Depends(get_db)
):
    """Atomic active-version update (supports zero-downtime promotion and rollback)."""
    tmpl = (await db.execute(select(PromptTemplate).where(PromptTemplate.id == template_id))).scalar_one_or_none()
    if not tmpl:
        raise HTTPException(status_code=404, detail={"error": {"message": "Prompt template not found."}})
    versions = (
        await db.execute(select(PromptVersion).where(PromptVersion.template_id == template_id))
    ).scalars().all()
    target = next((v for v in versions if v.version_number == version_number), None)
    if not target:
        raise HTTPException(status_code=404, detail={"error": {"message": "Prompt version not found."}})
    for v in versions:
        v.is_active = v.id == target.id
    tmpl.active_version_id = target.id
    tmpl.active_version_number = target.version_number
    await db.commit()
    return {"promoted": True, "template_id": tmpl.id, "active_version_number": target.version_number}


# ---------------------------------------------------------------------------
# Evaluations (M6)
# ---------------------------------------------------------------------------

@router.get("/evaluations/datasets")
async def list_datasets(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(EvaluationDataset))).scalars().all()
    return [
        {
            "id": d.id,
            "name": d.name,
            "description": d.description,
            "case_count": len(d.cases or []),
            "cases": d.cases,
        }
        for d in rows
    ]


@router.get("/evaluations/runs")
async def list_eval_runs(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(EvaluationRun).order_by(desc(EvaluationRun.created_at)).limit(50))).scalars().all()
    return [
        {
            "id": r.id,
            "name": r.name,
            "dataset_id": r.dataset_id,
            "prompt_template_id": r.prompt_template_id,
            "prompt_versions": r.prompt_versions,
            "models": r.models,
            "status": r.status,
            "summary": r.summary,
            "results": r.results,
            "error_message": r.error_message,
            "created_at": r.created_at.isoformat(),
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
        }
        for r in rows
    ]


@router.post("/evaluations/runs", status_code=201)
async def start_eval_run(payload: EvalRunCreate, db: AsyncSession = Depends(get_db)):
    run = EvaluationRun(
        name=payload.name,
        dataset_id=payload.dataset_id,
        prompt_template_id=payload.prompt_template_id,
        prompt_versions=payload.prompt_versions,
        models=payload.models,
        status="pending",
    )
    db.add(run)
    await db.commit()
    await execute_evaluation_run(db, run)
    return {
        "id": run.id,
        "status": run.status,
        "summary": run.summary,
        "results": run.results,
    }


# ---------------------------------------------------------------------------
# Traces (M7)
# ---------------------------------------------------------------------------

@router.get("/traces")
async def list_traces(
    team_id: Optional[str] = None,
    provider: Optional[str] = None,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    await flush_traces_once(consumer_name="traces-api-sync", count=100)
    stmt = select(RequestTrace)
    if team_id:
        stmt = stmt.where(RequestTrace.team_id == team_id)
    if provider:
        stmt = stmt.where(RequestTrace.selected_provider == provider)
    if status_filter:
        stmt = stmt.where(RequestTrace.status == status_filter)
    rows = (await db.execute(stmt.order_by(desc(RequestTrace.created_at)).limit(limit))).scalars().all()
    return [
        {
            "request_id": t.request_id,
            "team_id": t.team_id,
            "team_name": t.team_name,
            "selected_route": t.selected_route,
            "selected_provider": t.selected_provider,
            "model": t.model,
            "input_tokens": t.input_tokens,
            "output_tokens": t.output_tokens,
            "total_tokens": t.total_tokens,
            "cost_inr": t.cost_inr,
            "latency_ms": t.latency_ms,
            "gateway_overhead_ms": t.gateway_overhead_ms,
            "cache_hit": t.cache_hit,
            "fallback_occurred": t.fallback_occurred,
            "provider_failure": t.provider_failure,
            "attempted_providers": t.attempted_providers,
            "pii_redacted": t.pii_redacted,
            "redacted_entity_types": t.redacted_entity_types,
            "blocked_topic": t.blocked_topic,
            "is_mock": t.is_mock,
            "is_streaming": t.is_streaming,
            "status_code": t.status_code,
            "status": t.status,
            "error_message": t.error_message,
            "created_at": t.created_at.isoformat(),
        }
        for t in rows
    ]


# ---------------------------------------------------------------------------
# Refund Agent Endpoints (M8)
# ---------------------------------------------------------------------------

@router.get("/agent/orders")
async def list_mock_orders(db: AsyncSession = Depends(get_db)):
    rows = (
        await db.execute(
            select(MockOrder, MockCustomer).join(MockCustomer, MockOrder.customer_id == MockCustomer.id)
        )
    ).all()
    output = []
    for order, cust in rows:
        elig = await tool_check_eligibility(db, order.id)
        output.append(
            {
                "id": order.id,
                "customer_name": cust.name,
                "customer_tier": cust.tier,
                "restaurant_name": order.restaurant_name,
                "items": order.items,
                "amount_inr": order.amount_inr,
                "status": order.status,
                "issue_type": order.issue_type,
                "issue_description": order.issue_description,
                "delivered_hours_ago": order.delivered_hours_ago,
                "refund_status": order.refund_status,
                "eligibility": elig,
            }
        )
    return {"mock_environment": True, "orders": output}


@router.get("/agent/refunds")
async def list_refund_transactions(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(RefundTransaction).order_by(desc(RefundTransaction.created_at)))).scalars().all()
    return [
        {
            "id": r.id,
            "order_id": r.order_id,
            "amount_inr": r.amount_inr,
            "reason": r.reason,
            "status": r.status,
            "is_mock_environment": r.is_mock_environment,
            "trace_request_id": r.trace_request_id,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/agent/chat")
async def agent_chat(
    payload: RefundAgentChatRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Run the Tomato Refund Resolution Agent strictly via /v1/chat/completions."""
    api_key = payload.api_key
    if not api_key:
        # Provision an ephemeral key for the Refund Operations team when running from Admin UI
        team = (await db.execute(select(Team).where(Team.id == "team_refund_ops"))).scalar_one_or_none()
        if not team:
            team = (await db.execute(select(Team).limit(1))).scalar_one_or_none()
        if not team:
            raise HTTPException(status_code=400, detail={"error": {"message": "No team available for agent."}})
        raw_key, key_hash, key_prefix = generate_api_key()
        db.add(
            APIKey(
                team_id=team.id,
                name="Refund Agent Session Key",
                key_hash=key_hash,
                key_prefix=key_prefix,
                rpm_limit=team.rpm_limit,
            )
        )
        await db.commit()
        api_key = raw_key

    # Use ASGI in-process transport so the agent genuinely hits /v1/chat/completions without port deadlock
    import httpx
    transport = httpx.ASGITransport(app=request.app)
    result = await run_refund_agent(
        db=db,
        gateway_base_url="http://tomato-gateway.local",
        api_key=api_key,
        user_message=payload.message,
        conversation_history=payload.history,
        confirm_refund=payload.confirm_refund,
        order_id_hint=payload.order_id,
        transport=transport,
    )
    return result


# ---------------------------------------------------------------------------
# Settings Overview
# ---------------------------------------------------------------------------

@router.get("/settings")
async def get_platform_settings():
    settings = get_settings()
    redis_info = await redis_client.health()
    return {
        "app_name": settings.app_name,
        "app_env": settings.app_env,
        "enable_eval_hooks": settings.enable_eval_hooks,
        "default_routing_policy": settings.default_routing_policy,
        "allow_mock_providers": settings.allow_mock_providers,
        "database_backend": "sqlite" if settings.is_sqlite else "postgresql+pgvector",
        "redis_mode": redis_info.get("mode", "unknown"),
        "cache_similarity_threshold": settings.cache_similarity_threshold,
        "cache_ttl_seconds": settings.cache_ttl_seconds,
        "circuit_breaker_failure_threshold": settings.circuit_breaker_failure_threshold,
        "circuit_breaker_recovery_seconds": settings.circuit_breaker_recovery_seconds,
        "guardrails_enable_hindi_pii": settings.guardrails_enable_hindi_pii,
        "gemini_configured": bool(settings.gemini_api_key.strip()),
        "groq_configured": bool(settings.groq_api_key.strip()),
        "usd_to_inr_rate": settings.usd_to_inr_rate,
        "pii_limitation_note": (
            "Regex-based PII detection covers common Indian/international phone numbers, emails, "
            "Aadhaar-like and PAN-like patterns plus Hindi labels, but cannot guarantee 100% recall "
            "against obfuscated or free-form contextual PII."
        ),
    }
