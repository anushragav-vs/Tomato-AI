# Tomato AI Platform — System Architecture

**The LLM Gateway 40 Teams Ship On**  
*India AI Open – Round 2 | AI Engineer – Scale*

This document describes the actual implemented architecture, data model, hot-path vs. asynchronous boundaries, security model, caching layers, benchmark methodology, and engineering trade-offs of Tomato AI Platform, derived directly from the repository source code.

---

## 1. Complete System Architecture

```mermaid
flowchart TB
    subgraph Clients["Clients & Consumers"]
        Teams["40 Product Teams / OpenAI SDKs"]
        UI["Next.js 15 Admin Dashboard (:3000)"]
        Agent["Refund Resolution Agent"]
        MCPClient["MCP Client (stdio JSON-RPC)"]
    end

    subgraph Runtime["Docker Compose Stack (6 Healthy Services)"]
        FE["tomato-frontend<br/>Next.js Standalone (:3000)"]
        BE["tomato-backend<br/>FastAPI Gateway + Control Plane (:8000)"]
        TW["tomato-trace-worker<br/>Redis Streams Consumer"]
        EW["tomato-eval-worker<br/>Background Eval Runner"]
        PG["tomato-postgres<br/>PostgreSQL 16 + pgvector (:5432)"]
        RD["tomato-redis<br/>Redis 7 Alpine (:6379)"]
    end

    subgraph Upstreams["External LLM Providers"]
        Gemini["Google Gemini API<br/>(gemini-flash-latest)"]
        Groq["Groq Cloud API<br/>(openai/gpt-oss-120b)"]
    end

    Teams --> BE
    UI --> FE --> BE
    Agent -->|"POST /v1/chat/completions only"| BE
    MCPClient -->|"mcp_server/server.py"| PG

    BE -->|"Auth cache / RPM / Lua budgets / XADD"| RD
    BE -->|"Config miss / Cache / Control Plane / Usage"| PG
    BE -->|"HTTPS (httpx.AsyncClient)"| Gemini
    BE -->|"HTTPS (httpx.AsyncClient)"| Groq

    RD -. "XREADGROUP (tomato:traces)" .-> TW
    TW -. "Batch INSERT" .-> PG
    EW -->|"Poll pending EvaluationRun"| PG
    EW -->|"Execute eval matrix"| Gemini
    EW -->|"Execute eval matrix"| Groq
```

### Container Responsibilities (`infrastructure/docker-compose.yml`)
| Service | Image | Command / Role | Healthcheck |
|---|---|---|---|
| `tomato-postgres` | `pgvector/pgvector:pg16` | Primary relational database (15 tables) + pgvector extension | `pg_isready` |
| `tomato-redis` | `redis:7-alpine` | Rate limiting, atomic Lua budgets, auth metadata cache, trace Streams (`appendonly yes`) | `redis-cli ping` |
| `tomato-backend` | `tomato-ai-backend:latest` | FastAPI Data Plane (`/v1/chat/completions`, `/v1/models`) + Control Plane (`/api/*`) + Eval Hooks (`/api/eval/*`) | `curl -f http://localhost:8000/health` |
| `tomato-trace-worker` | `tomato-ai-backend:latest` | `python -m workers.trace_worker` — drains `tomato:traces` Redis Stream into `request_traces` | `/proc/1/cmdline` process check |
| `tomato-eval-worker` | `tomato-ai-backend:latest` | `python -m workers.eval_worker` — polls pending `evaluation_runs` rows | `/proc/1/cmdline` process check |
| `tomato-frontend` | `infrastructure-frontend` | Next.js 15 standalone admin dashboard (`HOSTNAME=0.0.0.0`, 13 views) | Node `fetch('http://127.0.0.1:3000')` |

---

## 2. Gateway Hot-Path vs. Asynchronous Work

```mermaid
sequenceDiagram
    participant C as Client
    participant G as FastAPI Gateway
    participant R as Redis
    participant M as Config Cache (15s TTL)
    participant P as Gemini / Groq
    participant TW as Trace Worker
    participant DB as PostgreSQL

    C->>G: POST /v1/chat/completions (Bearer key)
    Note over G,R: SYNCHRONOUS HOT PATH
    G->>R: GET tomato:auth:{sha256(key)}
    alt Auth cache miss or Redis error
        G->>DB: SELECT api_keys JOIN teams
        G->>R: SET tomato:auth:{sha256} (15s TTL)
    end
    G->>R: Sliding-window RPM check (ZSET)
    G->>G: Blocked-topic check & PII redaction (EN + Hindi)
    G->>M: Budget limits (token_limit, inr_limit)
    G->>R: Atomic Lua budget reserve (tokens + INR)
    G->>M: ProviderConfig + RoutingPolicy
    opt Cache-eligible request
        G->>DB: Partitioned cosine similarity lookup
    end
    G->>P: Upstream call / SSE stream (timeout + jittered retry + fallback)
    P-->>G: Completion / SSE chunks + token usage
    G-->>C: Response + X-Tomato-* timing headers

    Note over G,DB: ASYNCHRONOUS / OFF-CRITICAL-PATH
    G--)R: Non-blocking XADD tomato:traces (PII-redacted metadata)
    TW->>R: XREADGROUP batch
    TW->>DB: Bulk insert into request_traces
    TW->>R: XACK
```

### Timing Header Definitions (`backend/gateway/service.py`)
| Header | Exact Definition |
|---|---|
| `X-Tomato-Request-Id` | Unique trace identifier (`req_<16 hex>`) |
| `X-Tomato-Provider` | Winning provider (`gemini` or `groq`) |
| `X-Tomato-Route` | Active team routing policy (`cheapest`, `fastest`, `best_quality`) |
| `X-Tomato-Fallback` | `true` if a prior provider failed, tripped OPEN, or hit chaos hook |
| `X-Tomato-Cache` | `HIT` or `MISS` |
| `X-Tomato-Mock` | `true` only when keys are absent and mock fallback is enabled |
| `X-Tomato-Provider-Latency-Ms` | Winning provider's execution duration (non-streaming) |
| `X-Tomato-Upstream-Total-Ms` | Total wall-clock across all provider attempts, retries, and backoff delays |
| `X-Tomato-Upstream-Setup-Ms` | Streaming upstream setup time before first chunk |
| `X-Tomato-Fallback-Ms` | `upstream_total_ms - winning_provider_latency_ms` |
| `X-Tomato-Gateway-Overhead-Ms` | **True gateway overhead**: `total_ms - upstream_total_ms` (non-streaming) or `total_before_stream_ms - upstream_setup_ms` (streaming) |

---

## 3. Control-Plane Architecture

Control-plane endpoints live in `backend/api/control_plane.py` under `/api/*` and are guarded by `verify_admin_key`:
- **Teams & API Keys**: `GET/POST /api/teams`, `PATCH /api/teams/{team_id}`, `GET/POST /api/api-keys`, `POST /api/api-keys/{key_id}/revoke`.
- **Providers & Routing**: `GET /api/providers`, `PATCH /api/providers/{name}`, `POST /api/providers/{name}/reset-circuit`, `GET /api/routing-policies`, `PATCH /api/routing-policies/{name}`.
- **Semantic Cache**: `GET /api/cache`, `DELETE /api/cache`.
- **Prompt Registry**: `GET/POST /api/prompts`, `POST /api/prompts/{id}/versions`, `POST /api/prompts/{id}/promote/{version_number}`.
- **Evaluations**: `GET /api/evaluations/datasets`, `GET/POST /api/evaluations/runs`.
- **Observability**: `GET /api/overview` (p50, p95, error rate, spend by team, provider share, cache hit rate, fallbacks, PII redactions), `GET /api/traces`.
- **Refund Agent**: `GET /api/agent/orders`, `GET /api/agent/refunds`, `POST /api/agent/chat`.
- **Mandatory Evaluation Hooks (`ENABLE_EVAL_HOOKS=true`, `backend/api/eval_hooks.py`)**:
  - `POST /api/eval/team` → `{ "api_key": "sk-tomato-..." }`
  - `GET /api/eval/providers` → `{ "providers": ["gemini", "groq"] }`

---

## 4. Asynchronous Redis Streams Trace Pipeline

- Defined in `backend/tracing/pipeline.py` and consumed by `workers/trace_worker.py` (with an optional in-process background consumer gated by `ENABLE_IN_PROCESS_TRACE_CONSUMER`).
- Stream name: `tomato:traces` (configurable via `TRACE_STREAM_NAME`).
- Consumer group: `tomato-trace-workers` (configurable via `TRACE_CONSUMER_GROUP`).
- Gateway requests **only** execute non-blocking `XADD` with PII-redacted metadata (`enqueue_trace`).
- Workers read batches with `XREADGROUP`, persist `RequestTrace` rows into PostgreSQL, and acknowledge with `XACK`.
- **Test isolation**: `backend/tests/test_platform.py` overrides stream/group names with a per-session UUID so local pytest never collides with the live Docker `tomato-trace-worker`.

---

## 5. Evaluation Worker Lifecycle

- `backend/evaluations/runner.py` executes `prompt_versions × models × dataset.cases` matrices via `execute_with_fallback`.
- Uses safe `{{variable}}` regex substitution (`interpolate_template` — no `eval()` or Python format-string injection).
- Computes keyword-coverage accuracy (`score_response`), per-case latency (ms), and INR cost (`calculate_cost_inr`).
- `workers/eval_worker.py` polls `evaluation_runs` rows with `status == 'pending'` and writes `summary`, `results`, `status='completed'`, and `completed_at`.

---

## 6. Database Schema (All 15 Actual ORM Tables)

Defined in `backend/database/models.py` and initialized via Alembic (`backend/database/migrations/versions/001_initial.py`, which enables `CREATE EXTENSION IF NOT EXISTS vector` on PostgreSQL) and idempotent `backend/database/seed.py`.

| # | Table Name | Key Columns | Foreign Keys / Constraints | Purpose |
|---|---|---|---|---|
| 1 | `teams` | `id`, `name`, `rpm_limit`, `token_budget`, `inr_budget`, `routing_policy`, `blocked_topics` (JSON), `is_active` | `name` unique | Multi-tenant product team config |
| 2 | `api_keys` | `id`, `team_id`, `name`, `key_hash`, `key_prefix`, `rpm_limit`, `is_active`, `last_used_at` | FK `teams.id` (`CASCADE`), `key_hash` unique | SHA-256 hashed Bearer API keys (plaintext never stored) |
| 3 | `provider_configs` | `id`, `name`, `display_name`, `default_model`, `available_models` (JSON), `input_price_inr_per_1m`, `output_price_inr_per_1m`, `avg_latency_ms`, `quality_score`, `priority`, `is_enabled` | `name` unique | Configurable upstream provider catalog & INR pricing |
| 4 | `routing_policies` | `id`, `name`, `strategy`, `provider_order` (JSON), `fallback_enabled`, `ab_test_enabled`, `ab_split_ratio`, `ab_secondary_provider`, `is_default` | `name` unique | `cheapest`, `fastest`, `best_quality` & A/B split config |
| 5 | `budget_records` | `id`, `team_id`, `period`, `token_limit`, `tokens_used`, `inr_limit`, `inr_spent` | FK `teams.id` (`CASCADE`), unique `(team_id, period)` | Persistent mirror of team budget limits & usage |
| 6 | `usage_records` | `id`, `team_id`, `api_key_id`, `request_id`, `provider`, `model`, `input_tokens`, `output_tokens`, `total_tokens`, `cost_inr`, `is_estimated_usage` | FK `teams.id` (`CASCADE`) | Per-request billing/usage accounting ledger |
| 7 | `cache_entries` | `id`, `team_id`, `partition_key`, `prompt_version`, `routing_policy`, `query_text_redacted`, `embedding` (JSON), `response_payload` (JSON), `hit_count`, `expires_at` | FK `teams.id` (`CASCADE`), composite index `(team_id, partition_key)` | Partitioned semantic cache entries |
| 8 | `prompt_templates` | `id`, `team_id`, `slug`, `name`, `active_version_id`, `active_version_number` | FK `teams.id` (`SET NULL`), `slug` unique | Versioned prompt definitions |
| 9 | `prompt_versions` | `id`, `template_id`, `version_number`, `system_prompt`, `user_template`, `variables` (JSON), `change_note`, `is_active` | FK `prompt_templates.id` (`CASCADE`), unique `(template_id, version_number)` | Immutable prompt versions for comparison/rollback |
| 10 | `evaluation_datasets` | `id`, `name`, `description`, `cases` (JSON) | `name` unique | Reusable evaluation test suites |
| 11 | `evaluation_runs` | `id`, `team_id`, `name`, `dataset_id`, `prompt_template_id`, `prompt_versions` (JSON), `models` (JSON), `status`, `summary` (JSON), `results` (JSON) | FK `evaluation_datasets.id`, FK `prompt_templates.id` | Historical prompt/model evaluation matrices |
| 12 | `request_traces` | `id`, `request_id`, `team_id`, `selected_route`, `selected_provider`, `model`, `input_tokens`, `output_tokens`, `total_tokens`, `cost_inr`, `latency_ms`, `gateway_overhead_ms`, `cache_hit`, `fallback_occurred`, `pii_redacted`, `blocked_topic`, `is_mock`, `is_streaming`, `status_code`, `status`, `metadata_json` (JSON) | `request_id` unique | PII-safe observability trace records |
| 13 | `mock_customers` | `id`, `name`, `email_masked`, `phone_masked`, `tier` | PK `id` | Simulated customers for Refund Agent |
| 14 | `mock_orders` | `id`, `customer_id`, `restaurant_name`, `items` (JSON), `amount_inr`, `status`, `issue_type`, `delivered_hours_ago`, `refund_status` | FK `mock_customers.id` (`CASCADE`) | Simulated orders for Refund Agent |
| 15 | `refund_transactions` | `id`, `order_id`, `amount_inr`, `reason`, `status`, `is_mock_environment`, `trace_request_id` | FK `mock_orders.id` (`CASCADE`) | Simulated refund ledger (`is_mock_environment=true`) |

---

## 7. Redis Usage, Caching & Invalidation

| Key Pattern | Structure | Purpose | Invalidation / TTL |
|---|---|---|---|
| `tomato:rl:{api_key_id}` | ZSET | Per-key sliding-window RPM limiter | Entries pruned after 60s; key TTL 120s |
| `tomato:budget:tokens:{team_id}` | String (int) | Atomic token usage counter (Lua script) | Reconciled after every completion |
| `tomato:budget:inr:{team_id}` | String (float) | Atomic INR spend counter (Lua script) | Reconciled after every completion |
| `tomato:auth:{sha256(key)}` | JSON string | Auth metadata cache (no plaintext keys) | 15s TTL + immediate `DELETE` on key revoke or team `PATCH` |
| `tomato:traces` | Redis Stream | Async observability trace queue | `MAXLEN ~50000`, consumed by `tomato-trace-worker` |

In-process `HotPathConfigCache` (`backend/cache/config_cache.py`, 15s TTL) caches:
- `ProviderConfig` list (invalidated immediately on `PATCH /api/providers/{name}`).
- `RoutingPolicy` map (invalidated immediately on `PATCH /api/routing-policies/{name}`).
- Team budget **limits only** (`token_limit`, `inr_limit` — invalidated immediately on `PATCH /api/teams/{team_id}`). Mutable spend balances are **never** cached in process memory.

---

## 8. Authentication, Budgets, Rate Limits & Security

- **API Keys**: Generated with `secrets.token_urlsafe(24)` prefixed `sk-tomato-`, stored exclusively as SHA-256 hashes (`key_hash`) plus a short masked `key_prefix`.
- **Admin Endpoints**: `verify_admin_key` uses constant-time `secrets.compare_digest`. When `APP_ENV=production`, a missing `X-Admin-Key` header is strictly rejected with `HTTP 401`.
- **Atomic Budgets**: `_LUA_BUDGET_CHECK_AND_RESERVE` atomically checks and reserves estimated tokens + INR in Redis before calling upstream providers, preventing concurrent overspend; actual upstream usage is reconciled afterward via `adjust_budget_delta`.
- **Guardrails (`backend/middleware/guardrails.py`)**:
  - Blocked topics checked per team before upstream forwarding (`HTTP 403 policy_violation`).
  - PII detection & redaction (Indian/international phone numbers, emails, Aadhaar-like, PAN-like, plus Hindi Devanagari context labels) runs before upstream calls, logging, tracing, and caching.
  - JSON-schema validation with at most **1 bounded automatic repair retry**.
  - **Limitation**: Regex-based PII redaction is deterministic and fast but cannot guarantee 100% recall against obfuscated or contextual free-form PII.

---

## 9. Provider Routing, Fallback, Retries & Circuit Breakers

- **Strategies (`backend/routing/router.py`)**: `cheapest`, `fastest`, `best_quality`, plus optional A/B split fields on `RoutingPolicy`.
- **Unknown Models**: `"model": "auto"` or any unrecognized model ID resolves via the team's active policy (never HTTP 400).
- **Provider Adapters (`backend/providers/`)**:
  - **Gemini** (`gemini-flash-latest`): Native `generateContent` / `streamGenerateContent?alt=sse`, `usageMetadata`, `functionCall` deltas, `json_schema` normalized to `responseMimeType: "application/json"` + system instructions.
  - **Groq** (`openai/gpt-oss-120b`): OpenAI-compatible REST + SSE with `stream_options: {"include_usage": True}`, `delta.tool_calls`, `json_schema` normalized to `{"type": "json_object"}` + system instructions.
- **Timeouts & Retries**: Split `httpx.Timeout(connect=5s, read=20s, write=10s, pool=5s)`, jittered exponential backoff (`retry_jitter_ratio=0.25`), `Retry-After` parsing clamped to `max_request_retry_budget_seconds=12s`. Non-retryable `400` errors skip retries and fail over immediately.
- **Circuit Breaker (`backend/routing/circuit_breaker.py`)**: `CLOSED` → `OPEN` (after `3` consecutive failures) → `HALF_OPEN` (after `30s` recovery window, `1` probe) → `CLOSED` on success. Tracks `total_timeouts` and bounded `transition_history` (last 20 transitions).
- **Chaos Hook**: `X-Tomato-Chaos: fail-provider=<name>` simulates an upstream 503 failure, records it in the circuit breaker, and automatically falls back to the next healthy provider.

---

## 10. Semantic Cache Partitioning & Safety

- Implemented in `backend/cache/semantic_cache.py`.
- Embeddings: Deterministic L2-normalized signed-hash n-gram vectors (`EMBEDDING_DIMENSIONS=64`), zero external embedding API latency.
- Partition key: SHA-256 over `(team_id, prompt_version, routing_policy, system_prompt, tools, response_format)`.
- **Strict bypass rules** (`is_cache_eligible`): bypasses when `stream=true`, `temperature > 0.3`, `tools` are present, PII was detected/redacted, multi-turn `assistant`/`tool` history exists, or user-specific IDs (`ORD-*`, `cust_*`, `user_*`, `acct_*`, `txn_*`) appear.

---

## 11. Prompt Registry & Evaluation Lifecycle

- Prompts stored in `prompt_templates` + immutable `prompt_versions`.
- Atomic promotion (`POST /api/prompts/{template_id}/promote/{version_number}` or MCP `promote_prompt`) flips `is_active` across versions and updates `active_version_id` / `active_version_number` inside a single DB transaction — zero redeployment required.

---

## 12. Refund Agent Architecture & Mock Limitations

- Implemented in `backend/agent/refund_agent.py`.
- Tools: `get_order`, `check_eligibility`, `issue_refund`.
- **Gateway-only invariant**: Every LLM request goes exclusively through `POST /v1/chat/completions` — the agent never imports Gemini or Groq adapters directly.
- **Explicit Mock Limitation**: All reads/writes operate strictly on `mock_customers`, `mock_orders`, and `refund_transactions` (`is_mock_environment=true`). No real payment gateway is ever charged.

---

## 13. MCP Server (`mcp_server/server.py`)

Implements stdio JSON-RPC (`protocolVersion: "2024-11-05"`) exposing 5 exact tools backed by the live database:
1. `get_top_spending_team` (`days=30`)
2. `get_team_spend_breakdown` (`days=30`)
3. `get_provider_health` (`{}`)
4. `promote_prompt` (`template_slug`, `version_number`)
5. `promote_prompt_version` (alias for `promote_prompt`)

---

## 14. G2 Benchmark Methodology & Measured Results

Command run against the **actual Docker Compose PostgreSQL + Redis stack** (`single Uvicorn worker`, mock providers enabled solely to isolate gateway overhead from external free-tier rate limits):

```bash
python scripts/load_test.py --base-url http://localhost:8000 --concurrency 50
```

| Stage | Succeeded / Failed | Throughput | Wall Time | p50 Overhead | p95 Overhead | Missing Headers | `g2_target_met` |
|---|---|---|---|---|---|---|---|
| Baseline (4 PG queries/req) | 50 / 0 | 45.35 RPS | 1.103 s | 173.06 ms | 296.08 ms | 0 | `false` |
| + Config Cache (1 PG query/req) | 50 / 0 | 58.78 RPS | 0.851 s | 44.26 ms | 171.69 ms | 0 | `false` |
| **+ Redis Auth Cache (0 PG queries/req)** | **50 / 0** | **69.16 RPS** | **0.723 s** | **11.20 ms** | **17.99 ms** | **0** | **`true`** |

- **`g2_target_met`**: `true` only when `p95_gateway_overhead_ms < 50.0`, `missing_overhead_header_count == 0`, and `successful_requests == concurrency`.
- Separate single live-provider checks (`mock=false`): Groq `gateway_overhead = 30.14 ms`, chaos fallback (`fail-provider=gemini` → Groq) `gateway_overhead = 42.66 ms`.

---

## 15. Engineering Trade-offs & What Breaks First at 10× Traffic

| Decision | Benefit | Trade-off |
|---|---|---|
| In-process circuit breaker | Zero extra network hop on hot path | Not shared across multiple gateway replicas (mirror in Redis to scale horizontally) |
| Signed-hash n-gram embeddings in JSON array | Zero external embedding API latency & works on both PG and SQLite | Python-side cosine scan degrades past ~100k cache rows/team (migrate to pgvector HNSW/IVFFlat index) |
| 15s Redis auth cache with explicit invalidation | Drops G2 p95 overhead from 296 ms → 17.99 ms with instant revocation | `api_keys.last_used_at` updates on cache misses instead of every request |
| Single Uvicorn worker in Compose | Simple local competition footprint | First CPU bottleneck at >10× concurrency (scale to `--workers 4` + load balancer) |
| Regex + Hindi label PII redaction | Sub-millisecond deterministic hot-path latency | Cannot guarantee 100% recall on obfuscated or contextual PII |
| Upstream free-tier Gemini/Groq keys | Zero-cost live demo | Free-tier RPM/TPM caps saturate rapidly under concurrent load |
