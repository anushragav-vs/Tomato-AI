"""Tomato AI Platform — Bonus MCP Server.

Exposes three live platform tools backed by the actual database:
- get_top_spending_team(days: int = 30)
- get_provider_health()
- promote_prompt(template_slug: str, version_number: int)

Supports stdio JSON-RPC (standard MCP protocol) and can also be imported
directly for programmatic testing.
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Dict

from sqlalchemy import desc, func, select

from backend.database.models import (
    PromptTemplate,
    PromptVersion,
    ProviderConfig,
    Team,
    UsageRecord,
)
from backend.database.session import get_session_factory, init_db
from backend.providers.registry import provider_registry
from backend.routing.circuit_breaker import circuit_breaker


async def get_top_spending_team(days: int = 30) -> Dict[str, Any]:
    """Return the team with the highest INR spending over the specified window."""
    await init_db()
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, days))
    factory = get_session_factory()
    async with factory() as session:
        stmt = (
            select(
                Team.id,
                Team.name,
                func.coalesce(func.sum(UsageRecord.cost_inr), 0.0).label("spend_inr"),
                func.coalesce(func.sum(UsageRecord.total_tokens), 0).label("total_tokens"),
            )
            .join(UsageRecord, UsageRecord.team_id == Team.id)
            .where(UsageRecord.created_at >= cutoff)
            .group_by(Team.id, Team.name)
            .order_by(desc("spend_inr"))
            .limit(1)
        )
        row = (await session.execute(stmt)).first()
        if not row:
            return {"period_days": days, "top_team": None, "message": "No usage records in period."}
        return {
            "period_days": days,
            "top_team": {
                "team_id": row[0],
                "team_name": row[1],
                "spend_inr": round(float(row[2]), 6),
                "total_tokens": int(row[3]),
            },
        }


async def get_provider_health() -> Dict[str, Any]:
    """Return live provider configuration and circuit breaker health state."""
    await init_db()
    factory = get_session_factory()
    async with factory() as session:
        rows = (await session.execute(select(ProviderConfig))).scalars().all()
        cb_map = {s["provider"]: s for s in await circuit_breaker.get_all_statuses([r.name for r in rows])}
        adapters = {a.name: a for a in provider_registry.all()}
        return {
            "providers": [
                {
                    "name": r.name,
                    "is_enabled": r.is_enabled,
                    "live_configured": adapters[r.name].is_configured() if r.name in adapters else False,
                    "default_model": r.default_model,
                    "circuit_breaker": cb_map.get(r.name, {"state": "CLOSED"}),
                }
                for r in rows
            ]
        }


async def promote_prompt(template_slug: str, version_number: int) -> Dict[str, Any]:
    """Atomically promote an approved prompt version without redeploying the gateway."""
    await init_db()
    factory = get_session_factory()
    async with factory() as session:
        tmpl = (
            await session.execute(select(PromptTemplate).where(PromptTemplate.slug == template_slug))
        ).scalar_one_or_none()
        if not tmpl:
            return {"promoted": False, "error": f"Prompt template '{template_slug}' not found."}
        versions = (
            await session.execute(select(PromptVersion).where(PromptVersion.template_id == tmpl.id))
        ).scalars().all()
        target = next((v for v in versions if v.version_number == version_number), None)
        if not target:
            return {"promoted": False, "error": f"Version {version_number} not found for '{template_slug}'."}
        for v in versions:
            v.is_active = v.id == target.id
        tmpl.active_version_id = target.id
        tmpl.active_version_number = target.version_number
        await session.commit()
        return {
            "promoted": True,
            "template_slug": template_slug,
            "active_version_number": version_number,
        }


async def get_team_spend_breakdown(days: int = 30) -> Dict[str, Any]:
    """Return INR spend and token breakdown for all teams in the specified window."""
    await init_db()
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, days))
    factory = get_session_factory()
    async with factory() as session:
        stmt = (
            select(
                Team.id,
                Team.name,
                func.coalesce(func.sum(UsageRecord.cost_inr), 0.0).label("spend_inr"),
                func.coalesce(func.sum(UsageRecord.total_tokens), 0).label("total_tokens"),
                func.count(UsageRecord.id).label("request_count"),
            )
            .outerjoin(UsageRecord, (UsageRecord.team_id == Team.id) & (UsageRecord.created_at >= cutoff))
            .group_by(Team.id, Team.name)
            .order_by(desc("spend_inr"))
        )
        rows = (await session.execute(stmt)).all()
        return {
            "period_days": days,
            "teams": [
                {
                    "team_id": r[0],
                    "team_name": r[1],
                    "spend_inr": round(float(r[2]), 6),
                    "total_tokens": int(r[3]),
                    "request_count": int(r[4]),
                }
                for r in rows
            ],
        }


async def promote_prompt_version(template_slug: str, version_number: int) -> Dict[str, Any]:
    """Alias for promote_prompt matching the extended MCP tool name."""
    return await promote_prompt(template_slug, version_number)


TOOLS_MANIFEST = [
    {
        "name": "get_top_spending_team",
        "description": "Returns the team with the highest INR spending in the specified period (days).",
        "inputSchema": {
            "type": "object",
            "properties": {"days": {"type": "integer", "default": 30}},
        },
    },
    {
        "name": "get_team_spend_breakdown",
        "description": "Returns INR spend, token usage, and request count across all teams for the specified period (days).",
        "inputSchema": {
            "type": "object",
            "properties": {"days": {"type": "integer", "default": 30}},
        },
    },
    {
        "name": "get_provider_health",
        "description": "Returns provider health, configuration status, and circuit breaker state.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "promote_prompt",
        "description": "Atomically promotes an approved prompt version by template slug and version number.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "template_slug": {"type": "string"},
                "version_number": {"type": "integer"},
            },
            "required": ["template_slug", "version_number"],
        },
    },
    {
        "name": "promote_prompt_version",
        "description": "Atomically promotes an approved prompt version by template slug and version number.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "template_slug": {"type": "string"},
                "version_number": {"type": "integer"},
            },
            "required": ["template_slug", "version_number"],
        },
    },
]


async def handle_jsonrpc(msg: Dict[str, Any]) -> Dict[str, Any] | None:
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "tomato-ai-mcp", "version": "1.0.0"},
                "capabilities": {"tools": {}},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_MANIFEST}}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "get_top_spending_team":
            res = await get_top_spending_team(int(args.get("days", 30)))
        elif name == "get_team_spend_breakdown":
            res = await get_team_spend_breakdown(int(args.get("days", 30)))
        elif name == "get_provider_health":
            res = await get_provider_health()
        elif name in ("promote_prompt", "promote_prompt_version"):
            res = await promote_prompt(str(args["template_slug"]), int(args["version_number"]))
        else:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unknown tool: {name}"}}
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]},
        }
    return None


async def run_stdio() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            resp = await handle_jsonrpc(msg)
            if resp is not None:
                sys.stdout.write(json.dumps(resp) + "\n")
                sys.stdout.flush()
        except Exception as exc:
            sys.stdout.write(
                json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": str(exc)}}) + "\n"
            )
            sys.stdout.flush()


if __name__ == "__main__":
    asyncio.run(run_stdio())
