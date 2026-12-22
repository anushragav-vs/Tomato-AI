"use client";

import { useEffect, useState } from "react";
import { Bot, CheckCircle2, Send, ShieldAlert } from "lucide-react";
import { apiFetch } from "@/lib/api";

interface MockOrderItem {
  id: string;
  customer_name: string;
  restaurant_name: string;
  amount_inr: number;
  issue_type: string;
  issue_description: string;
  delivered_hours_ago: number;
  refund_status: string;
  eligibility: { eligible: boolean; refund_amount_inr?: number; reason?: string; policy_rule?: string };
}

interface ChatMsg {
  role: "user" | "assistant";
  content: string;
  tool_calls?: { tool: string; arguments: Record<string, unknown>; result: Record<string, unknown> }[];
  trace_ids?: string[];
  requires_confirmation?: boolean;
  pending_order_id?: string | null;
}

export function RefundAgentView({ onActivity }: { onActivity: () => void }) {
  const [orders, setOrders] = useState<MockOrderItem[]>([]);
  const [selectedOrder, setSelectedOrder] = useState("ORD-1001");
  const [input, setInput] = useState("Items were missing from my order ORD-1001. Can I get a refund?");
  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [loading, setLoading] = useState(false);

  async function loadOrders() {
    const res = await apiFetch<{ orders: MockOrderItem[] }>("/api/agent/orders");
    setOrders(res.orders);
  }

  useEffect(() => {
    loadOrders().catch(() => {});
  }, []);

  async function sendMessage(text: string, confirmRefund = false) {
    setLoading(true);
    const nextUser: ChatMsg = { role: "user", content: text };
    setMessages((prev) => [...prev, nextUser]);
    try {
      const res = await apiFetch<{
        reply: string;
        tool_calls: ChatMsg["tool_calls"];
        trace_ids: string[];
        requires_confirmation: boolean;
        pending_order_id?: string | null;
      }>("/api/agent/chat", {
        method: "POST",
        body: JSON.stringify({
          message: text,
          order_id: selectedOrder,
          confirm_refund: confirmRefund,
          history: messages.map((m) => ({ role: m.role, content: m.content })),
        }),
      });
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: res.reply,
          tool_calls: res.tool_calls,
          trace_ids: res.trace_ids,
          requires_confirmation: res.requires_confirmation,
          pending_order_id: res.pending_order_id,
        },
      ]);
      setInput("");
      await loadOrders();
      onActivity();
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-xl font-semibold text-white">Tomato Refund Resolution Agent</h2>
          <p className="text-sm text-slate-400">
            Routes 100% of LLM calls through <code className="text-cyan-300">/v1/chat/completions</code> using multi-step tool calling.
          </p>
        </div>
        <span className="inline-flex items-center gap-1.5 text-xs px-3 py-1 rounded-full bg-amber-500/15 border border-amber-500/30 text-amber-300">
          <ShieldAlert className="w-3.5 h-3.5" /> SIMULATED MOCK PAYMENTS
        </span>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        {/* Sample Orders */}
        <div className="space-y-3">
          <h3 className="text-xs uppercase tracking-wider text-slate-400">Mock Orders Database</h3>
          {orders.map((o) => (
            <button
              key={o.id}
              onClick={() => {
                setSelectedOrder(o.id);
                setInput(`Please check refund eligibility for ${o.id}. ${o.issue_description}`);
              }}
              className={`w-full text-left glass-card p-3.5 border ${
                selectedOrder === o.id ? "border-cyan-400/60" : "border-slate-800"
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="font-mono text-xs text-cyan-300">{o.id}</span>
                <span
                  className={`text-[10px] px-2 py-0.5 rounded-full ${
                    o.refund_status === "simulated_completed"
                      ? "bg-emerald-500/20 text-emerald-300"
                      : o.eligibility.eligible
                      ? "bg-blue-500/20 text-blue-300"
                      : "bg-rose-500/20 text-rose-300"
                  }`}
                >
                  {o.refund_status === "simulated_completed"
                    ? "REFUNDED (MOCK)"
                    : o.eligibility.eligible
                    ? "ELIGIBLE"
                    : "INELIGIBLE"}
                </span>
              </div>
              <div className="text-sm font-medium text-white mt-1">{o.restaurant_name}</div>
              <div className="text-xs text-slate-400">
                {o.customer_name} · ₹{o.amount_inr} · {o.delivered_hours_ago}h ago
              </div>
            </button>
          ))}
        </div>

        {/* Interactive Chat */}
        <div className="lg:col-span-2 glass-card flex flex-col h-[520px]">
          <div className="flex-1 overflow-y-auto p-4 space-y-3">
            {messages.length === 0 && (
              <div className="h-full flex flex-col items-center justify-center text-slate-500 text-sm text-center">
                <Bot className="w-8 h-8 mb-2 text-cyan-500/60" />
                Select a sample order on the left and ask the agent to check eligibility or issue a simulated refund.
              </div>
            )}
            {messages.map((m, idx) => (
              <div key={idx} className={`flex flex-col ${m.role === "user" ? "items-end" : "items-start"}`}>
                <div
                  className={`max-w-[88%] rounded-xl px-4 py-2.5 text-sm ${
                    m.role === "user"
                      ? "bg-cyan-600/30 border border-cyan-500/30 text-white"
                      : "bg-navy-950 border border-slate-800 text-slate-200"
                  }`}
                >
                  <p className="whitespace-pre-wrap">{m.content}</p>
                  {m.tool_calls && m.tool_calls.length > 0 && (
                    <div className="mt-2 pt-2 border-t border-slate-800 space-y-1">
                      {m.tool_calls.map((tc, tIdx) => (
                        <div key={tIdx} className="text-[11px] font-mono text-cyan-300">
                          Tool: {tc.tool}({JSON.stringify(tc.arguments)})
                        </div>
                      ))}
                    </div>
                  )}
                  {m.trace_ids && m.trace_ids.length > 0 && (
                    <div className="mt-1 text-[10px] font-mono text-slate-500">
                      Gateway Traces: {m.trace_ids.join(", ")}
                    </div>
                  )}
                  {m.requires_confirmation && m.pending_order_id && (
                    <button
                      onClick={() => sendMessage(`Confirm simulated refund for ${m.pending_order_id}`, true)}
                      disabled={loading}
                      className="mt-2 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold"
                    >
                      <CheckCircle2 className="w-3.5 h-3.5" /> Confirm Simulated Refund ({m.pending_order_id})
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (input.trim()) sendMessage(input.trim(), false);
            }}
            className="p-3 border-t border-slate-800 flex gap-2"
          >
            <input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask about an order refund..."
              className="flex-1 bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white"
            />
            <button
              type="submit"
              disabled={loading}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-sm font-medium disabled:opacity-50"
            >
              <Send className="w-4 h-4" /> Send
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
