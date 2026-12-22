"""Gateway Data Plane service orchestrating auth, rate limits, budgets,
guardrails, semantic cache, routing, schema repair, usage accounting, and async tracing.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, status
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.cache.config_cache import config_cache
from backend.cache.semantic_cache import (
    build_partition_key,
    extract_query_and_system,
    is_cache_eligible,
    lookup_cache,
    store_cache,
)
from backend.config import get_settings
from backend.database.models import (
    APIKey,
    BudgetRecord,
    ProviderConfig,
    RoutingPolicy,
    Team,
    UsageRecord,
)
from backend.middleware.guardrails import (
    check_blocked_topics,
    extract_json_schema,
    redact_messages,
    redact_text,
    validate_json_output,
)
from backend.providers.base import ProviderError, estimate_messages_tokens
from backend.redis_client import redis_client
from backend.routing.router import (
    calculate_cost_inr,
    execute_with_fallback,
    parse_chaos_header,
    select_candidates,
    stream_with_fallback,
)
from backend.tracing.pipeline import enqueue_trace


async def _get_or_create_budget(db: AsyncSession, team: Team) -> BudgetRecord:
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
    return record


async def _record_usage_and_reconcile(
    db: AsyncSession,
    team: Team,
    api_key: APIKey,
    request_id: str,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cost_inr: float,
    est_tokens_reserved: int,
    est_inr_reserved: float,
    is_estimated: bool,
) -> None:
    total_tokens = input_tokens + output_tokens
    await redis_client.adjust_budget_delta(
        team.id,
        total_tokens - est_tokens_reserved,
        cost_inr - est_inr_reserved,
    )
    record = await _get_or_create_budget(db, team)
    record.tokens_used += total_tokens
    record.inr_spent = round(record.inr_spent + cost_inr, 6)
    db.add(
        UsageRecord(
            team_id=team.id,
            api_key_id=api_key.id,
            request_id=request_id,
            provider=provider,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            cost_inr=cost_inr,
            is_estimated_usage=is_estimated,
        )
    )
    await db.commit()


async def handle_chat_completion(
    body: Dict[str, Any],
    api_key: APIKey,
    team: Team,
    db: AsyncSession,
    chaos_header: Optional[str] = None,
    prompt_version_header: Optional[str] = None,
) -> Any:
    req_start = time.perf_counter()
    request_id = f"req_{uuid.uuid4().hex[:16]}"
    settings = get_settings()
    timings: Dict[str, float] = {}

    messages: List[Dict[str, Any]] = body.get("messages") or []
    if not isinstance(messages, list) or not messages:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": {"message": "'messages' must be a non-empty list.", "type": "invalid_request_error"}},
        )

    requested_model = str(body.get("model") or "auto")
    temperature = float(body.get("temperature", 0.7))
    max_tokens = body.get("max_tokens")
    stream = bool(body.get("stream", False))
    tools = body.get("tools")
    tool_choice = body.get("tool_choice")
    response_format = body.get("response_format")
    prompt_version = prompt_version_header or str(body.get("prompt_version") or "default")
    chaos_fail_provider = parse_chaos_header(chaos_header)

    # 1. Rate limiting (per API key, Redis-backed)
    t_stage = time.perf_counter()
    effective_rpm = api_key.rpm_limit or team.rpm_limit
    allowed, current_rpm, retry_after = await redis_client.check_rate_limit(api_key.id, effective_rpm)
    timings["redis_rpm_ms"] = round((time.perf_counter() - t_stage) * 1000, 2)
    if not allowed:
        await enqueue_trace(
            {
                "request_id": request_id,
                "team_id": team.id,
                "team_name": team.name,
                "selected_route": team.routing_policy,
                "selected_provider": "gateway",
                "model": requested_model,
                "latency_ms": round((time.perf_counter() - req_start) * 1000, 2),
                "gateway_overhead_ms": round((time.perf_counter() - req_start) * 1000, 2),
                "status_code": 429,
                "status": "rate_limited",
                "error_message": f"RPM limit ({effective_rpm}) exceeded",
                "is_streaming": stream,
            }
        )
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": str(retry_after), "X-Tomato-Request-Id": request_id},
            content={
                "error": {
                    "message": f"Rate limit exceeded ({current_rpm}/{effective_rpm} RPM). Retry after {retry_after}s.",
                    "type": "rate_limit_error",
                    "code": "rpm_limit_exceeded",
                }
            },
        )

    # 2. Guardrails — Blocked topics check
    blocked_hit = check_blocked_topics(messages, team.blocked_topics or [])
    if blocked_hit:
        await enqueue_trace(
            {
                "request_id": request_id,
                "team_id": team.id,
                "team_name": team.name,
                "selected_route": team.routing_policy,
                "selected_provider": "guardrails",
                "model": requested_model,
                "latency_ms": round((time.perf_counter() - req_start) * 1000, 2),
                "gateway_overhead_ms": round((time.perf_counter() - req_start) * 1000, 2),
                "blocked_topic": blocked_hit,
                "status_code": 403,
                "status": "blocked",
                "error_message": f"Request blocked by team policy topic: {blocked_hit}",
                "is_streaming": stream,
            }
        )
        return JSONResponse(
            status_code=403,
            headers={"X-Tomato-Request-Id": request_id},
            content={
                "error": {
                    "message": f"Request violates team content policy (blocked topic: '{blocked_hit}').",
                    "type": "policy_violation",
                    "code": "blocked_topic",
                    "topic": blocked_hit,
                }
            },
        )

    # 3. Guardrails — PII Detection & Redaction (before provider, logs, or cache)
    t_stage = time.perf_counter()
    redacted_messages, pii_redacted, redacted_entities = redact_messages(messages)
    timings["guardrails_ms"] = round((time.perf_counter() - t_stage) * 1000, 2)

    # 4. Atomic Budget Check (per team, Redis-backed; limits cached briefly, balances always authoritative in Redis)
    t_stage = time.perf_counter()
    token_limit, inr_limit = await config_cache.get_budget_limits(db, team)
    est_tokens = estimate_messages_tokens(redacted_messages)
    est_inr = calculate_cost_inr(est_tokens, 0, settings.gemini_input_price, settings.gemini_output_price)
    b_ok, b_reason, cur_tokens, cur_inr = await redis_client.check_and_reserve_budget(
        team.id,
        est_tokens,
        est_inr,
        token_limit,
        inr_limit,
    )
    timings["budget_ms"] = round((time.perf_counter() - t_stage) * 1000, 2)
    if not b_ok:
        await enqueue_trace(
            {
                "request_id": request_id,
                "team_id": team.id,
                "team_name": team.name,
                "selected_route": team.routing_policy,
                "selected_provider": "budget",
                "model": requested_model,
                "pii_redacted": pii_redacted,
                "redacted_entity_types": redacted_entities,
                "status_code": 429,
                "status": "budget_exceeded",
                "error_message": b_reason,
                "latency_ms": round((time.perf_counter() - req_start) * 1000, 2),
                "gateway_overhead_ms": round((time.perf_counter() - req_start) * 1000, 2),
            }
        )
        return JSONResponse(
            status_code=429,
            headers={"X-Tomato-Request-Id": request_id},
            content={
                "error": {
                    "message": f"Team budget exceeded ({b_reason}). Tokens used: {cur_tokens}, INR spent: {cur_inr:.4f}.",
                    "type": "budget_error",
                    "code": b_reason,
                }
            },
        )

    # 5. Load Providers & Team Routing Policy (served from short-TTL hot-path cache)
    t_stage = time.perf_counter()
    providers = await config_cache.get_providers(db)
    policy = await config_cache.get_policy(db, team.routing_policy)
    candidates = select_candidates(providers, team.routing_policy, requested_model, policy)
    timings["routing_db_ms"] = round((time.perf_counter() - t_stage) * 1000, 2)

    # 6. Semantic Cache lookup (only when safe)
    t_stage = time.perf_counter()
    query_text, system_prompt = extract_query_and_system(redacted_messages)
    partition_key = build_partition_key(
        team.id, prompt_version, team.routing_policy, system_prompt, tools, response_format
    )
    cache_ok, _ = is_cache_eligible(temperature, tools, pii_redacted, redacted_messages, stream)
    if cache_ok:
        cached = await lookup_cache(db, team.id, partition_key, query_text)
        timings["cache_lookup_ms"] = round((time.perf_counter() - t_stage) * 1000, 2)
        if cached:
            entry, similarity = cached
            await redis_client.adjust_budget_delta(team.id, -est_tokens, -est_inr)
            await db.commit()
            total_ms = round((time.perf_counter() - req_start) * 1000, 2)
            await enqueue_trace(
                {
                    "request_id": request_id,
                    "team_id": team.id,
                    "team_name": team.name,
                    "selected_route": team.routing_policy,
                    "selected_provider": entry.provider,
                    "model": entry.model,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "total_tokens": 0,
                    "cost_inr": 0.0,
                    "latency_ms": total_ms,
                    "gateway_overhead_ms": total_ms,
                    "cache_hit": True,
                    "pii_redacted": pii_redacted,
                    "redacted_entity_types": redacted_entities,
                    "prompt_version": prompt_version,
                    "status_code": 200,
                    "status": "success",
                    "metadata_json": {"cache_similarity": similarity},
                }
            )
            return JSONResponse(
                content=entry.response_payload,
                headers={
                    "X-Tomato-Request-Id": request_id,
                    "X-Tomato-Cache": "HIT",
                    "X-Tomato-Cache-Similarity": str(similarity),
                    "X-Tomato-Provider": entry.provider,
                    "X-Tomato-Route": team.routing_policy,
                },
            )

    # 7. Streaming Path (real provider SSE streaming)
    if stream:
        t_upstream_stream = time.perf_counter()
        try:
            cand, attempted, fallback_occurred, failure_msg, chunk_gen = await stream_with_fallback(
                candidates=candidates,
                messages=redacted_messages,
                temperature=temperature,
                max_tokens=max_tokens,
                tools=tools,
                tool_choice=tool_choice,
                chaos_fail_provider=chaos_fail_provider,
            )
            timings["upstream_setup_ms"] = round((time.perf_counter() - t_upstream_stream) * 1000, 2)
        except ProviderError as exc:
            await redis_client.adjust_budget_delta(team.id, -est_tokens, -est_inr)
            await enqueue_trace(
                {
                    "request_id": request_id,
                    "team_id": team.id,
                    "team_name": team.name,
                    "selected_route": team.routing_policy,
                    "selected_provider": "none",
                    "model": requested_model,
                    "attempted_providers": [c.provider for c in candidates],
                    "fallback_occurred": True,
                    "provider_failure": exc.message,
                    "pii_redacted": pii_redacted,
                    "redacted_entity_types": redacted_entities,
                    "is_streaming": True,
                    "status_code": exc.status_code,
                    "status": "error",
                    "error_message": exc.message,
                    "latency_ms": round((time.perf_counter() - req_start) * 1000, 2),
                    "gateway_overhead_ms": round((time.perf_counter() - req_start) * 1000, 2),
                }
            )
            return JSONResponse(
                status_code=exc.status_code,
                content={"error": {"message": exc.message, "type": "provider_error"}},
            )

        total_before_stream_ms = (time.perf_counter() - req_start) * 1000
        setup_ms = max(0.0, total_before_stream_ms - timings.get("upstream_setup_ms", 0.0))
        timings["gateway_overhead_ms"] = round(setup_ms, 2)

        async def _sse_event_stream() -> AsyncIterator[str]:
            out_tokens = 0
            in_tokens = est_tokens
            is_mock = False
            is_est = True
            try:
                async for chunk in chunk_gen:
                    if chunk.is_mock:
                        is_mock = True
                    if chunk.delta_content:
                        red = redact_text(chunk.delta_content)
                        chunk.delta_content = red.text
                    if chunk.usage:
                        in_tokens = chunk.usage.prompt_tokens
                        out_tokens = chunk.usage.completion_tokens
                        is_est = chunk.usage.is_estimated
                    yield f"data: {json.dumps(chunk.to_openai_sse_dict())}\n\n"
                yield "data: [DONE]\n\n"
            finally:
                total_ms = round((time.perf_counter() - req_start) * 1000, 2)
                cost = calculate_cost_inr(
                    in_tokens, out_tokens, cand.input_price_inr_per_1m, cand.output_price_inr_per_1m
                )
                await enqueue_trace(
                    {
                        "request_id": request_id,
                        "team_id": team.id,
                        "team_name": team.name,
                        "selected_route": team.routing_policy,
                        "selected_provider": cand.provider,
                        "model": cand.model,
                        "input_tokens": in_tokens,
                        "output_tokens": out_tokens,
                        "total_tokens": in_tokens + out_tokens,
                        "cost_inr": cost,
                        "latency_ms": total_ms,
                        "gateway_overhead_ms": round(setup_ms, 2),
                        "cache_hit": False,
                        "fallback_occurred": fallback_occurred,
                        "provider_failure": failure_msg,
                        "attempted_providers": attempted,
                        "pii_redacted": pii_redacted,
                        "redacted_entity_types": redacted_entities,
                        "is_mock": is_mock,
                        "is_streaming": True,
                        "prompt_version": prompt_version,
                        "status_code": 200,
                        "status": "success",
                    }
                )
                await _record_usage_and_reconcile(
                    db, team, api_key, request_id, cand.provider, cand.model,
                    in_tokens, out_tokens, cost, est_tokens, est_inr, is_est
                )

        return StreamingResponse(
            _sse_event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Tomato-Request-Id": request_id,
                "X-Tomato-Provider": cand.provider,
                "X-Tomato-Route": team.routing_policy,
                "X-Tomato-Fallback": str(fallback_occurred).lower(),
                "X-Tomato-Cache": "MISS",
                "X-Tomato-Gateway-Overhead-Ms": str(round(setup_ms, 2)),
                "X-Tomato-Upstream-Setup-Ms": str(round(timings.get("upstream_setup_ms", 0.0), 2)),
            },
        )

    # 8. Non-Streaming Path
    try:
        routing_res = await execute_with_fallback(
            candidates=candidates,
            route_name=team.routing_policy,
            messages=redacted_messages,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
            tool_choice=tool_choice,
            response_format=response_format,
            chaos_fail_provider=chaos_fail_provider,
        )
    except ProviderError as exc:
        await redis_client.adjust_budget_delta(team.id, -est_tokens, -est_inr)
        await enqueue_trace(
            {
                "request_id": request_id,
                "team_id": team.id,
                "team_name": team.name,
                "selected_route": team.routing_policy,
                "selected_provider": "none",
                "model": requested_model,
                "attempted_providers": [c.provider for c in candidates],
                "fallback_occurred": True,
                "provider_failure": exc.message,
                "pii_redacted": pii_redacted,
                "redacted_entity_types": redacted_entities,
                "status_code": exc.status_code,
                "status": "error",
                "error_message": exc.message,
                "latency_ms": round((time.perf_counter() - req_start) * 1000, 2),
                "gateway_overhead_ms": round((time.perf_counter() - req_start) * 1000, 2),
            }
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"message": exc.message, "type": "provider_error"}},
        )

    resp = routing_res.response
    # Redact any PII echoed in response content
    if resp.content:
        out_red = redact_text(resp.content)
        resp.content = out_red.text
        if out_red.redacted:
            pii_redacted = True
            for et in out_red.entity_types:
                if et not in redacted_entities:
                    redacted_entities.append(et)

    # 9. Optional JSON-Schema Validation with bounded single repair attempt
    schema = extract_json_schema(response_format)
    if schema is not None:
        valid, err_msg, _ = validate_json_output(resp.content, schema)
        if not valid:
            repair_messages = redacted_messages + [
                {"role": "assistant", "content": resp.content or ""},
                {
                    "role": "user",
                    "content": (
                        f"Your previous JSON did not satisfy the required schema ({err_msg}). "
                        f"Return ONLY valid JSON matching: {json.dumps(schema)}"
                    ),
                },
            ]
            try:
                repaired_res = await execute_with_fallback(
                    candidates=candidates,
                    route_name=team.routing_policy,
                    messages=repair_messages,
                    temperature=0.0,
                    max_tokens=max_tokens,
                    response_format=response_format,
                    chaos_fail_provider=chaos_fail_provider,
                )
            except ProviderError as exc:
                await redis_client.adjust_budget_delta(team.id, -est_tokens, -est_inr)
                return JSONResponse(
                    status_code=exc.status_code,
                    content={
                        "error": {
                            "message": f"JSON schema repair attempt failed: {exc.message}",
                            "type": "provider_error",
                        }
                    },
                )
            r_valid, r_err, _ = validate_json_output(repaired_res.response.content, schema)
            if r_valid:
                resp.content = repaired_res.response.content
                resp.usage.prompt_tokens += repaired_res.response.usage.prompt_tokens
                resp.usage.completion_tokens += repaired_res.response.usage.completion_tokens
                resp.usage.total_tokens = resp.usage.prompt_tokens + resp.usage.completion_tokens
                routing_res.cost_inr = round(routing_res.cost_inr + repaired_res.cost_inr, 6)
            else:
                await redis_client.adjust_budget_delta(team.id, -est_tokens, -est_inr)
                return JSONResponse(
                    status_code=422,
                    content={
                        "error": {
                            "message": f"JSON schema validation failed after 1 repair attempt: {r_err}",
                            "type": "schema_validation_error",
                        }
                    },
                )

    payload = resp.to_openai_dict()

    t_resp_proc = time.perf_counter()
    # Store safe responses in semantic cache
    if cache_ok and not resp.tool_calls and resp.content:
        await store_cache(
            db=db,
            team_id=team.id,
            partition_key=partition_key,
            prompt_version=prompt_version,
            routing_policy=team.routing_policy,
            query_text_redacted=query_text,
            response_payload=payload,
            provider=routing_res.selected_provider,
            model=resp.model,
        )

    await _record_usage_and_reconcile(
        db=db,
        team=team,
        api_key=api_key,
        request_id=request_id,
        provider=routing_res.selected_provider,
        model=resp.model,
        input_tokens=resp.usage.prompt_tokens,
        output_tokens=resp.usage.completion_tokens,
        cost_inr=routing_res.cost_inr,
        est_tokens_reserved=est_tokens,
        est_inr_reserved=est_inr,
        is_estimated=resp.usage.is_estimated,
    )
    timings["response_processing_ms"] = round((time.perf_counter() - t_resp_proc) * 1000, 2)

    total_ms = round((time.perf_counter() - req_start) * 1000, 2)
    upstream_total_ms = routing_res.upstream_total_ms or resp.latency_ms
    # True gateway overhead excludes ALL upstream provider time (including failed fallback attempts & backoff).
    overhead_ms = round(max(0.0, total_ms - upstream_total_ms), 2)
    timings["upstream_total_ms"] = round(upstream_total_ms, 2)
    timings["provider_success_ms"] = round(resp.latency_ms, 2)
    timings["fallback_overhead_ms"] = round(routing_res.fallback_overhead_ms, 2)
    timings["retry_count"] = routing_res.retry_count
    timings["retry_delay_ms"] = routing_res.total_retry_delay_ms
    timings["timeout_count"] = routing_res.timeout_count
    timings["gateway_overhead_ms"] = overhead_ms
    timings["total_ms"] = total_ms

    await enqueue_trace(
        {
            "request_id": request_id,
            "team_id": team.id,
            "team_name": team.name,
            "selected_route": routing_res.selected_route,
            "selected_provider": routing_res.selected_provider,
            "model": resp.model,
            "input_tokens": resp.usage.prompt_tokens,
            "output_tokens": resp.usage.completion_tokens,
            "total_tokens": resp.usage.total_tokens,
            "cost_inr": routing_res.cost_inr,
            "latency_ms": total_ms,
            "gateway_overhead_ms": overhead_ms,
            "cache_hit": False,
            "fallback_occurred": routing_res.fallback_occurred,
            "provider_failure": routing_res.provider_failure,
            "attempted_providers": routing_res.attempted_providers,
            "pii_redacted": pii_redacted,
            "redacted_entity_types": redacted_entities,
            "is_mock": resp.is_mock,
            "is_streaming": False,
            "prompt_version": prompt_version,
            "status_code": 200,
            "status": "success",
            "metadata_json": {
                "timings": timings,
                "attempts": routing_res.attempt_details,
            },
        }
    )

    return JSONResponse(
        content=payload,
        headers={
            "X-Tomato-Request-Id": request_id,
            "X-Tomato-Provider": routing_res.selected_provider,
            "X-Tomato-Route": routing_res.selected_route,
            "X-Tomato-Fallback": str(routing_res.fallback_occurred).lower(),
            "X-Tomato-Cache": "MISS",
            "X-Tomato-Mock": str(resp.is_mock).lower(),
            "X-Tomato-Gateway-Overhead-Ms": str(overhead_ms),
            "X-Tomato-Provider-Latency-Ms": str(round(resp.latency_ms, 2)),
            "X-Tomato-Upstream-Total-Ms": str(round(upstream_total_ms, 2)),
            "X-Tomato-Fallback-Ms": str(round(routing_res.fallback_overhead_ms, 2)),
        },
    )
