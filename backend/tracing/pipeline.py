"""Non-blocking async tracing pipeline using Redis Streams.

Gateway requests ONLY call enqueue_trace() (XADD to Redis Streams / in-memory stream).
Database persistence happens asynchronously in flush_traces_once(), run either by
workers/trace_worker.py or the background consumer task.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List

from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import get_settings
from backend.database.models import RequestTrace
from backend.database.session import get_session_factory
from backend.redis_client import redis_client

logger = logging.getLogger(__name__)


async def enqueue_trace(event: Dict[str, Any]) -> str:
    """Push a PII-safe trace event to Redis Streams without touching PostgreSQL."""
    settings = get_settings()
    event.setdefault("created_at", datetime.now(timezone.utc).isoformat())
    return await redis_client.xadd(settings.trace_stream_name, event)


async def persist_trace_events(session: AsyncSession, events: List[Dict[str, Any]]) -> int:
    """Persist a batch of trace dicts into request_traces."""
    saved = 0
    for ev in events:
        created_raw = ev.get("created_at")
        if isinstance(created_raw, str):
            try:
                created_at = datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
            except ValueError:
                created_at = datetime.now(timezone.utc)
        else:
            created_at = datetime.now(timezone.utc)

        trace = RequestTrace(
            request_id=ev["request_id"],
            team_id=ev.get("team_id"),
            team_name=ev.get("team_name"),
            selected_route=ev.get("selected_route", "cheapest"),
            selected_provider=ev.get("selected_provider", "unknown"),
            model=ev.get("model", "auto"),
            input_tokens=int(ev.get("input_tokens", 0)),
            output_tokens=int(ev.get("output_tokens", 0)),
            total_tokens=int(ev.get("total_tokens", 0)),
            cost_inr=float(ev.get("cost_inr", 0.0)),
            latency_ms=float(ev.get("latency_ms", 0.0)),
            gateway_overhead_ms=float(ev.get("gateway_overhead_ms", 0.0)),
            cache_hit=bool(ev.get("cache_hit", False)),
            fallback_occurred=bool(ev.get("fallback_occurred", False)),
            provider_failure=ev.get("provider_failure"),
            attempted_providers=ev.get("attempted_providers") or [],
            pii_redacted=bool(ev.get("pii_redacted", False)),
            redacted_entity_types=ev.get("redacted_entity_types") or [],
            blocked_topic=ev.get("blocked_topic"),
            is_mock=bool(ev.get("is_mock", False)),
            is_streaming=bool(ev.get("is_streaming", False)),
            prompt_version=ev.get("prompt_version"),
            status_code=int(ev.get("status_code", 200)),
            status=ev.get("status", "success"),
            error_message=ev.get("error_message"),
            metadata_json=ev.get("metadata_json") or {},
            created_at=created_at,
        )
        session.add(trace)
        saved += 1
    try:
        await session.commit()
    except Exception as exc:
        await session.rollback()
        logger.debug("Trace batch commit conflict/error (likely duplicate): %s", exc)
        saved = 0
    return saved


async def flush_traces_once(consumer_name: str = "worker-1", count: Optional[int] = None) -> int:
    """Drain one batch from Redis Streams and store it in the database."""
    settings = get_settings()
    batch_size = count or settings.trace_worker_batch_size
    batch = await redis_client.xread_batch(
        stream_name=settings.trace_stream_name,
        group=settings.trace_consumer_group,
        consumer=consumer_name,
        count=batch_size,
        block_ms=150,
    )
    if not batch:
        return 0
    msg_ids = [item[0] for item in batch]
    events = [item[1] for item in batch]
    factory = get_session_factory()
    async with factory() as session:
        saved = await persist_trace_events(session, events)
    await redis_client.xack(settings.trace_stream_name, settings.trace_consumer_group, msg_ids)
    return saved
