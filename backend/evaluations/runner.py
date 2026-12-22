"""Evaluation runner for comparing prompt versions and LLM models on datasets."""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.database.models import (
    EvaluationDataset,
    EvaluationRun,
    PromptTemplate,
    PromptVersion,
    ProviderConfig,
)
from backend.providers.base import ProviderError
from backend.routing.router import calculate_cost_inr, execute_with_fallback, select_candidates


def interpolate_template(template: str, variables: Dict[str, Any]) -> str:
    """Safely substitute {{variable}} placeholders without eval or format-string injection."""
    def _replace(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        return str(variables.get(key, match.group(0)))

    return re.sub(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}", _replace, template)


def score_response(output_text: str, expected_keywords: List[str]) -> float:
    """Compute keyword-coverage accuracy score in [0.0, 1.0]."""
    if not expected_keywords:
        return 1.0 if output_text.strip() else 0.0
    lower = output_text.lower()
    hits = sum(1 for kw in expected_keywords if kw.lower() in lower)
    return round(hits / len(expected_keywords), 4)


async def execute_evaluation_run(db: AsyncSession, eval_run: EvaluationRun) -> EvaluationRun:
    """Run an evaluation matrix across prompt versions x models x dataset cases."""
    eval_run.status = "running"
    await db.commit()

    dataset = (
        await db.execute(select(EvaluationDataset).where(EvaluationDataset.id == eval_run.dataset_id))
    ).scalar_one_or_none()
    if not dataset:
        eval_run.status = "failed"
        eval_run.error_message = "Evaluation dataset not found."
        await db.commit()
        return eval_run

    providers = (await db.execute(select(ProviderConfig))).scalars().all()

    versions: List[PromptVersion] = []
    if eval_run.prompt_template_id:
        all_vers = (
            await db.execute(
                select(PromptVersion)
                .where(PromptVersion.template_id == eval_run.prompt_template_id)
                .order_by(PromptVersion.version_number.asc())
            )
        ).scalars().all()
        if eval_run.prompt_versions:
            versions = [v for v in all_vers if v.version_number in eval_run.prompt_versions]
        else:
            versions = all_vers

    if not versions:
        # Synthesize a default prompt version if none selected
        versions = [
            PromptVersion(
                id="pv_default",
                template_id="default",
                version_number=1,
                system_prompt="You are Tomato's helpful Refund Resolution AI assistant.",
                user_template="Order {{order_id}} for {{customer_name}}: {{issue}}",
                variables=["order_id", "customer_name", "issue"],
            )
        ]

    models_to_eval = eval_run.models or [p.default_model for p in providers if p.is_enabled]
    results: List[Dict[str, Any]] = []
    grouped: Dict[str, Dict[str, Any]] = {}

    try:
        for pv in versions:
            for model in models_to_eval:
                candidates = select_candidates(providers, "cheapest", requested_model=model)
                key = f"v{pv.version_number}::{model}"
                scores: List[float] = []
                latencies: List[float] = []
                total_cost = 0.0

                for case in dataset.cases or []:
                    vars_map = case.get("variables") or {}
                    sys_msg = interpolate_template(pv.system_prompt or "", vars_map)
                    usr_msg = interpolate_template(pv.user_template or "", vars_map)
                    messages: List[Dict[str, Any]] = []
                    if sys_msg:
                        messages.append({"role": "system", "content": sys_msg})
                    messages.append({"role": "user", "content": usr_msg})

                    t0 = time.perf_counter()
                    try:
                        rr = await execute_with_fallback(
                            candidates=candidates,
                            route_name="eval",
                            messages=messages,
                            temperature=0.0,
                        )
                        out_text = rr.response.content or ""
                        lat_ms = round((time.perf_counter() - t0) * 1000, 2)
                        cost = rr.cost_inr
                        provider_used = rr.selected_provider
                        is_mock = rr.response.is_mock
                        err = None
                    except ProviderError as exc:
                        out_text = ""
                        lat_ms = round((time.perf_counter() - t0) * 1000, 2)
                        cost = 0.0
                        provider_used = "error"
                        is_mock = False
                        err = exc.message

                    acc = score_response(out_text, case.get("expected_keywords") or [])
                    scores.append(acc)
                    latencies.append(lat_ms)
                    total_cost += cost

                    results.append(
                        {
                            "case_id": case.get("id"),
                            "prompt_version": pv.version_number,
                            "model": model,
                            "provider": provider_used,
                            "accuracy": acc,
                            "latency_ms": lat_ms,
                            "cost_inr": cost,
                            "is_mock": is_mock,
                            "output_preview": out_text[:280],
                            "error": err,
                        }
                    )

                grouped[key] = {
                    "prompt_version": pv.version_number,
                    "model": model,
                    "cases": len(scores),
                    "avg_accuracy": round(sum(scores) / len(scores), 4) if scores else 0.0,
                    "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
                    "total_cost_inr": round(total_cost, 6),
                }

        eval_run.results = results
        eval_run.summary = {"comparisons": list(grouped.values())}
        eval_run.status = "completed"
        eval_run.completed_at = datetime.now(timezone.utc)
    except Exception as exc:
        eval_run.status = "failed"
        eval_run.error_message = str(exc)

    await db.commit()
    return eval_run
