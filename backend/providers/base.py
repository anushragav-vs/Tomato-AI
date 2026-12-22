"""Normalized provider adapter interface for Tomato AI Platform."""

from __future__ import annotations

import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


class ProviderError(Exception):
    """Normalized exception raised by LLM provider adapters."""

    def __init__(
        self,
        message: str,
        provider: str,
        status_code: int = 502,
        retryable: bool = True,
        retry_after_seconds: Optional[float] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.status_code = status_code
        self.retryable = retryable
        self.retry_after_seconds = retry_after_seconds


@dataclass
class NormalizedUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    is_estimated: bool = False

    def to_dict(self) -> Dict[str, int]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
        }


@dataclass
class NormalizedToolCall:
    id: str
    name: str
    arguments: str  # JSON string

    def to_openai_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "type": "function",
            "function": {
                "name": self.name,
                "arguments": self.arguments,
            },
        }


@dataclass
class NormalizedResponse:
    id: str
    provider: str
    model: str
    content: Optional[str] = None
    tool_calls: List[NormalizedToolCall] = field(default_factory=list)
    finish_reason: str = "stop"
    usage: NormalizedUsage = field(default_factory=NormalizedUsage)
    latency_ms: float = 0.0
    is_mock: bool = False
    created: int = field(default_factory=lambda: int(time.time()))

    def to_openai_dict(self) -> Dict[str, Any]:
        message: Dict[str, Any] = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            message["tool_calls"] = [tc.to_openai_dict() for tc in self.tool_calls]
            if self.finish_reason == "stop":
                self.finish_reason = "tool_calls"
        return {
            "id": self.id or f"chatcmpl-{uuid.uuid4().hex[:20]}",
            "object": "chat.completion",
            "created": self.created,
            "model": self.model,
            "choices": [
                {
                    "index": 0,
                    "message": message,
                    "finish_reason": self.finish_reason,
                }
            ],
            "usage": self.usage.to_dict(),
        }


@dataclass
class NormalizedStreamChunk:
    id: str
    provider: str
    model: str
    delta_content: Optional[str] = None
    delta_tool_calls: Optional[List[Dict[str, Any]]] = None
    finish_reason: Optional[str] = None
    usage: Optional[NormalizedUsage] = None
    is_mock: bool = False
    created: int = field(default_factory=lambda: int(time.time()))

    def to_openai_sse_dict(self) -> Dict[str, Any]:
        delta: Dict[str, Any] = {}
        if self.delta_content is not None:
            delta["content"] = self.delta_content
        if self.delta_tool_calls:
            delta["tool_calls"] = self.delta_tool_calls
        payload: Dict[str, Any] = {
            "id": self.id,
            "object": "chat.completion.chunk",
            "created": self.created,
            "model": self.model,
            "choices": [
                {
                    "index": 0,
                    "delta": delta,
                    "finish_reason": self.finish_reason,
                }
            ],
        }
        if self.usage is not None:
            payload["usage"] = self.usage.to_dict()
        return payload


def estimate_tokens_from_text(text: str) -> int:
    """Documented rough token estimation fallback (~4 characters per token)."""
    if not text:
        return 0
    return max(1, len(text) // 4)


def estimate_messages_tokens(messages: List[Dict[str, Any]]) -> int:
    total = 0
    for m in messages:
        content = m.get("content") or ""
        if isinstance(content, list):
            content = " ".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
        total += estimate_tokens_from_text(str(content)) + 4
    return max(1, total)


def build_mock_content(messages: List[Dict[str, Any]], provider: str, tools: Optional[List[Dict[str, Any]]] = None) -> tuple[str, List[NormalizedToolCall]]:
    """Safe, clearly labeled mock response used ONLY when no provider API key is configured."""
    last_user = ""
    for msg in reversed(messages):
        if msg.get("role") == "user":
            last_user = str(msg.get("content") or "")
            break

    lower = last_user.lower()
    # Provide helpful structured tool-call support for the Refund Agent in mock mode.
    if tools:
        tool_names = {t.get("function", {}).get("name") for t in tools if isinstance(t, dict)}
        already_called = {m.get("name") for m in messages if m.get("role") == "tool"}
        import re
        order_match = re.search(r"ORD-\d+", last_user, re.IGNORECASE)
        if not order_match:
            for m in reversed(messages):
                om = re.search(r"ORD-\d+", str(m.get("content") or ""), re.IGNORECASE)
                if om:
                    order_match = om
                    break
        order_id = order_match.group(0).upper() if order_match else "ORD-1001"

        if "get_order" in tool_names and "get_order" not in already_called:
            import json
            return "", [NormalizedToolCall(id=f"call_{uuid.uuid4().hex[:8]}", name="get_order", arguments=json.dumps({"order_id": order_id}))]
        if "check_eligibility" in tool_names and "check_eligibility" not in already_called:
            import json
            return "", [NormalizedToolCall(id=f"call_{uuid.uuid4().hex[:8]}", name="check_eligibility", arguments=json.dumps({"order_id": order_id}))]
        if (
            "issue_refund" in tool_names
            and "issue_refund" not in already_called
            and any(w in lower for w in ("confirm", "yes, issue", "go ahead", "approve refund", "proceed"))
        ):
            import json
            return "", [NormalizedToolCall(id=f"call_{uuid.uuid4().hex[:8]}", name="issue_refund", arguments=json.dumps({"order_id": order_id, "reason": "Confirmed by customer in chat"}))]

    if "json" in lower or "schema" in lower:
        return '{"status": "ok", "summary": "Mock mode response", "eligible": true}', []

    if "not eligible" in lower or "changed my mind" in lower or "5 days" in lower:
        return (
            f"[Mock {provider}] Based on Tomato refund policy, this order is not eligible for a refund "
            "because the request is outside the allowed 48-hour policy window."
        ), []

    if any(k in lower for k in ("missing", "wrong", "refund", "cold", "biryani")):
        return (
            f"[Mock {provider}] Your order appears eligible for a refund under Tomato's resolution policy. "
            "Please confirm if you would like me to proceed and issue the simulated refund for this order."
        ), []

    snippet = last_user[:160].replace("\n", " ").strip()
    return f"[Mock {provider} mode — configure API key for live inference] Received: {snippet}", []


class BaseProviderAdapter(ABC):
    """Abstract base class for all LLM providers."""

    name: str

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True if a real API key is configured for this provider."""

    @abstractmethod
    async def chat_completion(
        self,
        messages: List[Dict[str, Any]],
        model: str,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: Optional[Any] = None,
        response_format: Optional[Dict[str, Any]] = None,
        timeout: float = 30.0,
    ) -> NormalizedResponse:
        """Execute a non-streaming chat completion."""

    @abstractmethod
    async def stream_chat_completion(
        self,
        messages: List[Dict[str, Any]],
        model: str,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: Optional[Any] = None,
        timeout: float = 30.0,
    ) -> AsyncIterator[NormalizedStreamChunk]:
        """Execute a streaming chat completion yielding normalized SSE chunks."""
