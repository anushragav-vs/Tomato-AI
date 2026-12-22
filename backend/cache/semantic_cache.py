"""Partitioned semantic cache with cosine similarity search and safety bypass rules."""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import get_settings
from backend.database.models import CacheEntry


def _tokenize(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def compute_embedding(text: str, dims: Optional[int] = None) -> List[float]:
    """Generate a deterministic L2-normalized dense embedding using signed hashed token n-grams.

    Works identically in PostgreSQL (pgvector) and SQLite without external API latency on the
    gateway hot path. Supports semantic similarity across paraphrases and word-order variations.
    """
    n = dims or get_settings().embedding_dimensions
    vec = [0.0] * n
    tokens = _tokenize(text)
    if not tokens:
        return vec

    features = list(tokens)
    for i in range(len(tokens) - 1):
        features.append(f"{tokens[i]}_{tokens[i + 1]}")

    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        h = int.from_bytes(digest, "little")
        idx = h % n
        sign = 1.0 if ((h >> 16) & 1) == 0 else -1.0
        vec[idx] += sign

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [round(v / norm, 6) for v in vec]
    return vec


def cosine_similarity(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def build_partition_key(
    team_id: str,
    prompt_version: str,
    routing_policy: str,
    system_prompt: str,
    tools: Optional[List[Dict[str, Any]]],
    response_format: Optional[Dict[str, Any]],
) -> str:
    """Strictly isolate cached entries by team, prompt version, policy, system prompt, tools, and schema."""
    payload = {
        "team_id": team_id,
        "prompt_version": prompt_version,
        "routing_policy": routing_policy,
        "system_prompt": system_prompt,
        "tools": tools or [],
        "response_format": response_format or {},
    }
    raw = json.dumps(payload, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def is_cache_eligible(
    temperature: float,
    tools: Optional[List[Dict[str, Any]]],
    pii_redacted: bool,
    messages: List[Dict[str, Any]],
    stream: bool,
) -> Tuple[bool, str]:
    """Safety gate: never cache risky, personalized, tool-calling, streaming, or high-temp requests."""
    settings = get_settings()
    if stream:
        return False, "streaming_request"
    if temperature > settings.cache_max_temperature:
        return False, "high_temperature"
    if tools:
        return False, "tool_calls_requested"
    if pii_redacted:
        return False, "pii_detected"
    # Multi-turn conversations with assistant/tool history are context-sensitive.
    if any(m.get("role") in ("assistant", "tool") for m in messages):
        return False, "dynamic_conversation_context"
    # Bypass cache when user-specific order/customer/account IDs appear in the prompt.
    joined_user = " ".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
    if re.search(r"\b(?:ORD-\d+|cust_\w+|user_\w+|acct_\w+|txn_\w+)\b", joined_user, re.IGNORECASE):
        return False, "user_specific_identifier"
    return True, "eligible"


def extract_query_and_system(messages: List[Dict[str, Any]]) -> Tuple[str, str]:
    system_parts = [str(m.get("content") or "") for m in messages if m.get("role") == "system"]
    user_parts = [str(m.get("content") or "") for m in messages if m.get("role") == "user"]
    return " ".join(user_parts).strip(), "\n".join(system_parts).strip()


async def lookup_cache(
    db: AsyncSession,
    team_id: str,
    partition_key: str,
    query_text: str,
    threshold: Optional[float] = None,
) -> Optional[Tuple[CacheEntry, float]]:
    if not query_text:
        return None
    sim_threshold = threshold if threshold is not None else get_settings().cache_similarity_threshold
    now = datetime.now(timezone.utc)
    query_vec = compute_embedding(query_text)

    stmt = (
        select(CacheEntry)
        .where(
            CacheEntry.team_id == team_id,
            CacheEntry.partition_key == partition_key,
            CacheEntry.expires_at > now,
        )
        .order_by(CacheEntry.created_at.desc())
        .limit(100)
    )
    entries = (await db.execute(stmt)).scalars().all()
    best_entry: Optional[CacheEntry] = None
    best_score = -1.0

    for entry in entries:
        score = cosine_similarity(query_vec, entry.embedding or [])
        if score > best_score:
            best_score = score
            best_entry = entry

    if best_entry is not None and best_score >= sim_threshold:
        best_entry.hit_count += 1
        return best_entry, round(best_score, 4)
    return None


async def store_cache(
    db: AsyncSession,
    team_id: str,
    partition_key: str,
    prompt_version: str,
    routing_policy: str,
    query_text_redacted: str,
    response_payload: Dict[str, Any],
    provider: str,
    model: str,
    ttl_seconds: Optional[int] = None,
) -> CacheEntry:
    ttl = ttl_seconds if ttl_seconds is not None else get_settings().cache_ttl_seconds
    entry = CacheEntry(
        team_id=team_id,
        partition_key=partition_key,
        prompt_version=prompt_version,
        routing_policy=routing_policy,
        query_text_redacted=query_text_redacted[:1000],
        embedding=compute_embedding(query_text_redacted),
        response_payload=response_payload,
        provider=provider,
        model=model,
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=ttl),
    )
    db.add(entry)
    return entry


async def invalidate_team_cache(db: AsyncSession, team_id: Optional[str] = None) -> int:
    stmt = delete(CacheEntry)
    if team_id:
        stmt = stmt.where(CacheEntry.team_id == team_id)
    result = await db.execute(stmt)
    await db.commit()
    return int(result.rowcount or 0)
