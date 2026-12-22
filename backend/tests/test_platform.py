"""Comprehensive automated test suite for Tomato AI Platform.

Covers M1–M8, mandatory evaluation contracts (Section 15), and Bonus MCP tools.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import uuid

import httpx
import pytest
import pytest_asyncio

# Isolate test DB and Redis Streams per session so pytest never collides with live Docker workers
_TEST_DB_FD, _TEST_DB_PATH = tempfile.mkstemp(suffix=".db")
os.close(_TEST_DB_FD)
_TEST_STREAM_ID = uuid.uuid4().hex[:8]
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TEST_DB_PATH}"
os.environ["DATABASE_SYNC_URL"] = f"sqlite:///{_TEST_DB_PATH}"
os.environ["ENABLE_EVAL_HOOKS"] = "true"
os.environ["ALLOW_MOCK_PROVIDERS"] = "true"
os.environ["GEMINI_API_KEY"] = ""
os.environ["GROQ_API_KEY"] = ""
os.environ["REDIS_FALLBACK_IN_MEMORY"] = "true"
os.environ["ENABLE_IN_PROCESS_TRACE_CONSUMER"] = "false"
os.environ["TRACE_STREAM_NAME"] = f"tomato:traces:pytest-{_TEST_STREAM_ID}"
os.environ["TRACE_CONSUMER_GROUP"] = f"tomato-pytest-workers-{_TEST_STREAM_ID}"

from backend.config import get_settings
from backend.database.seed import seed_database
from backend.database.session import dispose_engine, get_session_factory, init_db
from backend.main import app
from backend.middleware.guardrails import check_blocked_topics, redact_text, validate_json_output
from backend.redis_client import redis_client
from backend.routing.circuit_breaker import CircuitBreakerManager, CircuitState
from backend.tracing.pipeline import flush_traces_once
from mcp_server.server import get_provider_health, get_top_spending_team, promote_prompt

get_settings.cache_clear()


@pytest_asyncio.fixture(scope="session", autouse=True)
async def setup_test_env():
    await init_db()
    factory = get_session_factory()
    async with factory() as session:
        await seed_database(session)
    await redis_client.connect()
    yield
    await redis_client.close()
    await dispose_engine()
    if os.path.exists(_TEST_DB_PATH):
        try:
            os.remove(_TEST_DB_PATH)
        except OSError:
            pass


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c


# --- Health & Mandatory Eval Contracts ---

@pytest.mark.asyncio
async def test_health_and_ready(client: httpx.AsyncClient):
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    ready = await client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["ready"] is True


@pytest.mark.asyncio
async def test_eval_providers_contract(client: httpx.AsyncClient):
    r = await client.get("/api/eval/providers")
    assert r.status_code == 200
    body = r.json()
    assert "providers" in body
    assert "gemini" in body["providers"]
    assert "groq" in body["providers"]


@pytest.mark.asyncio
async def test_eval_team_creation_and_auth(client: httpx.AsyncClient):
    r = await client.post("/api/eval/team", json={"rpm": 60, "budget_inr": 500, "blocked_topics": ["gambling"]})
    assert r.status_code == 200
    api_key = r.json()["api_key"]
    assert api_key.startswith("sk-tomato-")

    # Unauthorized request must fail with 401
    bad = await client.post(
        "/v1/chat/completions",
        json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert bad.status_code == 401

    # Authorized request works immediately
    ok = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"model": "auto", "messages": [{"role": "user", "content": "Hello Tomato gateway"}]},
    )
    assert ok.status_code == 200
    data = ok.json()
    assert data["object"] == "chat.completion"
    assert len(data["choices"]) == 1
    assert data["usage"]["total_tokens"] > 0


# --- M1 Streaming & Unknown Model Routing ---

@pytest.mark.asyncio
async def test_unknown_model_routes_via_policy(client: httpx.AsyncClient):
    team = await client.post("/api/eval/team", json={"rpm": 60})
    api_key = team.json()["api_key"]

    r = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"model": "nonexistent-model-999", "messages": [{"role": "user", "content": "Test auto route"}]},
    )
    assert r.status_code == 200
    assert r.headers.get("X-Tomato-Provider") in ("gemini", "groq")


@pytest.mark.asyncio
async def test_streaming_sse_response(client: httpx.AsyncClient):
    team = await client.post("/api/eval/team", json={"rpm": 60})
    api_key = team.json()["api_key"]

    async with client.stream(
        "POST",
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": "auto",
            "stream": True,
            "messages": [{"role": "user", "content": "Stream hello world"}],
        },
    ) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        assert "X-Tomato-Gateway-Overhead-Ms" in resp.headers
        assert "X-Tomato-Upstream-Setup-Ms" in resp.headers
        assert float(resp.headers["X-Tomato-Gateway-Overhead-Ms"]) >= 0.0
        assert float(resp.headers["X-Tomato-Upstream-Setup-Ms"]) >= 0.0
        lines = [line async for line in resp.aiter_lines() if line.strip()]
        assert any(line.startswith("data:") for line in lines)
        assert lines[-1] == "data: [DONE]"


# --- M2 Chaos Fallback & Circuit Breaker ---

@pytest.mark.asyncio
async def test_chaos_header_routes_away_without_global_disable(client: httpx.AsyncClient):
    team = await client.post("/api/eval/team", json={"rpm": 60})
    api_key = team.json()["api_key"]

    # Force Gemini failure for THIS request only
    r1 = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "X-Tomato-Chaos": "fail-provider=gemini"},
        json={"model": "auto", "temperature": 0.8, "messages": [{"role": "user", "content": "Chaos test"}]},
    )
    assert r1.status_code == 200
    assert r1.headers.get("X-Tomato-Provider") == "groq"
    assert r1.headers.get("X-Tomato-Fallback") == "true"

    # Subsequent request without chaos header can still use Gemini!
    r2 = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"model": "auto", "temperature": 0.8, "messages": [{"role": "user", "content": "Normal after chaos"}]},
    )
    assert r2.status_code == 200
    assert r2.headers.get("X-Tomato-Provider") == "gemini"


@pytest.mark.asyncio
async def test_circuit_breaker_transitions():
    cb = CircuitBreakerManager()
    assert await cb.allow_request("test_p") is True
    for _ in range(3):
        await cb.record_failure("test_p", "500 error")
    st = await cb.get_status("test_p")
    assert st["state"] == CircuitState.OPEN.value
    assert await cb.allow_request("test_p") is False
    await cb.reset("test_p")
    assert (await cb.get_status("test_p"))["state"] == CircuitState.CLOSED.value


# --- M3 Rate Limiting & Budgets ---

@pytest.mark.asyncio
async def test_rpm_limit_enforcement(client: httpx.AsyncClient):
    team = await client.post("/api/eval/team", json={"rpm": 2, "budget_inr": 500})
    api_key = team.json()["api_key"]
    headers = {"Authorization": f"Bearer {api_key}"}

    r1 = await client.post("/v1/chat/completions", headers=headers, json={"model": "auto", "temperature": 0.9, "messages": [{"role": "user", "content": "a"}]})
    r2 = await client.post("/v1/chat/completions", headers=headers, json={"model": "auto", "temperature": 0.9, "messages": [{"role": "user", "content": "b"}]})
    r3 = await client.post("/v1/chat/completions", headers=headers, json={"model": "auto", "temperature": 0.9, "messages": [{"role": "user", "content": "c"}]})
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429


# --- M4 Semantic Cache ---

@pytest.mark.asyncio
async def test_semantic_cache_hit_and_isolation(client: httpx.AsyncClient):
    t1 = (await client.post("/api/eval/team", json={"rpm": 60})).json()["api_key"]
    t2 = (await client.post("/api/eval/team", json={"rpm": 60})).json()["api_key"]
    msg = [{"role": "user", "content": "What is Tomato refund policy for missing items?"}]

    # First call for team 1 -> MISS
    r1 = await client.post("/v1/chat/completions", headers={"Authorization": f"Bearer {t1}"}, json={"model": "auto", "temperature": 0.0, "messages": msg})
    assert r1.status_code == 200
    assert r1.headers.get("X-Tomato-Cache") == "MISS"

    # Second identical call for team 1 -> HIT
    r2 = await client.post("/v1/chat/completions", headers={"Authorization": f"Bearer {t1}"}, json={"model": "auto", "temperature": 0.0, "messages": msg})
    assert r2.status_code == 200
    assert r2.headers.get("X-Tomato-Cache") == "HIT"

    # Team 2 must NOT receive Team 1's cached response -> MISS
    r3 = await client.post("/v1/chat/completions", headers={"Authorization": f"Bearer {t2}"}, json={"model": "auto", "temperature": 0.0, "messages": msg})
    assert r3.status_code == 200
    assert r3.headers.get("X-Tomato-Cache") == "MISS"

    # Request containing PII must NEVER hit/store cache
    r_pii = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {t1}"},
        json={"model": "auto", "temperature": 0.0, "messages": [{"role": "user", "content": "Call me at 9876543210 about my order"}]},
    )
    assert r_pii.status_code == 200
    assert r_pii.headers.get("X-Tomato-Cache") == "MISS"


# --- M5 Guardrails (PII, Blocked Topics, JSON Schema) ---

def test_pii_redaction_patterns():
    res = redact_text("Phone 9876543210, email user@example.com, Aadhaar 2345 6789 0123, PAN ABCDE1234F")
    assert res.redacted is True
    assert "[PHONE_REDACTED]" in res.text
    assert "[EMAIL_REDACTED]" in res.text
    assert "[AADHAAR_REDACTED]" in res.text
    assert "[PAN_REDACTED]" in res.text
    assert "9876543210" not in res.text
    assert "ABCDE1234F" not in res.text


def test_hindi_pii_redaction():
    res = redact_text("मेरा फोन नंबर 9876543210 है")
    assert res.redacted is True
    assert "[PHONE_REDACTED]" in res.text


def test_blocked_topic_check():
    hit = check_blocked_topics([{"role": "user", "content": "How to win at online gambling?"}], ["gambling"])
    assert hit == "gambling"


@pytest.mark.asyncio
async def test_blocked_topic_returns_403(client: httpx.AsyncClient):
    api_key = (await client.post("/api/eval/team", json={"blocked_topics": ["gambling"]})).json()["api_key"]
    r = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"model": "auto", "messages": [{"role": "user", "content": "Best gambling tips please"}]},
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "blocked_topic"


def test_json_schema_validation():
    schema = {"type": "object", "required": ["status", "eligible"], "properties": {"status": {"type": "string"}, "eligible": {"type": "boolean"}}}
    ok, err, parsed = validate_json_output('{"status": "ok", "eligible": true}', schema)
    assert ok is True
    assert err is None
    assert parsed["eligible"] is True

    bad, bad_err, _ = validate_json_output('{"status": "ok"}', schema)
    assert bad is False
    assert "eligible" in (bad_err or "")


# --- M6 Prompt Registry & Evaluations ---

@pytest.mark.asyncio
async def test_prompt_registry_and_eval_run(client: httpx.AsyncClient):
    prompts = (await client.get("/api/prompts")).json()
    assert len(prompts) >= 1
    tmpl_id = prompts[0]["id"]

    # Promote v1, verify atomic update, then restore v2
    p1 = await client.post(f"/api/prompts/{tmpl_id}/promote/1")
    assert p1.status_code == 200
    assert p1.json()["active_version_number"] == 1

    p2 = await client.post(f"/api/prompts/{tmpl_id}/promote/2")
    assert p2.status_code == 200
    assert p2.json()["active_version_number"] == 2

    datasets = (await client.get("/api/evaluations/datasets")).json()
    eval_resp = await client.post(
        "/api/evaluations/runs",
        json={
            "name": "Pytest Eval Matrix",
            "dataset_id": datasets[0]["id"],
            "prompt_template_id": tmpl_id,
            "prompt_versions": [1, 2],
            "models": ["gemini-2.0-flash", "llama-3.3-70b-versatile"],
        },
    )
    assert eval_resp.status_code == 201
    assert eval_resp.json()["status"] == "completed"
    assert len(eval_resp.json()["summary"]["comparisons"]) == 4


# --- M7 Async Trace Flush ---

@pytest.mark.asyncio
async def test_async_trace_pipeline_persists(client: httpx.AsyncClient):
    from backend.tracing.pipeline import enqueue_trace

    req_id = f"req_pytest_{uuid.uuid4().hex[:12]}"
    await enqueue_trace(
        {
            "request_id": req_id,
            "team_id": "team_refund_ops",
            "team_name": "Refund Operations",
            "selected_route": "cheapest",
            "selected_provider": "groq",
            "model": "openai/gpt-oss-120b",
            "input_tokens": 12,
            "output_tokens": 8,
            "total_tokens": 20,
            "cost_inr": 0.0011,
            "latency_ms": 42.5,
            "gateway_overhead_ms": 4.2,
            "status_code": 200,
            "status": "success",
        }
    )

    saved = await flush_traces_once(consumer_name="pytest-worker", count=200)
    assert saved >= 1
    traces = (await client.get("/api/traces")).json()
    assert len(traces) >= 1
    assert any(t["request_id"] == req_id for t in traces)


# --- M8 Refund Agent (Gateway-Only) ---

@pytest.mark.asyncio
async def test_refund_agent_end_to_end(client: httpx.AsyncClient):
    # Step 1: Ask agent to check ORD-1001 eligibility
    r1 = await client.post(
        "/api/agent/chat",
        json={"message": "Missing items in order ORD-1001, can I get a refund?", "order_id": "ORD-1001"},
    )
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["mock_environment"] is True
    assert len(b1["trace_ids"]) >= 1
    tool_names = [tc["tool"] for tc in b1["tool_calls"]]
    assert "get_order" in tool_names
    assert "check_eligibility" in tool_names

    # Step 2: Confirm simulated refund
    r2 = await client.post(
        "/api/agent/chat",
        json={
            "message": "Yes, please confirm and proceed with the refund for ORD-1001",
            "order_id": "ORD-1001",
            "confirm_refund": True,
        },
    )
    assert r2.status_code == 200
    refunds = (await client.get("/api/agent/refunds")).json()
    assert any(rf["order_id"] == "ORD-1001" and rf["is_mock_environment"] is True for rf in refunds)


# --- Bonus MCP Server Tools ---

@pytest.mark.asyncio
async def test_mcp_server_tools():
    health = await get_provider_health()
    assert len(health["providers"]) >= 2

    top = await get_top_spending_team(days=30)
    assert "period_days" in top

    promo = await promote_prompt("refund-resolution-system", 2)
    assert promo["promoted"] is True


# --- Foreign-Key Safe & Idempotent Seeding (PostgreSQL parity via PRAGMA foreign_keys=ON) ---

@pytest.mark.asyncio
async def test_seed_strict_foreign_keys_and_idempotency():
    from sqlalchemy import event, select, text
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from backend.database.base import Base
    from backend.database.models import MockCustomer, MockOrder, PromptTemplate, PromptVersion, Team

    fd, db_path = tempfile.mkstemp(suffix="_fk_seed.db")
    os.close(fd)
    eng = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    @event.listens_for(eng.sync_engine, "connect")
    def _enable_sqlite_fk(dbapi_conn, _conn_rec):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    try:
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        sm = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

        # Simulate a non-empty teams table where team_refund_ops does NOT yet exist
        async with sm() as s:
            s.add(Team(id="team_existing_custom", name="Preexisting Custom Team"))
            await s.commit()

        # First seed must create team_refund_ops BEFORE prompt_templates without FK errors
        async with sm() as s:
            await seed_database(s)

        # Repeated seed must be completely idempotent with zero duplicates
        async with sm() as s:
            await seed_database(s)

        async with sm() as s:
            teams = (await s.execute(select(Team))).scalars().all()
            team_ids = {t.id for t in teams}
            assert "team_existing_custom" in team_ids
            assert "team_refund_ops" in team_ids
            assert "team_checkout" in team_ids
            assert "team_growth" in team_ids
            assert len(teams) == 4

            prompts = (await s.execute(select(PromptTemplate))).scalars().all()
            assert len(prompts) == 1
            assert prompts[0].team_id == "team_refund_ops"

            versions = (await s.execute(select(PromptVersion))).scalars().all()
            assert len(versions) == 2

            customers = (await s.execute(select(MockCustomer))).scalars().all()
            orders = (await s.execute(select(MockOrder))).scalars().all()
            assert len(customers) == 4
            assert len(orders) == 4
    finally:
        await eng.dispose()
        if os.path.exists(db_path):
            os.remove(db_path)


# --- True Gateway Overhead Accounting (fallback latency must NOT pollute gateway_overhead_ms) ---

@pytest.mark.asyncio
async def test_gateway_overhead_excludes_failed_fallback_time(client: httpx.AsyncClient):
    team = await client.post("/api/eval/team", json={"rpm": 60})
    api_key = team.json()["api_key"]

    r = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "X-Tomato-Chaos": "fail-provider=gemini"},
        json={"model": "auto", "temperature": 0.7, "messages": [{"role": "user", "content": "Timing check"}]},
    )
    assert r.status_code == 200
    assert r.headers.get("X-Tomato-Fallback") == "true"
    assert "X-Tomato-Gateway-Overhead-Ms" in r.headers
    assert "X-Tomato-Provider-Latency-Ms" in r.headers
    assert "X-Tomato-Upstream-Total-Ms" in r.headers
    assert "X-Tomato-Fallback-Ms" in r.headers

    gw_overhead = float(r.headers["X-Tomato-Gateway-Overhead-Ms"])
    assert gw_overhead < 250.0  # True gateway overhead stays well under 250 ms in local test env
