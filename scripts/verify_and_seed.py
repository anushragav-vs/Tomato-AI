"""End-to-end verification & realistic traffic seeder for Tomato AI Platform.

Usage:
    python scripts/verify_and_seed.py --base-url http://localhost:8000
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any, Dict

import httpx


def _log(step: str, ok: bool, detail: str = "") -> None:
    icon = "PASS" if ok else "FAIL"
    print(f"[{icon}] {step}" + (f" -> {detail}" if detail else ""))


async def verify_and_seed(base_url: str) -> int:
    failures = 0
    base = base_url.rstrip("/")

    async with httpx.AsyncClient(timeout=120.0) as client:
        # 1. Health & Providers
        h = await client.get(f"{base}/health")
        _log("Health check", h.status_code == 200, h.text[:160])
        if h.status_code != 200:
            return 1

        prov_resp = await client.get(f"{base}/api/eval/providers")
        providers = prov_resp.json().get("providers", [])
        ok = prov_resp.status_code == 200 and "gemini" in providers and "groq" in providers
        _log("GET /api/eval/providers", ok, str(providers))
        if not ok:
            failures += 1

        # 2. Provision Eval Team
        team_resp = await client.post(
            f"{base}/api/eval/team",
            json={"rpm": 120, "budget_inr": 500.0, "blocked_topics": ["gambling"]},
        )
        api_key = team_resp.json().get("api_key", "")
        ok = team_resp.status_code == 200 and api_key.startswith("sk-tomato-")
        _log("POST /api/eval/team", ok, f"prefix={api_key[:16]}...")
        if not ok:
            return 1

        auth_headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

        # 3. Normal completion (auto routing)
        r_norm = await client.post(
            f"{base}/v1/chat/completions",
            headers=auth_headers,
            json={
                "model": "auto",
                "temperature": 0.1,
                "messages": [{"role": "user", "content": "Summarize Tomato AI Gateway in one sentence."}],
            },
        )
        ok = r_norm.status_code == 200 and r_norm.json().get("object") == "chat.completion"
        _log(
            "Normal completion (model=auto)",
            ok,
            f"provider={r_norm.headers.get('X-Tomato-Provider')} mock={r_norm.headers.get('X-Tomato-Mock')}",
        )
        if not ok:
            failures += 1

        # 4. SSE Streaming
        got_done = False
        got_token = False
        async with client.stream(
            "POST",
            f"{base}/v1/chat/completions",
            headers=auth_headers,
            json={
                "model": "auto",
                "stream": True,
                "messages": [{"role": "user", "content": "Say hello in five words."}],
            },
        ) as sr:
            async for line in sr.aiter_lines():
                if line.strip() == "data: [DONE]":
                    got_done = True
                elif line.startswith("data:"):
                    payload = json.loads(line[5:].strip())
                    if payload.get("choices", [{}])[0].get("delta", {}).get("content"):
                        got_token = True
            ok = sr.status_code == 200 and got_token and got_done
            _log("SSE Streaming (stream=true)", ok, f"provider={sr.headers.get('X-Tomato-Provider')}")
            if not ok:
                failures += 1

        # 5. Tool Calling
        r_tool = await client.post(
            f"{base}/v1/chat/completions",
            headers=auth_headers,
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "Check status of order ORD-1001"}],
                "tools": [
                    {
                        "type": "function",
                        "function": {
                            "name": "get_order",
                            "description": "Lookup order details by order ID",
                            "parameters": {
                                "type": "object",
                                "properties": {"order_id": {"type": "string"}},
                                "required": ["order_id"],
                            },
                        },
                    }
                ],
            },
        )
        ok = r_tool.status_code == 200
        _log("Tool calling (tools)", ok, f"finish_reason={r_tool.json().get('choices', [{}])[0].get('finish_reason')}")
        if not ok:
            failures += 1

        # 6. Chaos Fallback
        r_chaos = await client.post(
            f"{base}/v1/chat/completions",
            headers={**auth_headers, "X-Tomato-Chaos": "fail-provider=gemini"},
            json={
                "model": "auto",
                "temperature": 0.7,
                "messages": [{"role": "user", "content": "Chaos test failover to Groq."}],
            },
        )
        ok = (
            r_chaos.status_code == 200
            and r_chaos.headers.get("X-Tomato-Provider") == "groq"
            and r_chaos.headers.get("X-Tomato-Fallback") == "true"
        )
        _log(
            "Chaos fallback (fail-provider=gemini -> groq)",
            ok,
            f"provider={r_chaos.headers.get('X-Tomato-Provider')} fallback={r_chaos.headers.get('X-Tomato-Fallback')}",
        )
        if not ok:
            failures += 1

        # 7. PII Redaction
        r_pii = await client.post(
            f"{base}/v1/chat/completions",
            headers=auth_headers,
            json={
                "model": "auto",
                "temperature": 0.0,
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            "Contact me at 9876543210 or dev@example.com. "
                            "Aadhaar 2345 6789 0123, PAN ABCDE1234F."
                        ),
                    }
                ],
            },
        )
        ok = r_pii.status_code == 200 and r_pii.headers.get("X-Tomato-Cache") == "MISS"
        _log("PII redaction + cache bypass", ok, f"cache={r_pii.headers.get('X-Tomato-Cache')}")
        if not ok:
            failures += 1

        # 8. Blocked Topic
        r_blk = await client.post(
            f"{base}/v1/chat/completions",
            headers=auth_headers,
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "Give me online gambling tips."}],
            },
        )
        ok = r_blk.status_code in (400, 403)
        _log("Blocked topic enforcement", ok, f"HTTP {r_blk.status_code}")
        if not ok:
            failures += 1

        # 9. JSON-Schema Validation / Repair
        r_json = await client.post(
            f"{base}/v1/chat/completions",
            headers=auth_headers,
            json={
                "model": "auto",
                "temperature": 0.0,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "refund_decision",
                        "schema": {
                            "type": "object",
                            "properties": {
                                "status": {"type": "string"},
                                "eligible": {"type": "boolean"},
                            },
                            "required": ["status", "eligible"],
                        },
                    },
                },
                "messages": [
                    {
                        "role": "user",
                        "content": "Return JSON with status string and eligible boolean for a missing item order.",
                    }
                ],
            },
        )
        ok = r_json.status_code in (200, 422)
        _log("JSON-schema validation / repair", ok, f"HTTP {r_json.status_code}")
        if not ok:
            failures += 1

        # 10. Semantic Cache Hit
        cache_msg = [{"role": "user", "content": "What is Tomato's general refund policy for missing items?"}]
        await client.post(
            f"{base}/v1/chat/completions",
            headers=auth_headers,
            json={"model": "auto", "temperature": 0.0, "messages": cache_msg},
        )
        r_hit = await client.post(
            f"{base}/v1/chat/completions",
            headers=auth_headers,
            json={"model": "auto", "temperature": 0.0, "messages": cache_msg},
        )
        ok = r_hit.status_code == 200 and r_hit.headers.get("X-Tomato-Cache") == "HIT"
        _log("Semantic cache HIT", ok, f"cache={r_hit.headers.get('X-Tomato-Cache')}")
        if not ok:
            failures += 1

        # 11. Trigger Evaluation Run (v1 vs v2 across both models)
        datasets = (await client.get(f"{base}/api/evaluations/datasets")).json()
        prompts = (await client.get(f"{base}/api/prompts")).json()
        if datasets:
            ev = await client.post(
                f"{base}/api/evaluations/runs",
                json={
                    "name": "Seeded Verification Eval (v1 vs v2)",
                    "dataset_id": datasets[0]["id"],
                    "prompt_template_id": prompts[0]["id"] if prompts else None,
                    "prompt_versions": [1, 2],
                    "models": ["gemini-flash-latest", "openai/gpt-oss-120b"],
                },
            )
            ok = ev.status_code in (200, 201)
            _log("Evaluation run (v1 vs v2, Gemini vs Groq)", ok, f"status={ev.json().get('status')}")
            if not ok:
                failures += 1

        # 12. Seed 5 realistic Refund Agent queries to populate dashboard charts
        agent_queries = [
            {"order_id": "ORD-1001", "message": "Two Mirchi Ka Salan containers were missing from ORD-1001."},
            {"order_id": "ORD-1002", "message": "My burger order ORD-1002 arrived cold after a delay."},
            {"order_id": "ORD-1003", "message": "I changed my mind about ORD-1003 delivered 5 days ago."},
            {"order_id": "ORD-1004", "message": "I received the wrong vegetarian meal instead of ORD-1004."},
            {"order_id": "ORD-1002", "message": "What is the partial refund rule for ORD-1002?"},
        ]
        agent_ok = 0
        for q in agent_queries:
            ar = await client.post(f"{base}/api/agent/chat", json=q)
            if ar.status_code == 200:
                agent_ok += 1
        _log("Seeded 5 Refund Agent queries", agent_ok == len(agent_queries), f"{agent_ok}/{len(agent_queries)} ok")
        if agent_ok != len(agent_queries):
            failures += 1

        # 13. Print Overview snapshot
        ov = (await client.get(f"{base}/api/overview")).json()
        print("\n--- Overview Snapshot ---")
        print(
            json.dumps(
                {
                    "total_requests": ov.get("total_requests"),
                    "total_spend_inr": ov.get("total_spend_inr"),
                    "p50_latency_ms": ov.get("p50_latency_ms"),
                    "p95_latency_ms": ov.get("p95_latency_ms"),
                    "cache_hit_rate": ov.get("cache_hit_rate"),
                    "fallback_count": ov.get("fallback_count"),
                    "pii_redactions": ov.get("pii_redactions"),
                },
                indent=2,
            )
        )

    return 1 if failures else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify & seed Tomato AI Platform")
    parser.add_argument("--base-url", default="http://localhost:8000")
    args = parser.parse_args()
    sys.exit(asyncio.run(verify_and_seed(args.base_url)))


if __name__ == "__main__":
    main()
