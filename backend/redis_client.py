"""Unified async Redis client with transparent in-memory fallback for local dev/test.

In production with Redis reachable, uses redis.asyncio for atomic rate limiting,
atomic budget enforcement (Lua script), and Redis Streams tracing.
When Redis is unavailable and REDIS_FALLBACK_IN_MEMORY=true, uses an asyncio.Lock-protected
in-memory store with identical semantics and reports mode='in_memory' in health checks.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Tuple

from backend.config import get_settings

logger = logging.getLogger(__name__)

# Atomic Lua script for checking and incrementing token + INR budgets in Redis.
_LUA_BUDGET_CHECK_AND_RESERVE = """
local token_key = KEYS[1]
local inr_key = KEYS[2]
local req_tokens = tonumber(ARGV[1])
local req_inr = tonumber(ARGV[2])
local max_tokens = tonumber(ARGV[3])
local max_inr = tonumber(ARGV[4])

local cur_tokens = tonumber(redis.call('GET', token_key) or '0')
local cur_inr = tonumber(redis.call('GET', inr_key) or '0')

if max_tokens > 0 and (cur_tokens + req_tokens) > max_tokens then
  return {0, 'token_budget_exceeded', tostring(cur_tokens), tostring(cur_inr)}
end
if max_inr > 0 and (cur_inr + req_inr) > max_inr then
  return {0, 'inr_budget_exceeded', tostring(cur_tokens), tostring(cur_inr)}
end

local new_tokens = redis.call('INCRBY', token_key, req_tokens)
local new_inr = redis.call('INCRBYFLOAT', inr_key, req_inr)
return {1, 'ok', tostring(new_tokens), tostring(new_inr)}
"""


class InMemoryState:
    """Thread/task-safe in-memory mirror of the Redis primitives used by the gateway."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.rate_buckets: Dict[str, Deque[float]] = {}
        self.token_usage: Dict[str, int] = {}
        self.inr_usage: Dict[str, float] = {}
        self.streams: Dict[str, List[Tuple[str, Dict[str, str]]]] = {}
        self.stream_cursor: Dict[str, int] = {}
        self.kv: Dict[str, str] = {}
        self._seq = 0

    def next_stream_id(self) -> str:
        self._seq += 1
        return f"{int(time.time() * 1000)}-{self._seq}"


class TomatoRedisClient:
    def __init__(self) -> None:
        self._client: Any = None
        self._mode: str = "uninitialized"
        self._memory = InMemoryState()
        self._connect_lock = asyncio.Lock()

    @property
    def mode(self) -> str:
        return self._mode

    async def connect(self) -> None:
        async with self._connect_lock:
            if self._mode != "uninitialized":
                return
            settings = get_settings()
            try:
                import redis.asyncio as aioredis

                client = aioredis.from_url(
                    settings.redis_url,
                    encoding="utf-8",
                    decode_responses=True,
                    socket_connect_timeout=1.5,
                    socket_timeout=1.5,
                )
                await client.ping()
                self._client = client
                self._mode = "redis"
                logger.info("Connected to Redis at %s", settings.redis_url)
            except Exception as exc:
                if settings.redis_fallback_in_memory:
                    self._client = None
                    self._mode = "in_memory"
                    logger.warning(
                        "Redis unavailable (%s); using in-process fallback store.", exc
                    )
                else:
                    raise

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
        self._client = None
        self._mode = "uninitialized"

    async def health(self) -> Dict[str, Any]:
        if self._mode == "uninitialized":
            await self.connect()
        if self._mode == "redis" and self._client is not None:
            try:
                await self._client.ping()
                return {"healthy": True, "mode": "redis"}
            except Exception as exc:
                return {"healthy": False, "mode": "redis", "error": str(exc)}
        return {"healthy": True, "mode": "in_memory"}

    # --- Sliding-window Rate Limiter (RPM) ---
    async def check_rate_limit(self, key: str, rpm_limit: int) -> Tuple[bool, int, int]:
        """Return (allowed, current_count, retry_after_seconds)."""
        if self._mode == "uninitialized":
            await self.connect()
        if rpm_limit <= 0:
            return True, 0, 0

        now = time.time()
        window = 60.0
        redis_key = f"tomato:rl:{key}"

        if self._mode == "redis" and self._client is not None:
            try:
                pipe = self._client.pipeline()
                pipe.zremrangebyscore(redis_key, 0, now - window)
                pipe.zcard(redis_key)
                pipe.zadd(redis_key, {f"{now}:{time.monotonic_ns()}": now})
                pipe.expire(redis_key, 120)
                results = await pipe.execute()
                current = int(results[1])
                if current >= rpm_limit:
                    return False, current, 60
                return True, current + 1, 0
            except Exception as exc:
                logger.warning("Redis rate-limit error, falling back in-memory: %s", exc)

        async with self._memory.lock:
            bucket = self._memory.rate_buckets.setdefault(redis_key, deque())
            cutoff = now - window
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= rpm_limit:
                retry_after = max(1, int(window - (now - bucket[0])) + 1)
                return False, len(bucket), retry_after
            bucket.append(now)
            return True, len(bucket), 0

    # --- Atomic Team Budgets (tokens + INR) ---
    async def sync_team_usage(self, team_id: str, tokens_used: int, inr_spent: float) -> None:
        if self._mode == "uninitialized":
            await self.connect()
        t_key = f"tomato:budget:tokens:{team_id}"
        i_key = f"tomato:budget:inr:{team_id}"
        if self._mode == "redis" and self._client is not None:
            try:
                await self._client.set(t_key, str(int(tokens_used)))
                await self._client.set(i_key, f"{float(inr_spent):.8f}")
                return
            except Exception:
                pass
        async with self._memory.lock:
            self._memory.token_usage[team_id] = int(tokens_used)
            self._memory.inr_usage[team_id] = float(inr_spent)

    async def check_and_reserve_budget(
        self,
        team_id: str,
        estimated_tokens: int,
        estimated_inr: float,
        max_tokens: int,
        max_inr: float,
    ) -> Tuple[bool, str, int, float]:
        """Atomically verify and reserve budget. Returns (allowed, reason, tokens_used, inr_spent)."""
        if self._mode == "uninitialized":
            await self.connect()
        t_key = f"tomato:budget:tokens:{team_id}"
        i_key = f"tomato:budget:inr:{team_id}"

        if self._mode == "redis" and self._client is not None:
            try:
                res = await self._client.eval(
                    _LUA_BUDGET_CHECK_AND_RESERVE,
                    2,
                    t_key,
                    i_key,
                    str(max(0, int(estimated_tokens))),
                    f"{max(0.0, float(estimated_inr)):.8f}",
                    str(int(max_tokens)),
                    f"{float(max_inr):.8f}",
                )
                return bool(int(res[0])), str(res[1]), int(float(res[2])), float(res[3])
            except Exception as exc:
                logger.warning("Redis budget error, falling back in-memory: %s", exc)

        async with self._memory.lock:
            cur_t = self._memory.token_usage.get(team_id, 0)
            cur_i = self._memory.inr_usage.get(team_id, 0.0)
            if max_tokens > 0 and (cur_t + estimated_tokens) > max_tokens:
                return False, "token_budget_exceeded", cur_t, cur_i
            if max_inr > 0 and (cur_i + estimated_inr) > max_inr:
                return False, "inr_budget_exceeded", cur_t, cur_i
            new_t = cur_t + max(0, int(estimated_tokens))
            new_i = cur_i + max(0.0, float(estimated_inr))
            self._memory.token_usage[team_id] = new_t
            self._memory.inr_usage[team_id] = new_i
            return True, "ok", new_t, new_i

    async def adjust_budget_delta(self, team_id: str, delta_tokens: int, delta_inr: float) -> Tuple[int, float]:
        """Reconcile reserved estimate against actual provider token usage & cost."""
        if self._mode == "uninitialized":
            await self.connect()
        t_key = f"tomato:budget:tokens:{team_id}"
        i_key = f"tomato:budget:inr:{team_id}"

        if self._mode == "redis" and self._client is not None:
            try:
                pipe = self._client.pipeline()
                pipe.incrby(t_key, int(delta_tokens))
                pipe.incrbyfloat(i_key, float(delta_inr))
                new_t, new_i = await pipe.execute()
                return max(0, int(new_t)), max(0.0, float(new_i))
            except Exception:
                pass

        async with self._memory.lock:
            new_t = max(0, self._memory.token_usage.get(team_id, 0) + int(delta_tokens))
            new_i = max(0.0, self._memory.inr_usage.get(team_id, 0.0) + float(delta_inr))
            self._memory.token_usage[team_id] = new_t
            self._memory.inr_usage[team_id] = new_i
            return new_t, new_i

    async def get_budget_usage(self, team_id: str) -> Tuple[int, float]:
        if self._mode == "uninitialized":
            await self.connect()
        if self._mode == "redis" and self._client is not None:
            try:
                t_val, i_val = await self._client.mget(
                    f"tomato:budget:tokens:{team_id}",
                    f"tomato:budget:inr:{team_id}",
                )
                return int(t_val or 0), float(i_val or 0.0)
            except Exception:
                pass
        async with self._memory.lock:
            return (
                self._memory.token_usage.get(team_id, 0),
                self._memory.inr_usage.get(team_id, 0.0),
            )

    # --- Streams (Async Trace Pipeline) ---
    async def xadd(self, stream_name: str, payload: Dict[str, Any], maxlen: int = 50000) -> str:
        if self._mode == "uninitialized":
            await self.connect()
        encoded = {"payload": json.dumps(payload, default=str)}
        if self._mode == "redis" and self._client is not None:
            try:
                return str(await self._client.xadd(stream_name, encoded, maxlen=maxlen, approximate=True))
            except Exception as exc:
                logger.warning("Redis xadd failed, buffering in memory: %s", exc)
        async with self._memory.lock:
            msg_id = self._memory.next_stream_id()
            items = self._memory.streams.setdefault(stream_name, [])
            items.append((msg_id, encoded))
            if len(items) > maxlen:
                del items[: len(items) - maxlen]
            return msg_id

    async def xread_batch(
        self,
        stream_name: str,
        group: str,
        consumer: str,
        count: int = 50,
        block_ms: int = 250,
    ) -> List[Tuple[str, Dict[str, Any]]]:
        """Read pending trace events from Redis Streams (or in-memory fallback)."""
        if self._mode == "uninitialized":
            await self.connect()

        if self._mode == "redis" and self._client is not None:
            try:
                try:
                    await self._client.xgroup_create(stream_name, group, id="0", mkstream=True)
                except Exception:
                    pass
                entries = await self._client.xreadgroup(
                    groupname=group,
                    consumername=consumer,
                    streams={stream_name: ">"},
                    count=count,
                    block=block_ms,
                )
                results: List[Tuple[str, Dict[str, Any]]] = []
                for _, messages in entries:
                    for msg_id, fields in messages:
                        raw = fields.get("payload", "{}")
                        results.append((str(msg_id), json.loads(raw)))
                return results
            except Exception as exc:
                logger.debug("Redis xreadgroup fallback: %s", exc)

        async with self._memory.lock:
            items = self._memory.streams.get(stream_name, [])
            cursor = self._memory.stream_cursor.get(stream_name, 0)
            if cursor >= len(items):
                return []
            slice_items = items[cursor : cursor + count]
            self._memory.stream_cursor[stream_name] = cursor + len(slice_items)
            return [(msg_id, json.loads(fields["payload"])) for msg_id, fields in slice_items]

    async def xack(self, stream_name: str, group: str, msg_ids: List[str]) -> None:
        if not msg_ids:
            return
        if self._mode == "redis" and self._client is not None:
            try:
                await self._client.xack(stream_name, group, *msg_ids)
            except Exception:
                pass

    # --- Short-TTL JSON Key-Value Cache (never used for mutable balances) ---
    async def get_json(self, key: str) -> Optional[Dict[str, Any]]:
        if self._mode == "uninitialized":
            await self.connect()
        if self._mode == "redis" and self._client is not None:
            try:
                raw = await self._client.get(key)
                return json.loads(raw) if raw else None
            except Exception:
                # Signal cache miss so callers fall back to authoritative PostgreSQL
                return None
        async with self._memory.lock:
            raw = self._memory.kv.get(key)
            if not raw:
                return None
            entry = json.loads(raw)
            if entry.get("exp", 0) < time.time():
                self._memory.kv.pop(key, None)
                return None
            return entry.get("data")

    async def set_json(self, key: str, value: Dict[str, Any], ttl_seconds: int = 15) -> None:
        if self._mode == "uninitialized":
            await self.connect()
        if self._mode == "redis" and self._client is not None:
            try:
                await self._client.set(key, json.dumps(value), ex=max(1, int(ttl_seconds)))
                return
            except Exception:
                return
        async with self._memory.lock:
            self._memory.kv[key] = json.dumps({"exp": time.time() + ttl_seconds, "data": value})

    async def delete_key(self, key: str) -> None:
        if self._mode == "uninitialized":
            await self.connect()
        if self._mode == "redis" and self._client is not None:
            try:
                await self._client.delete(key)
                return
            except Exception:
                pass
        async with self._memory.lock:
            self._memory.kv.pop(key, None)


redis_client = TomatoRedisClient()
