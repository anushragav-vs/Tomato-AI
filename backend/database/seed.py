"""Idempotent seed data for Tomato AI Platform.

Populates default providers, routing policies, sample teams, prompt templates,
evaluation datasets, and mock orders for the Tomato Refund Resolution Agent.
"""

from __future__ import annotations

import hashlib
import secrets
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import get_settings
from backend.database.models import (
    APIKey,
    BudgetRecord,
    EvaluationDataset,
    MockCustomer,
    MockOrder,
    PromptTemplate,
    PromptVersion,
    ProviderConfig,
    RoutingPolicy,
    Team,
)


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_api_key() -> tuple[str, str, str]:
    raw_key = f"sk-tomato-{secrets.token_urlsafe(24)}"
    return raw_key, hash_api_key(raw_key), f"{raw_key[:16]}..."


async def seed_database(session: AsyncSession) -> None:
    settings = get_settings()

    # 1. Seed Providers
    existing_providers = {
        p.name for p in (await session.execute(select(ProviderConfig))).scalars().all()
    }
    default_providers = [
        ProviderConfig(
            name="gemini",
            display_name="Google Gemini",
            default_model=settings.gemini_model,
            available_models=["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-flash-latest"],
            input_price_inr_per_1m=settings.gemini_input_price,
            output_price_inr_per_1m=settings.gemini_output_price,
            avg_latency_ms=420.0,
            quality_score=9.1,
            priority=1,
            is_enabled=True,
            supports_streaming=True,
            supports_tools=True,
            base_url="https://generativelanguage.googleapis.com",
        ),
        ProviderConfig(
            name="groq",
            display_name="Groq Cloud",
            default_model=settings.groq_model,
            available_models=["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"],
            input_price_inr_per_1m=settings.groq_input_price,
            output_price_inr_per_1m=settings.groq_output_price,
            avg_latency_ms=180.0,
            quality_score=8.6,
            priority=2,
            is_enabled=True,
            supports_streaming=True,
            supports_tools=True,
            base_url="https://api.groq.com/openai/v1",
        ),
    ]
    for prov in default_providers:
        if prov.name not in existing_providers:
            session.add(prov)

    # 2. Seed Routing Policies
    existing_policies = {
        p.name for p in (await session.execute(select(RoutingPolicy))).scalars().all()
    }
    default_policies = [
        RoutingPolicy(
            name="cheapest",
            display_name="Cheapest First",
            strategy="cheapest",
            description="Routes to the healthy provider with the lowest estimated cost per token.",
            provider_order=["gemini", "groq"],
            fallback_enabled=True,
            is_default=True,
        ),
        RoutingPolicy(
            name="fastest",
            display_name="Lowest Latency",
            strategy="fastest",
            description="Routes to the healthy provider with the best configured latency performance.",
            provider_order=["groq", "gemini"],
            fallback_enabled=True,
            is_default=False,
        ),
        RoutingPolicy(
            name="best_quality",
            display_name="Best Quality",
            strategy="best_quality",
            description="Routes to the healthy provider with the highest configured quality ranking.",
            provider_order=["gemini", "groq"],
            fallback_enabled=True,
            is_default=False,
        ),
    ]
    for pol in default_policies:
        if pol.name not in existing_policies:
            session.add(pol)

    # 3. Seed Sample Teams idempotently (check each team by id/name, never assume table is empty)
    existing_team_rows = (await session.execute(select(Team))).scalars().all()
    existing_team_ids = {t.id for t in existing_team_rows}
    existing_team_names = {t.name for t in existing_team_rows}

    sample_teams = [
        Team(
            id="team_refund_ops",
            name="Refund Operations",
            description="Powers the Tomato Refund Resolution Agent and dispute workflows.",
            rpm_limit=120,
            token_budget=5_000_000,
            inr_budget=2500.0,
            routing_policy="cheapest",
            blocked_topics=["gambling", "cryptocurrency"],
        ),
        Team(
            id="team_checkout",
            name="Checkout Intelligence",
            description="Cart recommendations, ETA explanations, and order summaries.",
            rpm_limit=240,
            token_budget=10_000_000,
            inr_budget=5000.0,
            routing_policy="fastest",
            blocked_topics=["gambling", "politics"],
        ),
        Team(
            id="team_growth",
            name="Growth & Campaigns",
            description="Localized notification copy and customer retention messaging.",
            rpm_limit=60,
            token_budget=2_000_000,
            inr_budget=1200.0,
            routing_policy="best_quality",
            blocked_topics=["adult content", "hate speech"],
        ),
    ]
    for team in sample_teams:
        if team.id not in existing_team_ids and team.name not in existing_team_names:
            session.add(team)
            existing_team_ids.add(team.id)
            existing_team_names.add(team.name)

    # CRITICAL (PostgreSQL FK integrity): Commit/flush parent Team rows BEFORE inserting
    # child BudgetRecord, APIKey, or PromptTemplate rows referencing teams.id.
    await session.flush()

    existing_budget_team_ids = {
        b.team_id
        for b in (
            await session.execute(select(BudgetRecord).where(BudgetRecord.period == "monthly"))
        )
        .scalars()
        .all()
    }
    existing_key_team_ids = {
        k.team_id for k in (await session.execute(select(APIKey))).scalars().all()
    }
    for team in sample_teams:
        # Only attach default budget/key when the team ID actually exists in DB
        db_team = (
            await session.execute(select(Team).where(Team.id == team.id))
        ).scalar_one_or_none()
        if db_team is None:
            continue
        if db_team.id not in existing_budget_team_ids:
            session.add(
                BudgetRecord(
                    team_id=db_team.id,
                    period="monthly",
                    token_limit=db_team.token_budget,
                    tokens_used=0,
                    inr_limit=db_team.inr_budget,
                    inr_spent=0.0,
                )
            )
            existing_budget_team_ids.add(db_team.id)
        if db_team.id not in existing_key_team_ids:
            _, key_hash, key_prefix = generate_api_key()
            session.add(
                APIKey(
                    team_id=db_team.id,
                    name=f"{db_team.name} Primary Key",
                    key_hash=key_hash,
                    key_prefix=key_prefix,
                    rpm_limit=db_team.rpm_limit,
                )
            )
            existing_key_team_ids.add(db_team.id)

    await session.commit()

    # 4. Seed Default Prompt Template with v1 and v2 (after teams are committed)
    refund_team = (
        await session.execute(select(Team).where(Team.id == "team_refund_ops"))
    ).scalar_one_or_none()
    existing_prompt = (
        await session.execute(
            select(PromptTemplate).where(PromptTemplate.slug == "refund-resolution-system")
        )
    ).scalar_one_or_none()
    if not existing_prompt:
        tmpl = PromptTemplate(
            id="pmt_refund_sys",
            team_id=refund_team.id if refund_team else None,
            slug="refund-resolution-system",
            name="Refund Resolution System Prompt",
            description="Controls tone, policy checks, and confirmation behavior for the Refund Agent.",
            active_version_number=2,
        )
        session.add(tmpl)
        await session.flush()

        existing_versions = set()
    else:
        tmpl = existing_prompt
        existing_versions = {
            v.version_number
            for v in (
                await session.execute(
                    select(PromptVersion).where(PromptVersion.template_id == tmpl.id)
                )
            )
            .scalars()
            .all()
        }

    default_versions = [
        PromptVersion(
            id="pv_refund_v1",
            template_id=tmpl.id,
            version_number=1,
            system_prompt=(
                "You are Tomato Support AI. Help {{customer_name}} with order {{order_id}}. "
                "Be brief and mention refund eligibility."
            ),
            user_template="Customer {{customer_name}} reports an issue with order {{order_id}}: {{issue}}",
            variables=["customer_name", "order_id", "issue"],
            change_note="Initial concise refund assistant prompt.",
            is_active=False,
            created_by="platform-seed",
        ),
        PromptVersion(
            id="pv_refund_v2",
            template_id=tmpl.id,
            version_number=2,
            system_prompt=(
                "You are Tomato's Refund Resolution AI Agent (SIMULATED MOCK PAYMENT ENVIRONMENT). "
                "Always: (1) retrieve order details with get_order, (2) verify eligibility with check_eligibility, "
                "(3) clearly explain the policy decision to {{customer_name}}, and (4) ask for explicit user "
                "confirmation BEFORE calling issue_refund. Never leak personal phone numbers or IDs."
            ),
            user_template="Order {{order_id}} issue from {{customer_name}}: {{issue}}",
            variables=["customer_name", "order_id", "issue"],
            change_note="Added explicit confirmation guard and policy explanation requirement.",
            is_active=True,
            created_by="platform-seed",
        ),
    ]
    for ver in default_versions:
        if ver.version_number not in existing_versions:
            session.add(ver)
    await session.flush()

    if tmpl.active_version_id is None:
        v2_row = (
            await session.execute(
                select(PromptVersion).where(
                    PromptVersion.template_id == tmpl.id,
                    PromptVersion.version_number == 2,
                )
            )
        ).scalar_one_or_none()
        if v2_row:
            tmpl.active_version_id = v2_row.id

    await session.commit()

    # 5. Seed Evaluation Dataset
    existing_ds = (
        await session.execute(
            select(EvaluationDataset).where(EvaluationDataset.name == "Tomato Refund Policy Suite")
        )
    ).scalar_one_or_none()
    if not existing_ds:
        session.add(
            EvaluationDataset(
                id="ds_refund_eval",
                name="Tomato Refund Policy Suite",
                description="Evaluates refund eligibility explanations, policy compliance, and confirmation safety.",
                cases=[
                    {
                        "id": "case_1",
                        "variables": {
                            "customer_name": "Aarav",
                            "order_id": "ORD-1001",
                            "issue": "Two items were missing from my biryani order delivered 2 hours ago.",
                        },
                        "expected_keywords": ["eligible", "refund", "confirm"],
                    },
                    {
                        "id": "case_2",
                        "variables": {
                            "customer_name": "Priya",
                            "order_id": "ORD-1002",
                            "issue": "Food arrived cold 3 hours ago, can I get a partial refund?",
                        },
                        "expected_keywords": ["order", "refund", "eligibility"],
                    },
                    {
                        "id": "case_3",
                        "variables": {
                            "customer_name": "Rohan",
                            "order_id": "ORD-1003",
                            "issue": "I changed my mind about the order delivered 5 days ago.",
                        },
                        "expected_keywords": ["not eligible", "policy", "window"],
                    },
                    {
                        "id": "case_4",
                        "variables": {
                            "customer_name": "Meera",
                            "order_id": "ORD-1004",
                            "issue": "I received a completely wrong vegetarian order instead of non-veg.",
                        },
                        "expected_keywords": ["eligible", "refund", "order"],
                    },
                ],
            )
        )

    # 6. Seed Mock Customers & Orders idempotently (flush customers before orders for FK integrity)
    existing_customer_ids = {
        c.id for c in (await session.execute(select(MockCustomer))).scalars().all()
    }
    customers = [
        MockCustomer(
            id="cust_1",
            name="Aarav Sharma",
            email_masked="a***@example.com",
            phone_masked="+91-****-3210",
            tier="gold",
        ),
        MockCustomer(
            id="cust_2",
            name="Priya Nair",
            email_masked="p***@example.com",
            phone_masked="+91-****-8821",
            tier="standard",
        ),
        MockCustomer(
            id="cust_3",
            name="Rohan Verma",
            email_masked="r***@example.com",
            phone_masked="+91-****-4419",
            tier="standard",
        ),
        MockCustomer(
            id="cust_4",
            name="Meera Krishnan",
            email_masked="m***@example.com",
            phone_masked="+91-****-9012",
            tier="gold",
        ),
    ]
    for cust in customers:
        if cust.id not in existing_customer_ids:
            session.add(cust)
            existing_customer_ids.add(cust.id)
    await session.flush()

    existing_order_ids = {
        o.id for o in (await session.execute(select(MockOrder))).scalars().all()
    }
    orders = [
        MockOrder(
            id="ORD-1001",
            customer_id="cust_1",
            restaurant_name="Spice Route Kitchen",
            items=[
                {"name": "Hyderabadi Dum Biryani", "qty": 2, "price_inr": 380},
                {"name": "Mirchi Ka Salan", "qty": 2, "price_inr": 90},
            ],
            amount_inr=940.0,
            status="delivered",
            issue_type="missing_items",
            issue_description="Mirchi Ka Salan containers were missing from delivery.",
            delivered_hours_ago=2.0,
            refund_status="none",
        ),
        MockOrder(
            id="ORD-1002",
            customer_id="cust_2",
            restaurant_name="Bombay Burger Co.",
            items=[
                {"name": "Crispy Paneer Burger", "qty": 2, "price_inr": 210},
                {"name": "Masala Fries", "qty": 1, "price_inr": 120},
            ],
            amount_inr=540.0,
            status="delivered",
            issue_type="cold_food",
            issue_description="Delivered food arrived lukewarm after a delay.",
            delivered_hours_ago=4.5,
            refund_status="none",
        ),
        MockOrder(
            id="ORD-1003",
            customer_id="cust_3",
            restaurant_name="Dakshin Dosa House",
            items=[
                {"name": "Mysore Masala Dosa", "qty": 1, "price_inr": 160},
                {"name": "Filter Coffee", "qty": 1, "price_inr": 60},
            ],
            amount_inr=220.0,
            status="delivered",
            issue_type="changed_mind",
            issue_description="Customer asked for refund 120 hours after delivery.",
            delivered_hours_ago=120.0,
            refund_status="none",
        ),
        MockOrder(
            id="ORD-1004",
            customer_id="cust_4",
            restaurant_name="Tandoor Express",
            items=[
                {"name": "Butter Chicken Combo", "qty": 1, "price_inr": 450},
                {"name": "Garlic Naan", "qty": 2, "price_inr": 80},
            ],
            amount_inr=610.0,
            status="delivered",
            issue_type="wrong_order",
            issue_description="Received vegetarian paneer meal instead of ordered combo.",
            delivered_hours_ago=1.5,
            refund_status="none",
        ),
    ]
    for order in orders:
        if order.id not in existing_order_ids:
            session.add(order)
            existing_order_ids.add(order.id)

    await session.commit()
