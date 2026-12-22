"""Complete SQLAlchemy ORM models for Tomato AI Platform.

Supports PostgreSQL + pgvector in production and SQLite in local dev/testing.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, List, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database.base import Base, utc_now


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex
    return f"{prefix}_{raw[:16]}" if prefix else raw


# ---------------------------------------------------------------------------
# Multi-tenant Teams & API Keys
# ---------------------------------------------------------------------------

class Team(Base):
    __tablename__ = "teams"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("team"))
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    rpm_limit: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    token_budget: Mapped[int] = mapped_column(Integer, default=1_000_000, nullable=False)
    inr_budget: Mapped[float] = mapped_column(Float, default=500.0, nullable=False)
    routing_policy: Mapped[str] = mapped_column(String(32), default="cheapest", nullable=False)
    blocked_topics: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    api_keys: Mapped[List["APIKey"]] = relationship(
        back_populates="team", cascade="all, delete-orphan"
    )
    budget_records: Mapped[List["BudgetRecord"]] = relationship(
        back_populates="team", cascade="all, delete-orphan"
    )
    usage_records: Mapped[List["UsageRecord"]] = relationship(
        back_populates="team", cascade="all, delete-orphan"
    )


class APIKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("key"))
    team_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), default="Default Key", nullable=False)
    # Full API key is never stored — only SHA-256 hash and a short display prefix.
    key_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    key_prefix: Mapped[str] = mapped_column(String(32), nullable=False)
    rpm_limit: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    team: Mapped["Team"] = relationship(back_populates="api_keys")


# ---------------------------------------------------------------------------
# Provider Configuration & Routing Policies
# ---------------------------------------------------------------------------

class ProviderConfig(Base):
    __tablename__ = "provider_configs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("prov"))
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    default_model: Mapped[str] = mapped_column(String(120), nullable=False)
    available_models: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    input_price_inr_per_1m: Mapped[float] = mapped_column(Float, default=10.0, nullable=False)
    output_price_inr_per_1m: Mapped[float] = mapped_column(Float, default=30.0, nullable=False)
    avg_latency_ms: Mapped[float] = mapped_column(Float, default=450.0, nullable=False)
    quality_score: Mapped[float] = mapped_column(Float, default=8.5, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    supports_streaming: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    supports_tools: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    base_url: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class RoutingPolicy(Base):
    __tablename__ = "routing_policies"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("pol"))
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    strategy: Mapped[str] = mapped_column(String(32), nullable=False)  # cheapest | fastest | best_quality
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    provider_order: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    fallback_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    ab_test_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ab_split_ratio: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    ab_secondary_provider: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


# ---------------------------------------------------------------------------
# Budgets & Usage Accounting
# ---------------------------------------------------------------------------

class BudgetRecord(Base):
    __tablename__ = "budget_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("bgt"))
    team_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True
    )
    period: Mapped[str] = mapped_column(String(32), default="monthly", nullable=False)
    token_limit: Mapped[int] = mapped_column(Integer, default=1_000_000, nullable=False)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    inr_limit: Mapped[float] = mapped_column(Float, default=500.0, nullable=False)
    inr_spent: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    team: Mapped["Team"] = relationship(back_populates="budget_records")

    __table_args__ = (UniqueConstraint("team_id", "period", name="uq_budget_team_period"),)


class UsageRecord(Base):
    __tablename__ = "usage_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("usg"))
    team_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True
    )
    api_key_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    is_estimated_usage: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False, index=True
    )

    team: Mapped["Team"] = relationship(back_populates="usage_records")


# ---------------------------------------------------------------------------
# Semantic Cache
# ---------------------------------------------------------------------------

class CacheEntry(Base):
    __tablename__ = "cache_entries"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("cch"))
    team_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True
    )
    partition_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    prompt_version: Mapped[str] = mapped_column(String(64), default="default", nullable=False)
    routing_policy: Mapped[str] = mapped_column(String(64), default="cheapest", nullable=False)
    query_text_redacted: Mapped[str] = mapped_column(Text, nullable=False)
    # Stored as JSON float array for universal SQLite/PostgreSQL compatibility;
    # production Alembic migration also adds an indexed pgvector column on Postgres.
    embedding: Mapped[List[float]] = mapped_column(JSON, nullable=False)
    response_payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    hit_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (
        Index("ix_cache_team_partition", "team_id", "partition_key"),
    )


# ---------------------------------------------------------------------------
# Prompt Registry & Evaluations
# ---------------------------------------------------------------------------

class PromptTemplate(Base):
    __tablename__ = "prompt_templates"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("pmt"))
    team_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("teams.id", ondelete="SET NULL"), nullable=True, index=True
    )
    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    active_version_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    active_version_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    versions: Mapped[List["PromptVersion"]] = relationship(
        back_populates="template",
        cascade="all, delete-orphan",
        order_by="PromptVersion.version_number.desc()",
    )


class PromptVersion(Base):
    __tablename__ = "prompt_versions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("pv"))
    template_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("prompt_templates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    system_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    user_template: Mapped[str] = mapped_column(Text, nullable=False)
    variables: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    change_note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), default="system", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    template: Mapped["PromptTemplate"] = relationship(back_populates="versions")

    __table_args__ = (
        UniqueConstraint("template_id", "version_number", name="uq_prompt_template_version"),
    )


class EvaluationDataset(Base):
    __tablename__ = "evaluation_datasets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("ds"))
    name: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    cases: Mapped[List[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class EvaluationRun(Base):
    __tablename__ = "evaluation_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("eval"))
    team_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    dataset_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("evaluation_datasets.id", ondelete="CASCADE"), nullable=False
    )
    prompt_template_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("prompt_templates.id", ondelete="SET NULL"), nullable=True
    )
    prompt_versions: Mapped[List[int]] = mapped_column(JSON, default=list, nullable=False)
    models: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False, index=True)
    summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    results: Mapped[List[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# Observability Request Traces (persisted asynchronously by trace worker)
# ---------------------------------------------------------------------------

class RequestTrace(Base):
    __tablename__ = "request_traces"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("tr"))
    request_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    team_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    team_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    selected_route: Mapped[str] = mapped_column(String(64), default="cheapest", nullable=False)
    selected_provider: Mapped[str] = mapped_column(String(64), default="unknown", nullable=False, index=True)
    model: Mapped[str] = mapped_column(String(120), default="auto", nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    gateway_overhead_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    fallback_occurred: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    provider_failure: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    attempted_providers: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    pii_redacted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    redacted_entity_types: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    blocked_topic: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_streaming: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    prompt_version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    status_code: Mapped[int] = mapped_column(Integer, default=200, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), default="success", nullable=False, index=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Only redacted metadata is ever stored here.
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False, index=True
    )


# ---------------------------------------------------------------------------
# Tomato Refund Resolution Agent — Mock Orders Environment
# ---------------------------------------------------------------------------

class MockCustomer(Base):
    __tablename__ = "mock_customers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email_masked: Mapped[str] = mapped_column(String(120), nullable=False)
    phone_masked: Mapped[str] = mapped_column(String(32), nullable=False)
    tier: Mapped[str] = mapped_column(String(32), default="standard", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    orders: Mapped[List["MockOrder"]] = relationship(back_populates="customer")


class MockOrder(Base):
    __tablename__ = "mock_orders"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    customer_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("mock_customers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    restaurant_name: Mapped[str] = mapped_column(String(160), nullable=False)
    items: Mapped[List[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    amount_inr: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="delivered", nullable=False)
    issue_type: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    issue_description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    delivered_hours_ago: Mapped[float] = mapped_column(Float, default=2.0, nullable=False)
    refund_status: Mapped[str] = mapped_column(String(32), default="none", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    customer: Mapped["MockCustomer"] = relationship(back_populates="orders")
    refunds: Mapped[List["RefundTransaction"]] = relationship(back_populates="order")


class RefundTransaction(Base):
    __tablename__ = "refund_transactions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("rfd"))
    order_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("mock_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    amount_inr: Mapped[float] = mapped_column(Float, nullable=False)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="simulated_completed", nullable=False)
    is_mock_environment: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    trace_request_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    order: Mapped["MockOrder"] = relationship(back_populates="refunds")
