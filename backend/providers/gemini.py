"""Google Gemini REST API adapter supporting non-streaming, real SSE streaming, and tool calling."""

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


def _convert_messages_to_gemini(messages: List[Dict[str, Any]]) -> tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    system_parts: List[str] = []
    contents: List[Dict[str, Any]] = []

    for msg in messages:
        role = msg.get("role", "user")
        content = msg.get("content")

        if role == "system":
            if content:
                system_parts.append(str(content))
            continue

        if role == "tool":
            contents.append(
                {
                    "role": "user",
                    "parts": [
                        {
                            "functionResponse": {
                                "name": msg.get("name", "tool"),
                                "response": {"result": str(content or "")},
                            }
                        }
                    ],
                }
            )
            continue

        gemini_role = "model" if role == "assistant" else "user"
        parts: List[Dict[str, Any]] = []

        if content:
            parts.append({"text": str(content)})

        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function", {})
            raw_args = fn.get("arguments", "{}")
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            except Exception:
                parsed_args = {}
            parts.append({"functionCall": {"name": fn.get("name", ""), "args": parsed_args}})

        if parts:
            contents.append({"role": gemini_role, "parts": parts})

    system_instruction = (
        {"parts": [{"text": "\n\n".join(system_parts)}]} if system_parts else None
    )
    return system_instruction, contents


def _convert_tools_to_gemini(tools: Optional[List[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
    if not tools:
        return None
    declarations: List[Dict[str, Any]] = []
    for tool in tools:
        if tool.get("type") == "function" and "function" in tool:
            fn = tool["function"]
            declarations.append(
                {
                    "name": fn.get("name", ""),
                    "description": fn.get("description", ""),
                    "parameters": fn.get("parameters", {"type": "object", "properties": {}}),
                }
            )
    return [{"functionDeclarations": declarations}] if declarations else None


class GeminiAdapter(BaseProviderAdapter):
    name = "gemini"

    def __init__(self) -> None:
        self._base_url = "https://generativelanguage.googleapis.com/v1beta"

    def is_configured(self) -> bool:
        return bool(get_settings().gemini_api_key.strip())

    def _build_payload(
        self,
        messages: List[Dict[str, Any]],
        temperature: float,
        max_tokens: Optional[int],
        tools: Optional[List[Dict[str, Any]]],
        response_format: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        system_instruction, contents = _convert_messages_to_gemini(messages)
        payload: Dict[str, Any] = {
            "contents": contents or [{"role": "user", "parts": [{"text": ""}]}],
            "generationConfig": {"temperature": temperature},
        }
        if max_tokens is not None:
            payload["generationConfig"]["maxOutputTokens"] = max_tokens
        if response_format and response_format.get("type") in ("json_object", "json_schema"):
            payload["generationConfig"]["responseMimeType"] = "application/json"
            if response_format.get("type") == "json_schema":
                js = response_format.get("json_schema") or {}
                schema = js.get("schema", js) if isinstance(js, dict) else {}
                instruction = (
                    "Respond ONLY with a valid JSON object matching this exact JSON Schema: "
                    f"{json.dumps(schema)}"
                )
                if system_instruction:
                    system_instruction["parts"].append({"text": instruction})
                else:
                    system_instruction = {"parts": [{"text": instruction}]}
        if system_instruction:
            payload["systemInstruction"] = system_instruction
        gemini_tools = _convert_tools_to_gemini(tools)
        if gemini_tools:
            payload["tools"] = gemini_tools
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
        start = time.perf_counter()

        if not self.is_configured():
            if not settings.mock_fallback_enabled:
                raise ProviderError("GEMINI_API_KEY is not configured.", self.name, 503, retryable=False)
            content, tool_calls = build_mock_content(messages, self.name, tools=tools)
            p_tokens = estimate_messages_tokens(messages)
            c_tokens = estimate_tokens_from_text(content or json.dumps([tc.to_openai_dict() for tc in tool_calls]))
            return NormalizedResponse(
                id=f"chatcmpl-{uuid.uuid4().hex[:20]}",
                provider=self.name,
                model=model or settings.gemini_model,
                content=content or None,
                tool_calls=tool_calls,
                finish_reason="tool_calls" if tool_calls else "stop",
                usage=NormalizedUsage(p_tokens, c_tokens, p_tokens + c_tokens, is_estimated=True),
                latency_ms=(time.perf_counter() - start) * 1000,
                is_mock=True,
            )

        target_model = model or settings.gemini_model
        url = f"{self._base_url}/models/{target_model}:generateContent"
        payload = self._build_payload(messages, temperature, max_tokens, tools, response_format)
        req_timeout = httpx.Timeout(
            connect=settings.provider_connect_timeout_seconds,
            read=timeout or settings.provider_read_timeout_seconds,
            write=10.0,
            pool=5.0,
        )

        try:
            async with httpx.AsyncClient(timeout=req_timeout) as client:
                resp = await client.post(url, params={"key": settings.gemini_api_key}, json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderError(f"Gemini request timed out: {exc}", self.name, 504, retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Gemini network error: {exc}", self.name, 502, retryable=True) from exc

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
                f"Gemini returned HTTP {resp.status_code}: {resp.text[:300]}",
                self.name,
                resp.status_code,
                retryable=retryable,
                retry_after_seconds=retry_after,
            )

        data = resp.json()
        candidates = data.get("candidates") or []
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []

        text_chunks: List[str] = []
        tool_calls: List[NormalizedToolCall] = []
        for part in parts:
            if "text" in part:
                text_chunks.append(part["text"])
            elif "functionCall" in part:
                fc = part["functionCall"]
                tool_calls.append(
                    NormalizedToolCall(
                        id=f"call_{uuid.uuid4().hex[:10]}",
                        name=fc.get("name", ""),
                        arguments=json.dumps(fc.get("args", {})),
                    )
                )

        usage_meta = data.get("usageMetadata") or {}
        if usage_meta:
            p_tok = int(usage_meta.get("promptTokenCount", 0))
            c_tok = int(usage_meta.get("candidatesTokenCount", 0))
            t_tok = int(usage_meta.get("totalTokenCount", p_tok + c_tok))
            usage = NormalizedUsage(p_tok, c_tok, t_tok, is_estimated=False)
        else:
            p_tok = estimate_messages_tokens(messages)
            c_tok = estimate_tokens_from_text("".join(text_chunks))
            usage = NormalizedUsage(p_tok, c_tok, p_tok + c_tok, is_estimated=True)

        return NormalizedResponse(
            id=f"chatcmpl-{uuid.uuid4().hex[:20]}",
            provider=self.name,
            model=target_model,
            content="".join(text_chunks) or None,
            tool_calls=tool_calls,
            finish_reason="tool_calls" if tool_calls else "stop",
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
        target_model = model or settings.gemini_model
        chunk_id = f"chatcmpl-{uuid.uuid4().hex[:20]}"

        if not self.is_configured():
            if not settings.mock_fallback_enabled:
                raise ProviderError("GEMINI_API_KEY is not configured.", self.name, 503, retryable=False)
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

        url = f"{self._base_url}/models/{target_model}:streamGenerateContent"
        payload = self._build_payload(messages, temperature, max_tokens, tools, None)

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream(
                    "POST",
                    url,
                    params={"key": settings.gemini_api_key, "alt": "sse"},
                    json=payload,
                ) as resp:
                    if resp.status_code != 200:
                        body = await resp.aread()
                        retryable = resp.status_code == 429 or resp.status_code >= 500
                        raise ProviderError(
                            f"Gemini stream returned HTTP {resp.status_code}: {body[:200].decode(errors='ignore')}",
                            self.name,
                            resp.status_code,
                            retryable=retryable,
                        )
                    last_usage: Optional[NormalizedUsage] = None
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if not raw or raw == "[DONE]":
                            continue
                        data = json.loads(raw)
                        usage_meta = data.get("usageMetadata")
                        if usage_meta:
                            p_tok = int(usage_meta.get("promptTokenCount", 0))
                            c_tok = int(usage_meta.get("candidatesTokenCount", 0))
                            t_tok = int(usage_meta.get("totalTokenCount", p_tok + c_tok))
                            last_usage = NormalizedUsage(p_tok, c_tok, t_tok, is_estimated=False)
                        for cand in data.get("candidates") or []:
                            for part in cand.get("content", {}).get("parts", []):
                                if "text" in part:
                                    yield NormalizedStreamChunk(
                                        id=chunk_id,
                                        provider=self.name,
                                        model=target_model,
                                        delta_content=part["text"],
                                        is_mock=False,
                                    )
                                elif "functionCall" in part:
                                    fc = part["functionCall"]
                                    yield NormalizedStreamChunk(
                                        id=chunk_id,
                                        provider=self.name,
                                        model=target_model,
                                        delta_tool_calls=[
                                            {
                                                "index": 0,
                                                "id": f"call_{uuid.uuid4().hex[:10]}",
                                                "type": "function",
                                                "function": {
                                                    "name": fc.get("name", ""),
                                                    "arguments": json.dumps(fc.get("args", {})),
                                                },
                                            }
                                        ],
                                        is_mock=False,
                                    )
                    yield NormalizedStreamChunk(
                        id=chunk_id,
                        provider=self.name,
                        model=target_model,
                        finish_reason="stop",
                        usage=last_usage,
                        is_mock=False,
                    )
        except httpx.TimeoutException as exc:
            raise ProviderError(f"Gemini stream timed out: {exc}", self.name, 504, retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Gemini stream error: {exc}", self.name, 502, retryable=True) from exc
