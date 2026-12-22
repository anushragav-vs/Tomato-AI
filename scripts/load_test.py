"""Async streaming load benchmark for Tomato AI Platform (G2).

Target: 50 concurrent streaming requests, measuring total latency,
first-token time (proxy for gateway overhead excluding provider latency),
throughput, success/failure counts, p50, and p95.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import statistics
import time
from typing import Any, Dict, List

import httpx


def percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(s[int(k)], 2)
    return round(s[f] * (c - k) + s[c] * (k - f), 2)


async def run_single_stream(
    client: httpx.AsyncClient,
    url: str,
    api_key: str,
    idx: int,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    ttft_ms = 0.0
    got_chunk = False
    gw_overhead_ms: float | None = None
    upstream_setup_ms: float | None = None
    try:
        async with client.stream(
            "POST",
            url,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": "auto",
                "stream": True,
                "temperature": 0.7,
                "messages": [{"role": "user", "content": f"Quick status check #{idx} for Tomato delivery gateway."}],
            },
        ) as resp:
            raw_overhead = resp.headers.get("X-Tomato-Gateway-Overhead-Ms")
            if raw_overhead is not None:
                try:
                    gw_overhead_ms = float(raw_overhead)
                except ValueError:
                    gw_overhead_ms = None
            raw_upstream = resp.headers.get("X-Tomato-Upstream-Setup-Ms")
            if raw_upstream is not None:
                try:
                    upstream_setup_ms = float(raw_upstream)
                except ValueError:
                    upstream_setup_ms = None

            if resp.status_code != 200:
                return {
                    "ok": False,
                    "status": resp.status_code,
                    "total_ms": (time.perf_counter() - t0) * 1000,
                    "ttft_ms": 0.0,
                    "gateway_overhead_ms": gw_overhead_ms,
                    "upstream_setup_ms": upstream_setup_ms,
                }
            async for line in resp.aiter_lines():
                if line.startswith("data:") and not got_chunk:
                    ttft_ms = (time.perf_counter() - t0) * 1000
                    got_chunk = True
                if line.strip() == "data: [DONE]":
                    break
            return {
                "ok": got_chunk,
                "status": resp.status_code,
                "total_ms": (time.perf_counter() - t0) * 1000,
                "ttft_ms": ttft_ms,
                "gateway_overhead_ms": gw_overhead_ms,
                "upstream_setup_ms": upstream_setup_ms,
            }
    except Exception as exc:
        return {
            "ok": False,
            "status": 0,
            "error": str(exc),
            "total_ms": (time.perf_counter() - t0) * 1000,
            "ttft_ms": 0.0,
            "gateway_overhead_ms": None,
            "upstream_setup_ms": None,
        }


async def run_benchmark(base_url: str, concurrency: int, api_key: str | None = None, in_process: bool = False) -> Dict[str, Any]:
    transport = None
    if in_process:
        from backend.database.seed import seed_database
        from backend.database.session import get_session_factory, init_db
        from backend.main import app
        from backend.redis_client import redis_client

        await init_db()
        factory = get_session_factory()
        async with factory() as session:
            await seed_database(session)
        await redis_client.connect()
        transport = httpx.ASGITransport(app=app)
        base_url = "http://tomato-bench.local"

    async with httpx.AsyncClient(transport=transport, timeout=60.0) as client:
        if not api_key:
            r = await client.post(
                f"{base_url}/api/eval/team",
                json={"rpm": max(concurrency * 4, 200), "budget_inr": 5000},
            )
            r.raise_for_status()
            api_key = r.json()["api_key"]

        wall_start = time.perf_counter()
        tasks = [
            run_single_stream(client, f"{base_url}/v1/chat/completions", api_key, i)
            for i in range(concurrency)
        ]
        results = await asyncio.gather(*tasks)
        wall_s = max(0.001, time.perf_counter() - wall_start)

    ok_results = [r for r in results if r["ok"]]
    totals = [r["total_ms"] for r in ok_results]
    ttfts = [r["ttft_ms"] for r in ok_results if r["ttft_ms"] > 0]
    overheads = [r["gateway_overhead_ms"] for r in ok_results if r["gateway_overhead_ms"] is not None]
    missing_overhead = len(ok_results) - len(overheads)
    upstream_setups = [r["upstream_setup_ms"] for r in ok_results if r["upstream_setup_ms"] is not None]

    p95_gw = percentile(overheads, 95) if overheads else None
    g2_met = bool(
        overheads
        and missing_overhead == 0
        and len(ok_results) == concurrency
        and p95_gw is not None
        and p95_gw < 50.0
    )

    summary = {
        "target_url": base_url,
        "mode": "in_process_asgi" if in_process else "live_http",
        "concurrent_requests": concurrency,
        "successful_requests": len(ok_results),
        "failed_requests": len(results) - len(ok_results),
        "throughput_rps": round(len(ok_results) / wall_s, 2),
        "wall_time_seconds": round(wall_s, 3),
        "p50_total_ms": percentile(totals, 50),
        "p95_total_ms": percentile(totals, 95),
        "avg_total_ms": round(statistics.mean(totals), 2) if totals else 0.0,
        "p50_ttft_ms": percentile(ttfts, 50),
        "p95_ttft_ms": percentile(ttfts, 95),
        "p50_gateway_overhead_ms": percentile(overheads, 50) if overheads else None,
        "p95_gateway_overhead_ms": p95_gw,
        "avg_gateway_overhead_ms": round(statistics.mean(overheads), 2) if overheads else None,
        "overhead_samples": len(overheads),
        "missing_overhead_header_count": missing_overhead,
        "p50_upstream_setup_ms": percentile(upstream_setups, 50) if upstream_setups else None,
        "p95_upstream_setup_ms": percentile(upstream_setups, 95) if upstream_setups else None,
        "g2_target_met": g2_met,
    }
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Tomato AI Platform Streaming Load Test")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--concurrency", type=int, default=50)
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--in-process", action="store_true")
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    summary = asyncio.run(run_benchmark(args.base_url, args.concurrency, args.api_key, args.in_process))
    print(json.dumps(summary, indent=2))
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)


if __name__ == "__main__":
    main()
