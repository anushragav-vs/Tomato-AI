"""Tomato Refund Resolution AI Agent (M8).

STRICT ARCHITECTURE GUARANTEE:
This agent communicates with LLMs EXCLUSIVELY through Tomato's /v1/chat/completions
endpoint using a team API key. It never imports or calls Gemini, Groq, or any other
provider SDK/API directly.

SIMULATED MOCK ENVIRONMENT:
All order reads and refund writes operate strictly on MockOrder / RefundTransaction tables.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.database.models import MockCustomer, MockOrder, RefundTransaction

REFUND_TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_order",
            "description": "Retrieve order information from the mock orders database by order ID (e.g. ORD-1001).",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "Order ID such as ORD-1001"},
                },
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_eligibility",
            "description": "Check refund eligibility for a given order based on Tomato business rules.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "Order ID such as ORD-1001"},
                },
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "issue_refund",
            "description": "Execute a simulated refund in the mock orders database. Only call after explicit user confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["order_id", "reason"],
            },
        },
    },
]


async def tool_get_order(db: AsyncSession, order_id: str) -> Dict[str, Any]:
    oid = order_id.strip().upper()
    stmt = (
        select(MockOrder, MockCustomer)
        .join(MockCustomer, MockOrder.customer_id == MockCustomer.id)
        .where(MockOrder.id == oid)
    )
    row = (await db.execute(stmt)).first()
    if not row:
        return {"found": False, "error": f"Order {oid} not found in mock database."}
    order, customer = row
    return {
        "found": True,
        "mock_environment": True,
        "order_id": order.id,
        "customer_name": customer.name,
        "customer_tier": customer.tier,
        "restaurant_name": order.restaurant_name,
        "items": order.items,
        "amount_inr": order.amount_inr,
        "status": order.status,
        "issue_type": order.issue_type,
        "issue_description": order.issue_description,
        "delivered_hours_ago": order.delivered_hours_ago,
        "refund_status": order.refund_status,
    }


async def tool_check_eligibility(db: AsyncSession, order_id: str) -> Dict[str, Any]:
    oid = order_id.strip().upper()
    order = (await db.execute(select(MockOrder).where(MockOrder.id == oid))).scalar_one_or_none()
    if not order:
        return {"eligible": False, "reason": f"Order {oid} not found."}
    if order.refund_status == "simulated_completed":
        return {"eligible": False, "reason": "A simulated refund has already been issued for this order."}

    # Configurable business rules
    max_window_hours = 48.0
    if order.delivered_hours_ago > max_window_hours:
        return {
            "eligible": False,
            "order_id": order.id,
            "refund_amount_inr": 0.0,
            "policy_window_hours": max_window_hours,
            "reason": f"Order was delivered {order.delivered_hours_ago}h ago, outside the {int(max_window_hours)}h refund window.",
        }

    if order.issue_type == "changed_mind":
        return {
            "eligible": False,
            "order_id": order.id,
            "refund_amount_inr": 0.0,
            "reason": "Change-of-mind requests are not eligible after delivery under Tomato refund policy.",
        }

    # Partial vs full refund rule
    if order.issue_type == "cold_food":
        refund_amt = round(order.amount_inr * 0.5, 2)
        rule = "50% partial refund for food temperature/quality delay within 48h window."
    else:
        refund_amt = order.amount_inr
        rule = "100% full refund for missing items or wrong order within 48h window."

    return {
        "eligible": True,
        "order_id": order.id,
        "refund_amount_inr": refund_amt,
        "policy_rule": rule,
        "requires_confirmation": True,
        "mock_environment": True,
    }


async def tool_issue_refund(
    db: AsyncSession,
    order_id: str,
    reason: str,
    trace_request_id: Optional[str] = None,
) -> Dict[str, Any]:
    oid = order_id.strip().upper()
    eligibility = await tool_check_eligibility(db, oid)
    if not eligibility.get("eligible"):
        return {
            "success": False,
            "mock_environment": True,
            "error": eligibility.get("reason", "Order is not eligible for refund."),
        }
    order = (await db.execute(select(MockOrder).where(MockOrder.id == oid))).scalar_one_or_none()
    if not order:
        return {"success": False, "error": f"Order {oid} not found."}

    amount = float(eligibility["refund_amount_inr"])
    tx = RefundTransaction(
        order_id=order.id,
        amount_inr=amount,
        reason=reason[:250],
        status="simulated_completed",
        is_mock_environment=True,
        trace_request_id=trace_request_id,
    )
    order.refund_status = "simulated_completed"
    db.add(tx)
    await db.commit()
    return {
        "success": True,
        "mock_environment": True,
        "refund_id": tx.id,
        "order_id": order.id,
        "amount_inr": amount,
        "status": "simulated_completed",
        "note": "SIMULATED REFUND ONLY — no real payment gateway was charged.",
    }


async def run_refund_agent(
    db: AsyncSession,
    gateway_base_url: str,
    api_key: str,
    user_message: str,
    conversation_history: Optional[List[Dict[str, Any]]] = None,
    confirm_refund: bool = False,
    order_id_hint: Optional[str] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> Dict[str, Any]:
    """Execute the multi-step Refund Resolution Agent strictly via POST /v1/chat/completions."""
    system_prompt = (
        "You are Tomato's Refund Resolution AI Agent running in a SIMULATED MOCK PAYMENT ENVIRONMENT. "
        "Follow these steps: 1) Call get_order to inspect the order. "
        "2) Call check_eligibility to apply refund rules. "
        "3) Explain the decision clearly. "
        "4) Always ask for explicit customer confirmation before calling issue_refund. "
        "5) Only call issue_refund when the customer has explicitly confirmed."
    )
    messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for item in conversation_history or []:
        if item.get("role") in ("user", "assistant") and item.get("content"):
            messages.append({"role": item["role"], "content": item["content"]})

    effective_msg = user_message
    if order_id_hint and order_id_hint.upper() not in effective_msg.upper():
        effective_msg = f"[Order {order_id_hint.upper()}] {effective_msg}"
    if confirm_refund:
        effective_msg = f"{effective_msg} (Yes, I confirm and approve issuing the simulated refund.)"
    messages.append({"role": "user", "content": effective_msg})

    tool_events: List[Dict[str, Any]] = []
    trace_ids: List[str] = []
    providers_used: List[str] = []
    final_reply = ""
    pending_confirmation_order: Optional[str] = None

    client_kwargs: Dict[str, Any] = {"timeout": 30.0}
    if transport is not None:
        client_kwargs["transport"] = transport

    async with httpx.AsyncClient(**client_kwargs) as client:
        for _step in range(4):
            resp = await client.post(
                f"{gateway_base_url.rstrip('/')}/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": "auto",
                    "messages": messages,
                    "tools": REFUND_TOOLS,
                    "temperature": 0.2,
                },
            )
            req_id = resp.headers.get("X-Tomato-Request-Id")
            prov = resp.headers.get("X-Tomato-Provider")
            if req_id:
                trace_ids.append(req_id)
            if prov and prov not in providers_used:
                providers_used.append(prov)

            if resp.status_code != 200:
                return {
                    "reply": f"Gateway error ({resp.status_code}): {resp.text[:200]}",
                    "tool_calls": tool_events,
                    "trace_ids": trace_ids,
                    "providers_used": providers_used,
                    "mock_environment": True,
                    "requires_confirmation": False,
                }

            data = resp.json()
            choice = (data.get("choices") or [{}])[0]
            assistant_msg = choice.get("message") or {}
            tool_calls = assistant_msg.get("tool_calls") or []

            if not tool_calls:
                final_reply = str(assistant_msg.get("content") or "")
                break

            messages.append(assistant_msg)
            for tc in tool_calls:
                fn = tc.get("function") or {}
                name = fn.get("name", "")
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}

                if name == "get_order":
                    result = await tool_get_order(db, args.get("order_id", order_id_hint or ""))
                elif name == "check_eligibility":
                    result = await tool_check_eligibility(db, args.get("order_id", order_id_hint or ""))
                    if result.get("eligible") and not confirm_refund:
                        pending_confirmation_order = result.get("order_id")
                elif name == "issue_refund":
                    if not confirm_refund and not any(
                        w in user_message.lower() for w in ("confirm", "yes", "proceed", "approve")
                    ):
                        result = {
                            "success": False,
                            "requires_confirmation": True,
                            "message": "Explicit customer confirmation required before executing refund.",
                        }
                        pending_confirmation_order = args.get("order_id", order_id_hint)
                    else:
                        result = await tool_issue_refund(
                            db,
                            args.get("order_id", order_id_hint or ""),
                            args.get("reason", "Customer confirmed refund via Refund Agent"),
                            trace_request_id=req_id,
                        )
                        pending_confirmation_order = None
                else:
                    result = {"error": f"Unknown tool: {name}"}

                tool_events.append({"tool": name, "arguments": args, "result": result})
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.get("id", name),
                        "name": name,
                        "content": json.dumps(result),
                    }
                )

    return {
        "reply": final_reply or "Refund check complete. Review the tool execution log for details.",
        "tool_calls": tool_events,
        "trace_ids": trace_ids,
        "providers_used": providers_used,
        "mock_environment": True,
        "requires_confirmation": pending_confirmation_order is not None,
        "pending_order_id": pending_confirmation_order,
    }
