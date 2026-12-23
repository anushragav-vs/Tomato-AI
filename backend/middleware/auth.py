"""Authentication helpers for API keys (SHA-256 hash lookup) and Admin endpoints."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from datetime import datetime, timezone
from typing import Optional, Tuple

from fastapi import Cookie, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import get_settings
from backend.database.models import APIKey, Team
from backend.database.seed import hash_api_key
from backend.database.session import get_db
from backend.redis_client import redis_client

AUTH_CACHE_TTL_SECONDS = 15


def auth_cache_key(key_hash: str) -> str:
    """Cache key uses SHA-256 hash only — plaintext API keys are never cached."""
    return f"tomato:auth:{key_hash}"


async def invalidate_auth_cache(key_hash: str) -> None:
    await redis_client.delete_key(auth_cache_key(key_hash))


async def authenticate_api_key(
    authorization: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> Tuple[APIKey, Team]:
    """Validate Authorization: Bearer <api_key> and return (APIKey, Team)."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error": {
                    "message": "Missing or invalid Authorization header. Expected 'Bearer <api_key>'.",
                    "type": "authentication_error",
                    "code": "missing_api_key",
                }
            },
        )
    raw_key = authorization.split(" ", 1)[1].strip()
    if not raw_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": {"message": "Empty API key.", "type": "authentication_error"}},
        )

    key_hash = hash_api_key(raw_key)
    cache_k = auth_cache_key(key_hash)

    # Fast path: Redis-backed metadata cache (immediately invalidated on revoke / team update).
    # On Redis failure, get_json returns None and we fall back to authoritative PostgreSQL.
    cached = await redis_client.get_json(cache_k)
    if cached:
        if not cached.get("key_is_active"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error": {"message": "API key has been deactivated.", "type": "permission_error"}},
            )
        if not cached.get("team_is_active"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error": {"message": "Team is inactive.", "type": "permission_error"}},
            )
        cached_key = APIKey(
            id=cached["key_id"],
            team_id=cached["team_id"],
            key_hash=key_hash,
            key_prefix=cached["key_prefix"],
            rpm_limit=cached["key_rpm_limit"],
            is_active=True,
        )
        cached_team = Team(
            id=cached["team_id"],
            name=cached["team_name"],
            rpm_limit=cached["team_rpm_limit"],
            token_budget=cached["team_token_budget"],
            inr_budget=cached["team_inr_budget"],
            routing_policy=cached["team_routing_policy"],
            blocked_topics=cached["team_blocked_topics"],
            is_active=True,
        )
        return cached_key, cached_team

    stmt = (
        select(APIKey, Team)
        .join(Team, APIKey.team_id == Team.id)
        .where(APIKey.key_hash == key_hash)
    )
    row = (await db.execute(stmt)).first()
    if not row:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error": {
                    "message": "Invalid API key.",
                    "type": "authentication_error",
                    "code": "invalid_api_key",
                }
            },
        )
    api_key, team = row
    if not api_key.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": {"message": "API key has been deactivated.", "type": "permission_error"}},
        )
    if not team.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": {"message": "Team is inactive.", "type": "permission_error"}},
        )

    await redis_client.set_json(
        cache_k,
        {
            "key_id": api_key.id,
            "key_prefix": api_key.key_prefix,
            "key_rpm_limit": api_key.rpm_limit,
            "key_is_active": bool(api_key.is_active),
            "team_id": team.id,
            "team_name": team.name,
            "team_rpm_limit": team.rpm_limit,
            "team_token_budget": team.token_budget,
            "team_inr_budget": team.inr_budget,
            "team_routing_policy": team.routing_policy,
            "team_blocked_topics": list(team.blocked_topics or []),
            "team_is_active": bool(team.is_active),
        },
        ttl_seconds=AUTH_CACHE_TTL_SECONDS,
    )
    api_key.last_used_at = datetime.now(timezone.utc)
    return api_key, team


def create_admin_session_token(ttl_seconds: Optional[int] = None) -> str:
    """Create an HMAC-SHA256 signed admin session token (exp.nonce.sig)."""
    settings = get_settings()
    ttl = ttl_seconds if ttl_seconds is not None else settings.admin_session_ttl_seconds
    exp = int(time.time()) + ttl
    nonce = secrets.token_urlsafe(16)
    payload = f"{exp}.{nonce}"
    sig = hmac.new(
        settings.secret_key.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload}.{sig}"


def verify_admin_session_token(token: Optional[str]) -> bool:
    """Validate signature and expiry of an admin session token in constant time."""
    if not token:
        return False
    parts = token.split(".")
    if len(parts) != 3:
        return False
    exp_s, nonce, provided_sig = parts
    try:
        exp = int(exp_s)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    settings = get_settings()
    expected_sig = hmac.new(
        settings.secret_key.encode("utf-8"),
        f"{exp_s}.{nonce}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return secrets.compare_digest(provided_sig, expected_sig)


def validate_request_origin(request: Request) -> None:
    """Validate Origin header against exact CORS_ORIGINS allowlist (CSRF protection).

    Rejects missing, wildcard, or untrusted Origin headers with HTTP 403.
    """
    settings = get_settings()
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    allowed = {o.rstrip("/") for o in settings.cors_origin_list if o and o != "*"}
    if not origin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": {
                    "message": "Missing Origin header for state-changing browser request.",
                    "type": "csrf_error",
                }
            },
        )
    if origin not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": {
                    "message": "Untrusted Origin header rejected.",
                    "type": "csrf_error",
                }
            },
        )


def verify_admin_key(
    request: Request,
    x_admin_key: Optional[str] = Header(default=None),
) -> bool:
    """Header/session guard for sensitive admin endpoints.

    Accepts either:
    1. Valid X-Admin-Key header (constant-time check, non-browser CLI clients), OR
    2. Valid HMAC-signed HttpOnly admin session cookie (from POST /api/auth/login).
       State-changing cookie-authenticated requests (POST/PUT/PATCH/DELETE) also
       enforce strict Origin validation against CORS_ORIGINS in APP_ENV=production.

    In APP_ENV=production, missing/invalid credentials are strictly rejected with HTTP 401.
    In local development mode, missing credentials remain permitted for smooth local UI use.
    """
    settings = get_settings()
    if not settings.admin_api_key:
        return True

    if x_admin_key is not None:
        if secrets.compare_digest(x_admin_key, settings.admin_api_key):
            return True
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": {"message": "Invalid admin key.", "type": "authentication_error"}},
        )

    session_token = request.cookies.get(settings.admin_cookie_name)
    if session_token is not None:
        if not verify_admin_session_token(session_token):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error": {"message": "Invalid or expired admin session.", "type": "authentication_error"}},
            )
        if settings.app_env.lower() == "production" and request.method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
            validate_request_origin(request)
        return True

    if settings.app_env.lower() == "production":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": {"message": "Admin authentication required.", "type": "authentication_error"}},
        )
    return True
