"""Intelligent model router with cheapest, fastest, best_quality strategies,
A/B routing, exponential backoff retries, circuit breaking, and request-scoped chaos header.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from backend.config import get_settings
from backend.database.models import ProviderConfig, RoutingPolicy
from backend.providers.base import (
    NormalizedResponse,
    NormalizedStreamChunk,
    ProviderError,
)
from backend.providers.registry import provider_registry
from backend.routing.circuit_breaker import circuit_breaker


@dataclass
class RouteCandidate:
    provider: str
    model: str
    input_price_inr_per_1m: float
    output_price_inr_per_1m: float
    avg_latency_ms: float
    quality_score: float


@dataclass
class RoutingResult:
    response: NormalizedResponse
    selected_route: str
    selected_provider: str
    attempted_providers: List[str] = field(default_factory=list)
    fallback_occurred: bool = False
    provider_failure: Optional[str] = None
    cost_inr: float = 0.0
    upstream_total_ms: float = 0.0
    fallback_overhead_ms: float = 0.0
    retry_count: int = 0
    total_retry_delay_ms: float = 0.0
    timeout_count: int = 0
    attempt_details: List[Dict[str, Any]] = field(default_factory=list)


def calculate_cost_inr(
    input_tokens: int,
    output_tokens: int,
    input_price_per_1m: float,
    output_price_per_1m: float,
) -> float:
    return round(
        (input_tokens / 1_000_000.0) * input_price_per_1m
        + (output_tokens / 1_000_000.0) * output_price_per_1m,
        6,
    )


def parse_chaos_header(header_value: Optional[str]) -> Optional[str]:
    """Parse exact header format: X-Tomato-Chaos: fail-provider=<name>."""
    if not header_value:
        return None
    for part in header_value.split(","):
        item = part.strip()
        if item.lower().startswith("fail-provider="):
            name = item.split("=", 1)[1].strip().lower()
            return name or None
    return None


def select_candidates(
    providers: List[ProviderConfig],
    policy_name: str,
    requested_model: Optional[str] = None,
    policy: Optional[RoutingPolicy] = None,
) -> List[RouteCandidate]:
    """Order enabled providers based on routing strategy and optional requested model.

    Unknown model names (including 'auto') never fail with HTTP 400; instead they
    resolve cleanly using the team's active routing policy.
    """
    enabled = [p for p in providers if p.is_enabled and p.name in provider_registry.list_names()]
    if not enabled:
        return []

    strategy = (policy.strategy if policy else policy_name or "cheapest").lower()

    if strategy == "cheapest":
        ordered = sorted(
            enabled,
            key=lambda p: (p.input_price_inr_per_1m + p.output_price_inr_per_1m, p.priority),
        )
    elif strategy == "fastest":
        ordered = sorted(enabled, key=lambda p: (p.avg_latency_ms, p.priority))
    elif strategy == "best_quality":
        ordered = sorted(enabled, key=lambda p: (-p.quality_score, p.priority))
    else:
        ordered = sorted(enabled, key=lambda p: p.priority)

    # Apply explicit provider_order preference if configured on policy
    if policy and policy.provider_order and strategy not in ("cheapest", "fastest", "best_quality"):
        order_index = {name: i for i, name in enumerate(policy.provider_order)}
        ordered.sort(key=lambda p: order_index.get(p.name, 999))

    # Optional A/B routing split (bonus feature)
    if policy and policy.ab_test_enabled and policy.ab_secondary_provider:
        if random.random() < policy.ab_split_ratio:
            sec = [p for p in ordered if p.name == policy.ab_secondary_provider]
            if sec:
                ordered = sec + [p for p in ordered if p.name != policy.ab_secondary_provider]

    # If client explicitly asked for a known model on a specific provider, prioritize that provider.
    req = (requested_model or "").strip()
    if req and req.lower() != "auto":
        exact_provider_matches = [
            p for p in ordered if req in (p.available_models or []) or req == p.default_model
        ]
        if exact_provider_matches:
            ordered = exact_provider_matches + [p for p in ordered if p not in exact_provider_matches]

    candidates: List[RouteCandidate] = []
    for p in ordered:
        model_to_use = p.default_model
        if req and req.lower() != "auto" and req in (p.available_models or []):
            model_to_use = req
        candidates.append(
            RouteCandidate(
                provider=p.name,
                model=model_to_use,
                input_price_inr_per_1m=p.input_price_inr_per_1m,
                output_price_inr_per_1m=p.output_price_inr_per_1m,
                avg_latency_ms=p.avg_latency_ms,
                quality_score=p.quality_score,
            )
        )
    return candidates


async def execute_with_fallback(
    candidates: List[RouteCandidate],
    route_name: str,
    messages: List[Dict[str, Any]],
    temperature: float = 0.7,
    max_tokens: Optional[int] = None,
    tools: Optional[List[Dict[str, Any]]] = None,
    tool_choice: Optional[Any] = None,
    response_format: Optional[Dict[str, Any]] = None,
    chaos_fail_provider: Optional[str] = None,
) -> RoutingResult:
    """Execute completion with retries, exponential backoff, circuit breaking,
    request-scoped chaos simulation, and automatic fallback.
    """
    settings = get_settings()
    if not candidates:
        raise ProviderError("No healthy providers configured.", "gateway", 503, retryable=False)

    attempted: List[str] = []
    failures: List[str] = []
    attempt_details: List[Dict[str, Any]] = []
    fallback_occurred = False
    retry_count = 0
    total_retry_delay_ms = 0.0
    timeout_count = 0
    upstream_start = time.perf_counter()

    for idx, cand in enumerate(candidates):
        attempted.append(cand.provider)

        # Simulated upstream 503 failure for chaos testing — records failure in circuit breaker
        # and immediately falls back to the next healthy provider.
        if chaos_fail_provider and cand.provider.lower() == chaos_fail_provider.lower():
            chaos_err = f"{cand.provider}: simulated upstream 503 chaos failure"
            await circuit_breaker.record_failure(cand.provider, chaos_err)
            failures.append(chaos_err)
            attempt_details.append({"provider": cand.provider, "model": cand.model, "status": "chaos_503", "latency_ms": 0.0})
            fallback_occurred = True
            continue

        allowed = await circuit_breaker.allow_request(cand.provider)
        if not allowed:
            failures.append(f"{cand.provider}: circuit breaker OPEN")
            attempt_details.append({"provider": cand.provider, "model": cand.model, "status": "circuit_open", "latency_ms": 0.0})
            fallback_occurred = True
            continue

        adapter = provider_registry.get(cand.provider)
        last_exc: Optional[ProviderError] = None

        for attempt in range(settings.max_retries + 1):
            attempt_start = time.perf_counter()
            try:
                response = await adapter.chat_completion(
                    messages=messages,
                    model=cand.model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    tools=tools,
                    tool_choice=tool_choice,
                    response_format=response_format,
                    timeout=settings.provider_read_timeout_seconds,
                )
                att_ms = round((time.perf_counter() - attempt_start) * 1000, 2)
                upstream_total_ms = round((time.perf_counter() - upstream_start) * 1000, 2)
                fallback_overhead_ms = round(max(0.0, upstream_total_ms - att_ms), 2)
                attempt_details.append({"provider": cand.provider, "model": cand.model, "status": "success", "latency_ms": att_ms, "attempt": attempt + 1})
                await circuit_breaker.record_success(cand.provider, response.latency_ms)
                cost = calculate_cost_inr(
                    response.usage.prompt_tokens,
                    response.usage.completion_tokens,
                    cand.input_price_inr_per_1m,
                    cand.output_price_inr_per_1m,
                )
                return RoutingResult(
                    response=response,
                    selected_route=route_name,
                    selected_provider=cand.provider,
                    attempted_providers=attempted,
                    fallback_occurred=fallback_occurred or idx > 0,
                    provider_failure="; ".join(failures) if failures else None,
                    cost_inr=cost,
                    upstream_total_ms=upstream_total_ms,
                    fallback_overhead_ms=fallback_overhead_ms,
                    retry_count=retry_count,
                    total_retry_delay_ms=round(total_retry_delay_ms, 2),
                    timeout_count=timeout_count,
                    attempt_details=attempt_details,
                )
            except ProviderError as exc:
                att_ms = round((time.perf_counter() - attempt_start) * 1000, 2)
                if exc.status_code == 504:
                    timeout_count += 1
                attempt_details.append({"provider": cand.provider, "model": cand.model, "status": f"error_{exc.status_code}", "latency_ms": att_ms, "attempt": attempt + 1})
                last_exc = exc
                if not exc.retryable or attempt >= settings.max_retries:
                    break

                # Enforce bounded per-request retry time budget so fallback starts promptly
                elapsed_s = time.perf_counter() - upstream_start
                remaining_s = settings.max_request_retry_budget_seconds - elapsed_s
                if remaining_s <= 0:
                    break

                # Exponential backoff with jitter; honor Retry-After when within remaining budget
                base_delay = settings.retry_base_delay_seconds * (2 ** attempt)
                jitter = random.uniform(0.0, base_delay * settings.retry_jitter_ratio)
                delay = base_delay + jitter
                if exc.retry_after_seconds is not None:
                    # If Retry-After exceeds remaining budget, fail over immediately instead of stalling
                    if exc.retry_after_seconds > remaining_s and idx < len(candidates) - 1:
                        break
                    delay = min(max(delay, exc.retry_after_seconds), remaining_s)
                else:
                    delay = min(delay, remaining_s)

                retry_count += 1
                total_retry_delay_ms += delay * 1000.0
                await asyncio.sleep(delay)

        err_msg = last_exc.message if last_exc else "unknown error"
        await circuit_breaker.record_failure(cand.provider, err_msg)
        failures.append(f"{cand.provider}: {err_msg}")
        fallback_occurred = True

    raise ProviderError(
        f"All candidate providers failed. Details: {'; '.join(failures)}",
        "gateway",
        503,
        retryable=False,
    )


async def stream_with_fallback(
    candidates: List[RouteCandidate],
    messages: List[Dict[str, Any]],
    temperature: float = 0.7,
    max_tokens: Optional[int] = None,
    tools: Optional[List[Dict[str, Any]]] = None,
    tool_choice: Optional[Any] = None,
    chaos_fail_provider: Optional[str] = None,
) -> Tuple[RouteCandidate, List[str], bool, Optional[str], AsyncIterator[NormalizedStreamChunk]]:
    """Open a streaming iterator on the first healthy candidate with fallback before bytes flow."""
    settings = get_settings()
    attempted: List[str] = []
    failures: List[str] = []
    fallback_occurred = False

    for idx, cand in enumerate(candidates):
        attempted.append(cand.provider)
        if chaos_fail_provider and cand.provider.lower() == chaos_fail_provider.lower():
            chaos_err = f"{cand.provider}: simulated upstream 503 chaos failure"
            await circuit_breaker.record_failure(cand.provider, chaos_err)
            failures.append(chaos_err)
            fallback_occurred = True
            continue
        allowed = await circuit_breaker.allow_request(cand.provider)
        if not allowed:
            failures.append(f"{cand.provider}: circuit breaker OPEN")
            fallback_occurred = True
            continue

        adapter = provider_registry.get(cand.provider)
        try:
            gen = adapter.stream_chat_completion(
                messages=messages,
                model=cand.model,
                temperature=temperature,
                max_tokens=max_tokens,
                tools=tools,
                tool_choice=tool_choice,
                timeout=settings.provider_timeout_seconds,
            )
            first_chunk = await gen.__anext__()

            async def _chained() -> AsyncIterator[NormalizedStreamChunk]:
                yield first_chunk
                async for item in gen:
                    yield item

            return (
                cand,
                attempted,
                fallback_occurred or idx > 0,
                "; ".join(failures) if failures else None,
                _chained(),
            )
        except ProviderError as exc:
            await circuit_breaker.record_failure(cand.provider, exc.message)
            failures.append(f"{cand.provider}: {exc.message}")
            fallback_occurred = True
        except StopAsyncIteration:
            failures.append(f"{cand.provider}: empty stream")
            fallback_occurred = True

    raise ProviderError(
        f"All streaming providers failed. Details: {'; '.join(failures)}",
        "gateway",
        503,
        retryable=False,
    )
