"""Centralized environment-based configuration for Tomato AI Platform."""

from functools import lru_cache
from typing import List, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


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

    # Mandatory evaluation hooks
    enable_eval_hooks: bool = True

    # Database (defaults to SQLite for zero-friction local dev; override with PostgreSQL+pgvector)
    database_url: str = "sqlite+aiosqlite:///./tomato_ai.db"
    database_sync_url: str = "sqlite:///./tomato_ai.db"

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
