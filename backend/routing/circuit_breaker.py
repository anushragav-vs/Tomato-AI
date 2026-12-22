"""Per-provider circuit breaker with CLOSED, OPEN, and HALF_OPEN states."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List

from backend.config import get_settings


class CircuitState(str, Enum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


@dataclass
class ProviderHealthState:
    provider: str
    state: CircuitState = CircuitState.CLOSED
    consecutive_failures: int = 0
    total_requests: int = 0
    total_failures: int = 0
    total_successes: int = 0
    last_failure_at: float = 0.0
    last_success_at: float = 0.0
    opened_at: float = 0.0
    half_open_probes_in_flight: int = 0
    last_error: str = ""
    latency_samples_ms: List[float] = field(default_factory=list)
    total_timeouts: int = 0
    transition_history: List[dict] = field(default_factory=list)

    def record_transition(self, new_state: CircuitState, reason: str) -> None:
        if self.state != new_state:
            self.transition_history.append(
                {
                    "from": self.state.value,
                    "to": new_state.value,
                    "reason": reason[:160],
                    "timestamp": time.time(),
                }
            )
            if len(self.transition_history) > 20:
                del self.transition_history[:-20]
            self.state = new_state

    @property
    def avg_latency_ms(self) -> float:
        if not self.latency_samples_ms:
            return 0.0
        return sum(self.latency_samples_ms) / len(self.latency_samples_ms)

    def to_dict(self) -> dict:
        return {
            "provider": self.provider,
            "state": self.state.value,
            "consecutive_failures": self.consecutive_failures,
            "total_requests": self.total_requests,
            "total_successes": self.total_successes,
            "total_failures": self.total_failures,
            "total_timeouts": self.total_timeouts,
            "avg_latency_ms": round(self.avg_latency_ms, 2),
            "last_error": self.last_error,
            "last_failure_at": self.last_failure_at or None,
            "last_success_at": self.last_success_at or None,
            "transition_history": list(self.transition_history[-10:]),
        }


class CircuitBreakerManager:
    def __init__(self) -> None:
        self._states: Dict[str, ProviderHealthState] = {}
        self._lock = asyncio.Lock()

    def _get_or_create(self, provider: str) -> ProviderHealthState:
        if provider not in self._states:
            self._states[provider] = ProviderHealthState(provider=provider)
        return self._states[provider]

    async def allow_request(self, provider: str) -> bool:
        """Return True if the provider circuit permits a request right now."""
        settings = get_settings()
        async with self._lock:
            st = self._get_or_create(provider)
            now = time.time()
            if st.state == CircuitState.CLOSED:
                return True
            if st.state == CircuitState.OPEN:
                if (now - st.opened_at) >= settings.circuit_breaker_recovery_seconds:
                    st.record_transition(CircuitState.HALF_OPEN, "recovery_window_elapsed")
                    st.half_open_probes_in_flight = 1
                    return True
                return False
            # HALF_OPEN: allow only configured probe count
            if st.half_open_probes_in_flight < settings.circuit_breaker_half_open_probes:
                st.half_open_probes_in_flight += 1
                return True
            return False

    async def record_success(self, provider: str, latency_ms: float) -> None:
        async with self._lock:
            st = self._get_or_create(provider)
            st.total_requests += 1
            st.total_successes += 1
            st.consecutive_failures = 0
            st.half_open_probes_in_flight = 0
            st.last_success_at = time.time()
            st.last_error = ""
            st.record_transition(CircuitState.CLOSED, "probe_or_request_succeeded")
            st.latency_samples_ms.append(latency_ms)
            if len(st.latency_samples_ms) > 50:
                del st.latency_samples_ms[:-50]

    async def record_failure(self, provider: str, error_msg: str) -> None:
        settings = get_settings()
        async with self._lock:
            st = self._get_or_create(provider)
            st.total_requests += 1
            st.total_failures += 1
            st.consecutive_failures += 1
            st.last_failure_at = time.time()
            st.last_error = error_msg[:240]
            if "timed out" in error_msg.lower() or "504" in error_msg:
                st.total_timeouts += 1
            if st.state == CircuitState.HALF_OPEN:
                st.record_transition(CircuitState.OPEN, f"half_open_probe_failed: {error_msg[:80]}")
                st.opened_at = time.time()
                st.half_open_probes_in_flight = 0
            elif st.consecutive_failures >= settings.circuit_breaker_failure_threshold:
                st.record_transition(CircuitState.OPEN, f"failure_threshold_reached: {error_msg[:80]}")
                st.opened_at = time.time()

    async def get_status(self, provider: str) -> dict:
        async with self._lock:
            return self._get_or_create(provider).to_dict()

    async def get_all_statuses(self, providers: List[str]) -> List[dict]:
        async with self._lock:
            return [self._get_or_create(p).to_dict() for p in providers]

    async def reset(self, provider: str) -> None:
        async with self._lock:
            self._states[provider] = ProviderHealthState(provider=provider)


circuit_breaker = CircuitBreakerManager()
