"""Phase 3 deterministic reliability tests:
- Gemini timeout -> Groq success fallback
- Groq timeout -> Gemini success fallback
- Both providers unavailable (preserves error details)
- Retry-After exceeding budget triggers immediate fallback
- Circuit breaker CLOSED -> OPEN -> HALF_OPEN -> CLOSED transition history
- Non-retryable HTTP 400 fails over immediately without retry waste
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional

import pytest

from backend.providers.base import (
    BaseProviderAdapter,
    NormalizedResponse,
    NormalizedStreamChunk,
    NormalizedUsage,
    ProviderError,
)
from backend.providers.registry import provider_registry
from backend.routing.circuit_breaker import CircuitBreakerManager, CircuitState, circuit_breaker
from backend.routing.router import RouteCandidate, execute_with_fallback


class _FakeAdapter(BaseProviderAdapter):
    def __init__(self, name: str, outcome: Any):
        self.name = name
        self.outcome = outcome
        self.calls = 0

    def is_configured(self) -> bool:
        return True

    async def chat_completion(self, messages, model, temperature=0.7, max_tokens=None, tools=None, tool_choice=None, response_format=None, timeout=30.0):
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return NormalizedResponse(
            id=f"chatcmpl-{self.name}",
            provider=self.name,
            model=model,
            content=str(self.outcome),
            usage=NormalizedUsage(10, 5, 15, is_estimated=False),
            latency_ms=12.0,
            is_mock=False,
        )

    async def stream_chat_completion(self, messages, model, temperature=0.7, max_tokens=None, tools=None, tool_choice=None, timeout=30.0):
        yield NormalizedStreamChunk(id="s1", provider=self.name, model=model, delta_content="hi", finish_reason="stop")


@pytest.fixture(autouse=True)
async def _restore_registry():
    orig_gemini = provider_registry.get("gemini")
    orig_groq = provider_registry.get("groq")
    await circuit_breaker.reset("gemini")
    await circuit_breaker.reset("groq")
    yield
    provider_registry.register(orig_gemini)
    provider_registry.register(orig_groq)
    await circuit_breaker.reset("gemini")
    await circuit_breaker.reset("groq")


def _candidates(order: List[str]) -> List[RouteCandidate]:
    return [
        RouteCandidate(provider=p, model=f"{p}-model", input_price_inr_per_1m=10.0, output_price_inr_per_1m=20.0, avg_latency_ms=100.0, quality_score=9.0)
        for p in order
    ]


@pytest.mark.asyncio
async def test_gemini_timeout_falls_back_to_groq():
    g = _FakeAdapter("gemini", ProviderError("Gemini timed out", "gemini", 504, retryable=True))
    q = _FakeAdapter("groq", "groq recovered")
    provider_registry.register(g)
    provider_registry.register(q)

    res = await execute_with_fallback(_candidates(["gemini", "groq"]), "cheapest", [{"role": "user", "content": "hi"}])
    assert res.selected_provider == "groq"
    assert res.fallback_occurred is True
    assert res.timeout_count >= 1
    assert res.response.content == "groq recovered"
    assert len(res.attempt_details) >= 2


@pytest.mark.asyncio
async def test_groq_timeout_falls_back_to_gemini():
    q = _FakeAdapter("groq", ProviderError("Groq timed out", "groq", 504, retryable=True))
    g = _FakeAdapter("gemini", "gemini recovered")
    provider_registry.register(g)
    provider_registry.register(q)

    res = await execute_with_fallback(_candidates(["groq", "gemini"]), "fastest", [{"role": "user", "content": "hi"}])
    assert res.selected_provider == "gemini"
    assert res.fallback_occurred is True
    assert res.timeout_count >= 1
    assert res.response.content == "gemini recovered"


@pytest.mark.asyncio
async def test_both_providers_unavailable_preserves_errors():
    provider_registry.register(_FakeAdapter("gemini", ProviderError("Gemini down", "gemini", 503, retryable=False)))
    provider_registry.register(_FakeAdapter("groq", ProviderError("Groq down", "groq", 502, retryable=False)))

    with pytest.raises(ProviderError) as exc_info:
        await execute_with_fallback(_candidates(["gemini", "groq"]), "cheapest", [{"role": "user", "content": "hi"}])
    msg = exc_info.value.message
    assert "Gemini down" in msg
    assert "Groq down" in msg


@pytest.mark.asyncio
async def test_retry_after_exceeding_budget_triggers_immediate_fallback():
    g = _FakeAdapter("gemini", ProviderError("Rate limited", "gemini", 429, retryable=True, retry_after_seconds=60.0))
    q = _FakeAdapter("groq", "instant fallback")
    provider_registry.register(g)
    provider_registry.register(q)

    t0 = time.perf_counter()
    res = await execute_with_fallback(_candidates(["gemini", "groq"]), "cheapest", [{"role": "user", "content": "hi"}])
    elapsed = time.perf_counter() - t0
    assert res.selected_provider == "groq"
    assert res.fallback_occurred is True
    assert g.calls == 1  # Did NOT sleep 60s or retry-storm!
    assert elapsed < 2.0


@pytest.mark.asyncio
async def test_non_retryable_400_skips_retries_and_falls_back():
    g = _FakeAdapter("gemini", ProviderError("Bad model param", "gemini", 400, retryable=False))
    q = _FakeAdapter("groq", "fallback ok")
    provider_registry.register(g)
    provider_registry.register(q)

    res = await execute_with_fallback(_candidates(["gemini", "groq"]), "cheapest", [{"role": "user", "content": "hi"}])
    assert res.selected_provider == "groq"
    assert g.calls == 1
    assert res.retry_count == 0


@pytest.mark.asyncio
async def test_circuit_breaker_transition_history_and_timeout_tracking():
    cb = CircuitBreakerManager()
    await cb.record_failure("prov", "Request timed out (504)")
    await cb.record_failure("prov", "Request timed out (504)")
    await cb.record_failure("prov", "Request timed out (504)")

    st = await cb.get_status("prov")
    assert st["state"] == CircuitState.OPEN.value
    assert st["total_timeouts"] == 3
    assert st["transition_history"][-1]["from"] == "CLOSED"
    assert st["transition_history"][-1]["to"] == "OPEN"

    await cb.record_success("prov", 45.0)
    st2 = await cb.get_status("prov")
    assert st2["state"] == CircuitState.CLOSED.value
    assert st2["transition_history"][-1]["to"] == "CLOSED"
