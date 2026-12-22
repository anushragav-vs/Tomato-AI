# Tomato AI Platform

**The LLM Gateway 40 Teams Ship On**  
*India AI Open – Round 2 | AI Engineer – Scale*

Tomato AI Platform is a multi-service, production-oriented AI infrastructure gateway that centralizes model routing, automatic failover, circuit breaking, per-team API keys & atomic budgets, semantic caching, PII redaction, blocked-topic guardrails, prompt versioning, automated evaluations, asynchronous tracing, a gateway-only refund-resolution agent, and a bonus MCP server behind one OpenAI-compatible API.

---

## Architecture

```mermaid
flowchart LR
    Client["40 Product Teams / SDKs"] --> GW["FastAPI Gateway (/v1/chat/completions)"]
    Agent["Tomato Refund Agent"] --> GW
    UI["Next.js Admin Dashboard"] --> CP["Control Plane API (/api/*)"]
    MCP["Bonus MCP Server"] --> DB[(PostgreSQL + pgvector)]

    GW --> RL["Redis Rate Limiter & Atomic Budgets"]
    GW --> GR["Guardrails (PII, Blocked Topics, JSON Schema)"]
    GW --> SC["Partitioned Semantic Cache (pgvector)"]
    GW --> RT["Router + Circuit Breaker + Chaos Header"]
    RT --> G["Google Gemini API"]
    RT --> Q["Groq Cloud API"]
    GW -. "Non-blocking XADD" .-> RS["Redis Streams (tomato:traces)"]
    RS --> TW["Trace Worker"]
    TW --> DB
    CP --> DB
```

---

## Features Implemented

| Module | Capability |
|---|---|
| **M1 Gateway** | OpenAI-compatible `POST /v1/chat/completions`, Bearer auth, SSE streaming (`stream: true`), tool/function calling, normalized Gemini & Groq adapters, usage reporting. |
| **M2 Routing & Resilience** | `cheapest`, `fastest`, `best_quality` policies, A/B split routing, retries with exponential backoff (429/5xx/timeouts), `CLOSED`/`OPEN`/`HALF_OPEN` circuit breaker, request-scoped `X-Tomato-Chaos: fail-provider=<name>`. |
| **M3 Teams & Budgets** | Multi-tenant teams, SHA-256 hashed API keys, per-key sliding-window RPM limiting, atomic per-team token & INR budgets in Redis (Lua script) with reconciliation. |
| **M4 Semantic Cache** | Cosine similarity search partitioned by `(team_id, prompt_version, routing_policy, system_prompt, tools, response_format)` with safety bypass for high temperature, tools, streaming, multi-turn history, and PII. |
| **M5 Guardrails** | PII detection & redaction (Indian/international phone, email, Aadhaar-like, PAN-like, plus Hindi labels), blocked-topic HTTP 403 enforcement, JSON-schema validation with bounded single repair attempt. |
| **M6 Prompts & Evals** | Versioned prompt registry, `{{variable}}` safe interpolation, atomic promotion/rollback without redeployment, evaluation runner comparing prompt versions × models on accuracy, latency, and INR cost. |
| **M7 Observability** | Non-blocking Redis Streams trace pipeline, background trace worker, p50/p95 latency, error rate, spend by team, provider share, cache hit rate, fallback stats, PII counters. |
| **M8 Refund Agent** | Mock orders DB with `get_order`, `check_eligibility`, `issue_refund` tools, confirmation gate before irreversible refunds, routes 100% of LLM calls through `/v1/chat/completions`. |
| **G1 Admin UI** | Dark futuristic Next.js 15 + React + TypeScript + Tailwind + Recharts console with all 13 navigation pages wired to live APIs. |
| **G2 Load Testing** | `scripts/load_test.py` (50 concurrent streaming requests) and `scripts/locustfile.py`. |
| **Bonus MCP** | `mcp_server/server.py` exposing `get_top_spending_team`, `get_provider_health`, and `promote_prompt`. |

---

## Mandatory Automated Test Contracts (`ENABLE_EVAL_HOOKS=true`)

- `POST /api/eval/team` — accepts optional `{ "rpm", "budget_inr", "blocked_topics" }` and returns `{ "api_key": "sk-tomato-..." }`.
- `GET /api/eval/providers` — returns `{ "providers": ["gemini", "groq"] }`.
- Unknown model names (including `"model": "auto"`) resolve via the team's active routing policy instead of returning HTTP 400.
- `X-Tomato-Chaos: fail-provider=gemini` simulates failure **for that request only** and falls back to Groq.

---

## Quick Start (Local Development)

### 1. Backend
```bash
pip install -r requirements.txt
cp .env.example .env
# Optional: set GEMINI_API_KEY and GROQ_API_KEY for live inference
uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
```

### 2. Frontend
```bash
cd frontend
npm install
npm run dev
```

### 3. Docker Compose (Production Stack: PostgreSQL+pgvector, Redis, Backend, Workers, Frontend)
```bash
docker compose -f infrastructure/docker-compose.yml up --build
```

---

## Example `curl` Commands

```bash
# 1. Create an evaluation team
curl -X POST http://localhost:8000/api/eval/team \
  -H "Content-Type: application/json" \
  -d '{"rpm": 60, "budget_inr": 500, "blocked_topics": ["gambling"]}'

# 2. List configured providers
curl http://localhost:8000/api/eval/providers

# 3. Chat completion (auto routing)
curl -X POST http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer sk-tomato-YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model": "auto", "messages": [{"role": "user", "content": "Hello from Tomato"}]}'

# 4. Streaming SSE completion
curl -N -X POST http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer sk-tomato-YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model": "auto", "stream": true, "messages": [{"role": "user", "content": "Stream test"}]}'

# 5. Request-scoped Chaos Fallback
curl -X POST http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer sk-tomato-YOUR_KEY" \
  -H "X-Tomato-Chaos: fail-provider=gemini" \
  -H "Content-Type: application/json" \
  -d '{"model": "auto", "messages": [{"role": "user", "content": "Test fallback to Groq"}]}'
```

---

## Testing & Load Benchmarking

```bash
# Automated test suite
pytest -v

# 50 concurrent streaming benchmark (live server)
python scripts/load_test.py --base-url http://127.0.0.1:8000 --concurrency 50

# In-process ASGI benchmark (gateway overhead without network jitter)
python -m scripts.load_test --in-process --concurrency 50
```

### Measured Benchmark Results (Actual Docker PostgreSQL + Redis Stack)

50 concurrent SSE streams (`python scripts/load_test.py --base-url http://localhost:8000 --concurrency 50`), mock providers to isolate gateway overhead from external free-tier rate limits, single Uvicorn worker:

| Optimization Stage | Succeeded / Failed | Throughput | Wall Time | **p50 Gateway Overhead** | **p95 Gateway Overhead** | Missing Headers | **`g2_target_met` (<50 ms)** |
|---|---|---|---|---|---|---|---|
| Baseline (4 PG queries/req) | 50 / 0 | 45.35 RPS | 1.103 s | 173.06 ms | 296.08 ms | 0 | `false` |
| + Hot-Path Config Cache (1 PG query/req) | 50 / 0 | 58.78 RPS | 0.851 s | 44.26 ms | 171.69 ms | 0 | `false` |
| **+ Revocation-Safe Redis Auth Cache (0 PG queries/req)** | **50 / 0** | **69.16 RPS** | **0.723 s** | **11.20 ms** | **17.99 ms** | **0** | **`true`** |

- **p95 gateway overhead reduced 16.5×** (`296.08 ms` → **`17.99 ms`**, 2.8× under the 50 ms target).
- **Automated tests**: `python -m pytest -v` → **28 / 28 passed** against live Docker Redis.
- **Docker Compose**: All **6 / 6 services healthy** (`tomato-postgres`, `tomato-redis`, `tomato-backend`, `tomato-trace-worker`, `tomato-eval-worker`, `tomato-frontend`, 0 restarts).
- **Live Free-Tier Upstream Note**: Firing 50 simultaneous *real* calls against free-tier Gemini + Groq exhausts upstream RPM/TPM caps (2/50 ok, 48/50 circuit-breaker protected). Single live requests verified with `mock=false`: Groq `gateway_overhead = 30.14 ms`, chaos fallback (`fail-provider=gemini` → Groq) `gateway_overhead = 42.66 ms`.

---

## Architecture Deep Dive

### (a) Where the Hot Path Ends
The synchronous gateway request path (`POST /v1/chat/completions`) ends immediately after:
1. API key SHA-256 lookup + Redis sliding-window RPM check + Redis atomic budget reservation.
2. Guardrails (blocked-topic check + PII redaction) + partitioned semantic cache lookup.
3. Upstream LLM request (or SSE stream) and response return to the caller.

Everything slow — **observability trace persistence, dashboard aggregations, and evaluation scoring** — runs strictly off the hot path via non-blocking Redis Streams `XADD` consumed asynchronously by `workers/trace_worker.py`.

### (b) How the Circuit Breaker Opens and Closes
- **CLOSED**: Normal routing. Failures increment `consecutive_failures` (including simulated `X-Tomato-Chaos: fail-provider=<name>` 503 failures).
- **OPEN**: Trips when `consecutive_failures >= CIRCUIT_BREAKER_FAILURE_THRESHOLD` (default `3`). Traffic bypasses the failing provider immediately and routes to the next healthy candidate.
- **HALF_OPEN**: After `CIRCUIT_BREAKER_RECOVERY_SECONDS` (default `30s`), allows `CIRCUIT_BREAKER_HALF_OPEN_PROBES` (default `1`) probe request. A success resets the circuit to `CLOSED`; a failure immediately re-opens it to `OPEN`.

### (c) How Cache Poisoning / Wrong Answers Are Prevented
Every semantic cache entry is strictly partitioned by SHA-256 over:
`(team_id, prompt_version, routing_policy, system_prompt, tools, response_format)`.
In addition, the cache is **completely bypassed** when:
- `temperature > 0.3` (non-deterministic generation),
- `tools` are attached (function-calling decisions),
- `stream: true`,
- multi-turn `assistant`/`tool` history exists,
- PII was detected/redacted, or
- user-specific IDs (`ORD-*`, `cust_*`, `user_*`, `acct_*`, `txn_*`) appear in the prompt.

### (d) What Breaks First at 10× Traffic
1. **Single-writer SQLite** (dev only) serializes writes during usage reconciliation — resolved in production by PostgreSQL + `asyncpg` pooling and offloading usage inserts to the trace worker.
2. **Upstream LLM provider rate limits (429 TPM/RPM)** — mitigated by multi-provider fallback, circuit breakers, and semantic caching.
3. **In-DB Python cosine similarity scan** — at >100k cache entries per team, migrate lookup SQL to PostgreSQL `pgvector` HNSW/IVFFlat indexes.
4. **Single Redis instance** — upgrade to Redis Sentinel/Cluster and horizontally scale stateless FastAPI gateway replicas behind a load balancer.

---

## End-to-End Verification & Traffic Seeding

```bash
python scripts/verify_and_seed.py --base-url http://localhost:8000
```

Runs all mandatory eval hooks, normal completion, SSE streaming, tool calling, `X-Tomato-Chaos` fallback, PII redaction, blocked-topic rejection, JSON-schema repair, semantic cache hit, prompt `v1` vs `v2` evaluation run, and 5 realistic Refund Agent queries to populate dashboard charts.

---

## Access & Test Instructions

- **Local Docker Demo**: Start all 6 services with `docker compose --env-file .env -f infrastructure/docker-compose.yml up -d`.
  - Admin Dashboard: `http://localhost:3000`
  - Gateway & Control Plane API: `http://localhost:8000`
  - Health / Readiness: `http://localhost:8000/health` and `http://localhost:8000/ready`
- **No hardcoded user login**: Judges do **not** need personal credentials to test the local demo:
  1. Provision a real team and API key via `POST /api/eval/team` (or click **Provision Eval Key** inside the **API Gateway** Playground view in the dashboard).
  2. Pass the returned key as `Authorization: Bearer sk-tomato-...` to `POST /v1/chat/completions`.
- **Production `ADMIN_API_KEY` behavior**:
  - When `APP_ENV=development` (default local demo), the dashboard can access `/api/*` control-plane routes without manually entering `X-Admin-Key`.
  - When `APP_ENV=production`, `verify_admin_key` enforces constant-time (`secrets.compare_digest`) validation of the `X-Admin-Key` header and rejects missing/invalid keys with `HTTP 401`.
- **Never commit `.env`**: Copy `.env.example` to `.env` and supply your own `GEMINI_API_KEY` and `GROQ_API_KEY` locally. When keys are absent and `ALLOW_MOCK_PROVIDERS=true`, mock responses are explicitly tagged with `X-Tomato-Mock: true`.

---

## Feature Status Matrix

| ID | Feature | Status | Notes |
|---|---|---|---|
| **M1** | OpenAI-compatible Gateway (`POST /v1/chat/completions`, SSE, tools, 2 live providers) | **Verified** | Live `gemini-flash-latest` & `openai/gpt-oss-120b` (`mock=false`) |
| **M2** | Routing, Fallback, Retries, Circuit Breaker & `X-Tomato-Chaos` | **Verified** | `cheapest`, `fastest`, `best_quality`; jittered backoff; `Retry-After` budget cap |
| **M3** | Teams, Hashed API Keys, RPM & Atomic INR/Token Budgets | **Verified** | Redis sliding-window RPM + Lua atomic budget reserve/reconcile |
| **M4** | Partitioned Semantic Cache | **Verified** | Team/policy/prompt/tools/schema isolation; bypasses high temp, tools, PII, entity IDs |
| **M5** | Security Guardrails (PII, Blocked Topics, JSON-Schema Repair) | **Verified** | EN + Hindi PII redaction; 0 raw leaks in persisted PG traces; 1-retry schema repair |
| **M6** | Prompt Registry & Evaluations | **Verified** | Atomic promotion/rollback without redeploy; v1 vs v2 × 2 models eval runs |
| **M7** | Async Observability (Redis Streams → Trace Worker → PG) | **Verified** | Non-blocking `XADD`; p50/p95 latency, spend by team, error rate, fallbacks |
| **M8** | Tomato Refund Resolution Agent | **Verified (Mock Data)** | Gateway-only (`/v1/chat/completions`); **simulated orders & refunds only (`is_mock_environment=true`), no real payments** |
| **G1** | Next.js Admin Dashboard (13 Views) | **Verified** | Custom SVG favicon, grouped sidebar, live Recharts & 4 timing telemetry cards |
| **G2** | 50-Concurrent SSE Load Test (`p95 gateway overhead < 50 ms`) | **Verified** | **69.16 RPS, p50 = 11.20 ms, p95 = 17.99 ms** (mock providers on real Docker PG+Redis) |
| **G3** | Shadow Traffic & Comparison Report | **Not Implemented** | Optional stretch requirement |
| **Bonus** | MCP Server (5 tools via stdio JSON-RPC) | **Verified** | `get_top_spending_team`, `get_team_spend_breakdown`, `get_provider_health`, `promote_prompt`, `promote_prompt_version` |
| **Bonus** | Hindi PII Detection | **Verified** | Devanagari context-label regex patterns tested |
| **Bonus** | A/B Split Routing | **Partially Implemented** | Routing split config + UI toggle implemented; dedicated online variant cohort chart not built |

---

## AI Usage Log

This project was developed with AI engineering assistance alongside human architecture, review, and validation:

- **AI tools used**: **ChatGPT** and **Antigravity**.
- **Where AI assistance was used**:
  - Scaffolding modular FastAPI, SQLAlchemy, Redis, worker, MCP, and Next.js components.
  - Debugging Docker build issues (`requirements.txt`, `Dockerfile.frontend` missing `/app/public`, PostgreSQL FK seed ordering, container healthchecks, Next.js `HOSTNAME=0.0.0.0`).
  - Diagnosing and resolving real upstream model deprecations, Groq `json_schema` normalization, cross-loop `pytest-asyncio` Redis failures, and hot-path G2 latency bottlenecks.
  - Drafting documentation (`README.md`, `ARCHITECTURE.md`) and regression tests.
- **Human decisions, review, and verification**:
  - Defined project scope, competition constraints, architecture priorities, and live provider API key configuration (`.env`).
  - Reviewed diffs, approved incremental fixes, executed and inspected live Docker Compose runs, verified UI behavior in the browser, enforced security rules (no committed secrets, mock-vs-live transparency), and managed GitHub repository publication.

---

## Security & Known Limitations

- **PII Redaction**: Regex + Hindi context-label matching is fast and deterministic on the hot path, but **cannot guarantee 100% detection** of obfuscated, misspelled, or free-form contextual personal information. For regulated production workloads, combine with a dedicated NER/DLP classifier.
- **Mock Mode**: When `GEMINI_API_KEY` / `GROQ_API_KEY` are absent and `ALLOW_MOCK_PROVIDERS=true`, adapters return clearly tagged mock responses (`X-Tomato-Mock: true`). Mock mode is never disguised as live provider inference.
- **Refund Agent**: Strictly operates on `MockOrder` and `RefundTransaction` tables (`is_mock_environment=true`).
