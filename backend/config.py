"""Centralized environment-based configuration for Tomato AI Platform."""

from functools import lru_cache
from typing import List, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def normalize_async_database_url(url: str) -> str:
    """Normalize PostgreSQL URLs for asyncpg without dropping existing query parameters.

    - Converts postgresql:// or postgres:// -> postgresql+asyncpg://
    - Converts sslmode=require -> ssl=require (asyncpg expects 'ssl', not 'sslmode')
    - Drops channel_binding if present (unsupported by asyncpg URL parser)
    """
    raw = (url or "").strip()
    if raw.startswith("sqlite"):
        return raw
    if raw.startswith("postgres://"):
        raw = "postgresql+asyncpg://" + raw[len("postgres://") :]
    elif raw.startswith("postgresql://"):
        raw = "postgresql+asyncpg://" + raw[len("postgresql://") :]

    parts = urlsplit(raw)
    if not parts.query:
        return raw
    params = []
    has_ssl = False
    for k, v in parse_qsl(parts.query, keep_blank_values=True):
        kl = k.lower()
        if kl == "sslmode":
            if v.lower() in ("require", "verify-ca", "verify-full", "prefer") and not has_ssl:
                params.append(("ssl", "require"))
                has_ssl = True
            elif v.lower() == "disable" and not has_ssl:
                params.append(("ssl", "disable"))
                has_ssl = True
            continue
        if kl == "ssl":
            has_ssl = True
        if kl == "channel_binding":
            continue
        params.append((k, v))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_env: str = "development"
    app_name: str = "Tomato AI Platform"
    debug: bool = False
    log_level: str = "INFO"
    secret_key: str = "tomato-dev-secret-key-change-in-production"
    encryption_key: str = ""
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # Admin auth
    admin_api_key: str = "sk-tomato-admin-dev"
    admin_session_ttl_seconds: int = 86400
    admin_cookie_name: str = "tomato_admin_session"

    # Mandatory evaluation hooks
    enable_eval_hooks: bool = True

    # Database (defaults to SQLite for zero-friction local dev; override with PostgreSQL+pgvector)
    database_url: str = "sqlite+aiosqlite:///./tomato_ai.db"
    database_sync_url: str = "sqlite:///./tomato_ai.db"
    db_pool_size: int = 5
    db_max_overflow: int = 10

    # Redis
    redis_url: str = "redis://localhost:6379/0"
    redis_fallback_in_memory: bool = True

    # LLM Providers
    gemini_api_key: str = ""
    groq_api_key: str = ""
    allow_mock_providers: bool = True
    allow_mock_fallback: Optional[bool] = None

    @property
    def mock_fallback_enabled(self) -> bool:
        if self.allow_mock_fallback is not None:
            return self.allow_mock_fallback
        return self.allow_mock_providers

    gemini_model: str = "gemini-flash-latest"
    groq_model: str = "openai/gpt-oss-120b"

    # Pricing in INR per 1M tokens
    usd_to_inr_rate: float = 84.50
    gemini_input_price: float = 8.45
    gemini_output_price: float = 33.80
    groq_input_price: float = 49.85
    groq_output_price: float = 66.75

    # Routing & Resilience
    default_routing_policy: str = "cheapest"
    provider_timeout_seconds: float = 20.0
    provider_connect_timeout_seconds: float = 5.0
    provider_read_timeout_seconds: float = 20.0
    max_retries: int = 2
    retry_base_delay_seconds: float = 0.25
    retry_jitter_ratio: float = 0.25
    max_request_retry_budget_seconds: float = 12.0
    circuit_breaker_failure_threshold: int = 3
    circuit_breaker_recovery_seconds: float = 30.0
    circuit_breaker_half_open_probes: int = 1

    # Semantic Cache
    embedding_model: str = "text-embedding-004"
    embedding_dimensions: int = 64
    cache_similarity_threshold: float = 0.92
    cache_ttl_seconds: int = 3600
    cache_max_temperature: float = 0.3

    # Guardrails
    guardrails_max_schema_repairs: int = 1
    guardrails_enable_hindi_pii: bool = True

    # Tracing Pipeline
    trace_stream_name: str = "tomato:traces"
    trace_consumer_group: str = "tomato-trace-workers"
    trace_worker_batch_size: int = 50
    enable_in_process_trace_consumer: bool = True
    # Set to e.g. 30 on Upstash Free or set ENABLE_IN_PROCESS_TRACE_CONSUMER=false to save commands.
    trace_poll_interval_seconds: float = 0.4

    @property
    def cors_origin_list(self) -> List[str]:
        if self.cors_origins.strip() == "*":
            return ["*"]
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def is_postgres(self) -> bool:
        return "postgres" in self.database_url


@lru_cache()
def get_settings() -> Settings:
    return Settings()
