"""FastAPI entrypoint for Tomato AI Platform — Gateway + Control Plane."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional, Tuple

from fastapi import Depends, FastAPI, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.control_plane import router as control_plane_router
from backend.api.eval_hooks import router as eval_hooks_router
from backend.config import get_settings
from backend.database.models import APIKey, ProviderConfig, Team
from backend.database.seed import seed_database
from backend.database.session import (
    check_db_health,
    dispose_engine,
    get_db,
    get_session_factory,
    init_db,
)
from backend.gateway.service import handle_chat_completion
from backend.middleware.auth import (
    authenticate_api_key,
    create_admin_session_token,
    validate_request_origin,
    verify_admin_session_token,
)
from backend.redis_client import redis_client
from backend.tracing.pipeline import flush_traces_once

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)


async def _background_trace_loop(stop_event: asyncio.Event) -> None:
    poll_interval = get_settings().trace_poll_interval_seconds
    if poll_interval <= 0:
        return
    while not stop_event.is_set():
        try:
            saved = await flush_traces_once(consumer_name="in-process-worker", count=50)
            if saved == 0:
                await asyncio.sleep(poll_interval)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.debug("In-process trace consumer error: %s", exc)
            await asyncio.sleep(max(1.0, poll_interval))


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    await init_db()
    factory = get_session_factory()
    async with factory() as session:
        await seed_database(session)
    await redis_client.connect()

    stop_event = asyncio.Event()
    trace_task: Optional[asyncio.Task[None]] = None
    if settings.enable_in_process_trace_consumer:
        trace_task = asyncio.create_task(_background_trace_loop(stop_event))

    yield

    stop_event.set()
    if trace_task:
        trace_task.cancel()
        try:
            await trace_task
        except asyncio.CancelledError:
            pass
    await redis_client.close()
    await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title="Tomato AI Platform",
        description="The LLM Gateway 40 Teams Ship On — India AI Open Round 2",
        version="1.0.0",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            "X-Tomato-Request-Id",
            "X-Tomato-Provider",
            "X-Tomato-Route",
            "X-Tomato-Fallback",
            "X-Tomato-Cache",
            "X-Tomato-Cache-Similarity",
            "X-Tomato-Mock",
            "X-Tomato-Gateway-Overhead-Ms",
            "X-Tomato-Provider-Latency-Ms",
            "X-Tomato-Upstream-Total-Ms",
            "X-Tomato-Upstream-Setup-Ms",
            "X-Tomato-Fallback-Ms",
        ],
    )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"error": {"message": "Internal gateway error.", "type": "server_error"}},
        )

    # Health & Readiness
    @application.get("/health", tags=["Health"])
    async def health():
        db_ok = await check_db_health()
        redis_status = await redis_client.health()
        return {
            "status": "ok" if (db_ok and redis_status.get("healthy")) else "degraded",
            "service": "tomato-ai-platform",
            "database": "healthy" if db_ok else "unhealthy",
            "redis": redis_status,
            "eval_hooks_enabled": settings.enable_eval_hooks,
        }

    @application.get("/ready", tags=["Health"])
    async def ready():
        db_ok = await check_db_health()
        redis_status = await redis_client.health()
        is_ready = db_ok and bool(redis_status.get("healthy"))
        return JSONResponse(
            status_code=200 if is_ready else 503,
            content={"ready": is_ready, "database": db_ok, "redis": redis_status},
        )

    # OpenAI-Compatible Data Plane (M1)
    @application.post("/v1/chat/completions", tags=["Gateway"])
    async def chat_completions(
        request: Request,
        auth: Tuple[APIKey, Team] = Depends(authenticate_api_key),
        db: AsyncSession = Depends(get_db),
        x_tomato_chaos: Optional[str] = Header(default=None),
        x_tomato_prompt_version: Optional[str] = Header(default=None),
    ):
        api_key, team = auth
        body: Dict[str, Any] = await request.json()
        return await handle_chat_completion(
            body=body,
            api_key=api_key,
            team=team,
            db=db,
            chaos_header=x_tomato_chaos,
            prompt_version_header=x_tomato_prompt_version,
        )

    @application.get("/v1/models", tags=["Gateway"])
    async def list_models(db: AsyncSession = Depends(get_db)):
        rows = (await db.execute(select(ProviderConfig).where(ProviderConfig.is_enabled == True))).scalars().all()  # noqa: E712
        models = [{"id": "auto", "object": "model", "owned_by": "tomato-gateway"}]
        for p in rows:
            for m in p.available_models or [p.default_model]:
                models.append({"id": m, "object": "model", "owned_by": p.name})
        return {"object": "list", "data": models}

    # Admin Session Auth (signed HttpOnly cookie for same-origin Vercel proxy + Render)
    @application.post("/api/auth/login", tags=["Auth"])
    async def admin_login(request: Request):
        import secrets as _secrets

        cfg = get_settings()
        is_prod = cfg.app_env.lower() == "production"
        if is_prod:
            validate_request_origin(request)
        body: Dict[str, Any] = await request.json()
        provided = str(body.get("admin_key") or "")
        if not cfg.admin_api_key or not _secrets.compare_digest(provided, cfg.admin_api_key):
            return JSONResponse(
                status_code=401,
                content={"error": {"message": "Invalid admin credential.", "type": "authentication_error"}},
            )
        token = create_admin_session_token()
        resp = JSONResponse(content={"authenticated": True})
        resp.set_cookie(
            key=cfg.admin_cookie_name,
            value=token,
            max_age=cfg.admin_session_ttl_seconds,
            httponly=True,
            secure=is_prod,
            samesite="lax",
            path="/",
        )
        return resp

    @application.post("/api/auth/logout", tags=["Auth"])
    async def admin_logout():
        cfg = get_settings()
        resp = JSONResponse(content={"authenticated": False})
        resp.delete_cookie(key=cfg.admin_cookie_name, path="/")
        return resp

    @application.get("/api/auth/status", tags=["Auth"])
    async def admin_auth_status(request: Request):
        cfg = get_settings()
        token = request.cookies.get(cfg.admin_cookie_name)
        is_prod = cfg.app_env.lower() == "production"
        return {
            "authenticated": verify_admin_session_token(token),
            "auth_required": is_prod,
        }

    # Evaluation Hooks & Control Plane
    application.include_router(eval_hooks_router)
    application.include_router(control_plane_router)
    return application


app = create_app()
