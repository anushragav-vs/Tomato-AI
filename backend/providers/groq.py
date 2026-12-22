"""Groq Cloud REST API adapter (OpenAI-compatible) supporting streaming and tool calling."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any, Dict, List, Optional

import httpx

from backend.config import get_settings
from backend.providers.base import (
    BaseProviderAdapter,
    NormalizedResponse,
    NormalizedStreamChunk,
    NormalizedToolCall,
    NormalizedUsage,
    ProviderError,
    build_mock_content,
    estimate_messages_tokens,
    estimate_tokens_from_text,
)


class GroqAdapter(BaseProviderAdapter):
    name = "groq"

    def __init__(self) -> None:
        self._base_url = "https://api.groq.com/openai/v1"

    def is_configured(self) -> bool:
        return bool(get_settings().groq_api_key.strip())

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {get_settings().groq_api_key}",
            "Content-Type": "application/json",
        }

    def _build_payload(
        self,
        messages: List[Dict[str, Any]],
        model: str,
        temperature: float,
        max_tokens: Optional[int],
        tools: Optional[List[Dict[str, Any]]],
        tool_choice: Optional[Any],
        response_format: Optional[Dict[str, Any]],
        stream: bool,
    ) -> Dict[str, Any]:
        norm_messages = [dict(m) for m in messages]
        norm_response_format = response_format

        # Normalize json_schema -> json_object + explicit schema instruction in system prompt
        # so Groq never rejects unsupported strictness flags with HTTP 400.
        if response_format and response_format.get("type") == "json_schema":
            js = response_format.get("json_schema") or {}
            schema = js.get("schema", js) if isinstance(js, dict) else {}
            instruction = (
                "Respond ONLY with a valid JSON object matching this exact JSON Schema: "
                f"{json.dumps(schema)}"
            )
            if norm_messages and norm_messages[0].get("role") == "system":
                norm_messages[0]["content"] = f"{norm_messages[0].get('content', '')}\n\n{instruction}".strip()
            else:
                norm_messages.insert(0, {"role": "system", "content": instruction})
            norm_response_format = {"type": "json_object"}

        payload: Dict[str, Any] = {
            "model": model,
            "messages": norm_messages,
            "temperature": temperature,
            "stream": stream,
        }
        if stream:
            payload["stream_options"] = {"include_usage": True}
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if tools:
            payload["tools"] = tools
        if tool_choice is not None:
            payload["tool_choice"] = tool_choice
        if norm_response_format:
            payload["response_format"] = norm_response_format
        return payload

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
        settings = get_settings()
        target_model = model or settings.groq_model
        start = time.perf_counter()

        if not self.is_configured():
            if not settings.mock_fallback_enabled:
                raise ProviderError("GROQ_API_KEY is not configured.", self.name, 503, retryable=False)
            content, tool_calls = build_mock_content(messages, self.name, tools=tools)
            p_tokens = estimate_messages_tokens(messages)
            c_tokens = estimate_tokens_from_text(content or json.dumps([tc.to_openai_dict() for tc in tool_calls]))
            return NormalizedResponse(
                id=f"chatcmpl-{uuid.uuid4().hex[:20]}",
                provider=self.name,
                model=target_model,
                content=content or None,
                tool_calls=tool_calls,
                finish_reason="tool_calls" if tool_calls else "stop",
                usage=NormalizedUsage(p_tokens, c_tokens, p_tokens + c_tokens, is_estimated=True),
                latency_ms=(time.perf_counter() - start) * 1000,
                is_mock=True,
            )

        payload = self._build_payload(
            messages, target_model, temperature, max_tokens, tools, tool_choice, response_format, stream=False
        )
        req_timeout = httpx.Timeout(
            connect=settings.provider_connect_timeout_seconds,
            read=timeout or settings.provider_read_timeout_seconds,
            write=10.0,
            pool=5.0,
        )
        try:
            async with httpx.AsyncClient(timeout=req_timeout) as client:
                resp = await client.post(
                    f"{self._base_url}/chat/completions",
                    headers=self._headers(),
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise ProviderError(f"Groq request timed out: {exc}", self.name, 504, retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Groq network error: {exc}", self.name, 502, retryable=True) from exc

        if resp.status_code != 200:
            retryable = resp.status_code == 429 or resp.status_code >= 500
            retry_after: Optional[float] = None
            raw_ra = resp.headers.get("retry-after")
            if raw_ra:
                try:
                    retry_after = max(0.0, float(raw_ra))
                except ValueError:
                    retry_after = None
            raise ProviderError(
                f"Groq returned HTTP {resp.status_code}: {resp.text[:300]}",
                self.name,
                resp.status_code,
                retryable=retryable,
                retry_after_seconds=retry_after,
            )

        data = resp.json()
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}

        tool_calls: List[NormalizedToolCall] = []
        for tc in message.get("tool_calls") or []:
            fn = tc.get("function", {})
            tool_calls.append(
                NormalizedToolCall(
                    id=tc.get("id", f"call_{uuid.uuid4().hex[:10]}"),
                    name=fn.get("name", ""),
                    arguments=fn.get("arguments", "{}"),
                )
            )

        usage_raw = data.get("usage") or {}
        if usage_raw:
            usage = NormalizedUsage(
                prompt_tokens=int(usage_raw.get("prompt_tokens", 0)),
                completion_tokens=int(usage_raw.get("completion_tokens", 0)),
                total_tokens=int(usage_raw.get("total_tokens", 0)),
                is_estimated=False,
            )
        else:
            p_tok = estimate_messages_tokens(messages)
            c_tok = estimate_tokens_from_text(str(message.get("content") or ""))
            usage = NormalizedUsage(p_tok, c_tok, p_tok + c_tok, is_estimated=True)

        return NormalizedResponse(
            id=data.get("id", f"chatcmpl-{uuid.uuid4().hex[:20]}"),
            provider=self.name,
            model=data.get("model", target_model),
            content=message.get("content"),
            tool_calls=tool_calls,
            finish_reason=choice.get("finish_reason", "stop"),
            usage=usage,
            latency_ms=(time.perf_counter() - start) * 1000,
            is_mock=False,
        )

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
        settings = get_settings()
        target_model = model or settings.groq_model
        chunk_id = f"chatcmpl-{uuid.uuid4().hex[:20]}"

        if not self.is_configured():
            if not settings.mock_fallback_enabled:
                raise ProviderError("GROQ_API_KEY is not configured.", self.name, 503, retryable=False)
            content, _ = build_mock_content(messages, self.name, tools=tools)
            words = content.split(" ")
            for idx, word in enumerate(words):
                token = word if idx == 0 else f" {word}"
                yield NormalizedStreamChunk(
                    id=chunk_id,
                    provider=self.name,
                    model=target_model,
                    delta_content=token,
                    is_mock=True,
                )
            p_tok = estimate_messages_tokens(messages)
            c_tok = estimate_tokens_from_text(content)
            yield NormalizedStreamChunk(
                id=chunk_id,
                provider=self.name,
                model=target_model,
                finish_reason="stop",
                usage=NormalizedUsage(p_tok, c_tok, p_tok + c_tok, is_estimated=True),
                is_mock=True,
            )
            return

        payload = self._build_payload(
            messages, target_model, temperature, max_tokens, tools, tool_choice, None, stream=True
        )
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream(
                    "POST",
                    f"{self._base_url}/chat/completions",
                    headers=self._headers(),
                    json=payload,
                ) as resp:
                    if resp.status_code != 200:
                        body = await resp.aread()
                        retryable = resp.status_code == 429 or resp.status_code >= 500
                        raise ProviderError(
                            f"Groq stream returned HTTP {resp.status_code}: {body[:200].decode(errors='ignore')}",
                            self.name,
                            resp.status_code,
                            retryable=retryable,
                        )
                    emitted_tokens = 0
                    last_usage: Optional[NormalizedUsage] = None
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if not raw:
                            continue
                        if raw == "[DONE]":
                            break
                        data = json.loads(raw)
                        # Capture exact upstream token usage delivered via stream_options.include_usage=True
                        usage_raw = data.get("usage")
                        if usage_raw:
                            last_usage = NormalizedUsage(
                                prompt_tokens=int(usage_raw.get("prompt_tokens", 0)),
                                completion_tokens=int(usage_raw.get("completion_tokens", 0)),
                                total_tokens=int(usage_raw.get("total_tokens", 0)),
                                is_estimated=False,
                            )
                        choices = data.get("choices") or []
                        if not choices:
                            if last_usage is not None:
                                yield NormalizedStreamChunk(
                                    id=data.get("id", chunk_id),
                                    provider=self.name,
                                    model=data.get("model", target_model),
                                    usage=last_usage,
                                    is_mock=False,
                                )
                            continue
                        choice = choices[0]
                        delta = choice.get("delta") or {}
                        text = delta.get("content")
                        tool_call_deltas = delta.get("tool_calls")
                        if text or tool_call_deltas:
                            if text:
                                emitted_tokens += estimate_tokens_from_text(text)
                            yield NormalizedStreamChunk(
                                id=data.get("id", chunk_id),
                                provider=self.name,
                                model=data.get("model", target_model),
                                delta_content=text,
                                delta_tool_calls=tool_call_deltas,
                                is_mock=False,
                            )
                        finish = choice.get("finish_reason")
                        if finish:
                            p_tok = estimate_messages_tokens(messages)
                            final_usage = last_usage or NormalizedUsage(
                                p_tok, emitted_tokens, p_tok + emitted_tokens, is_estimated=True
                            )
                            yield NormalizedStreamChunk(
                                id=data.get("id", chunk_id),
                                provider=self.name,
                                model=data.get("model", target_model),
                                finish_reason=finish,
                                usage=final_usage,
                                is_mock=False,
                            )
        except httpx.TimeoutException as exc:
            raise ProviderError(f"Groq stream timed out: {exc}", self.name, 504, retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Groq stream error: {exc}", self.name, 502, retryable=True) from exc
