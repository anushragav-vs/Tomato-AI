"use client";

import { RefreshCw, Route, Server } from "lucide-react";
import { apiFetch } from "@/lib/api";
import type { ProviderItem, RoutingPolicyItem } from "./types";

export function ProvidersAndRoutingView({
  mode,
  providers,
  policies,
  onReload,
}: {
  mode: "providers" | "routing";
  providers: ProviderItem[];
  policies: RoutingPolicyItem[];
  onReload: () => void;
}) {
  async function resetCircuit(name: string) {
    await apiFetch(`/api/providers/${name}/reset-circuit`, { method: "POST" });
    onReload();
  }

  async function toggleProvider(p: ProviderItem) {
    await apiFetch(`/api/providers/${p.name}`, {
      method: "PATCH",
      body: JSON.stringify({ is_enabled: !p.is_enabled }),
    });
    onReload();
  }

  async function toggleAB(pol: RoutingPolicyItem) {
    await apiFetch(`/api/routing-policies/${pol.name}`, {
      method: "PATCH",
      body: JSON.stringify({
        ab_test_enabled: !pol.ab_test_enabled,
        ab_secondary_provider: pol.ab_secondary_provider || "groq",
      }),
    });
    onReload();
  }

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-xl font-semibold text-white">
          {mode === "providers" ? "LLM Providers & Circuit Breakers" : "Routing Policies & Fallback"}
        </h2>
        <p className="text-sm text-slate-400">
          {mode === "providers"
            ? "Monitor live adapter status, INR pricing per 1M tokens, latency, and circuit breaker states."
            : "Configure cheapest, fastest, and best-quality strategies with optional A/B traffic splitting."}
        </p>
      </div>

      {mode === "providers" ? (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {providers.map((p) => (
            <div key={p.id} className="glass-card p-5 space-y-4">
              <div className="flex items-start justify-between">
                <div className="flex items-center gap-3">
                  <div className="p-2.5 rounded-lg bg-cyan-500/10 text-cyan-400">
                    <Server className="w-5 h-5" />
                  </div>
                  <div>
                    <h3 className="text-base font-semibold text-white">{p.display_name}</h3>
                    <p className="text-xs font-mono text-slate-400">
                      {p.name} · {p.default_model}
                    </p>
                  </div>
                </div>
                <span
                  className={`text-xs px-2.5 py-1 rounded-full font-medium ${
                    p.circuit_breaker.state === "CLOSED"
                      ? "bg-emerald-500/15 text-emerald-300"
                      : "bg-rose-500/15 text-rose-300"
                  }`}
                >
                  {p.circuit_breaker.state}
                </span>
              </div>

              <div className="grid grid-cols-2 gap-3 text-xs">
                <div className="p-3 rounded-lg bg-navy-950/70">
                  <div className="text-slate-400">Input / Output (INR/1M)</div>
                  <div className="text-white font-semibold mt-1">
                    ₹{p.input_price_inr_per_1m} / ₹{p.output_price_inr_per_1m}
                  </div>
                </div>
                <div className="p-3 rounded-lg bg-navy-950/70">
                  <div className="text-slate-400">Latency / Quality</div>
                  <div className="text-white font-semibold mt-1">
                    {p.avg_latency_ms} ms · {p.quality_score}/10
                  </div>
                </div>
              </div>

              <div className="flex items-center justify-between pt-2 border-t border-slate-800/70">
                <span className="text-xs text-slate-400">
                  Mode: <strong className="text-cyan-300">{p.live_configured ? "LIVE API" : "MOCK FALLBACK"}</strong>
                </span>
                <div className="space-x-2">
                  <button
                    onClick={() => resetCircuit(p.name)}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded bg-navy-800 hover:bg-navy-700 text-xs text-slate-200"
                  >
                    <RefreshCw className="w-3 h-3" /> Reset Circuit
                  </button>
                  <button
                    onClick={() => toggleProvider(p)}
                    className={`px-3 py-1.5 rounded text-xs font-medium ${
                      p.is_enabled
                        ? "bg-emerald-500/15 text-emerald-300"
                        : "bg-slate-700 text-slate-300"
                    }`}
                  >
                    {p.is_enabled ? "Enabled" : "Disabled"}
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          {policies.map((pol) => (
            <div key={pol.id} className="glass-card p-5 space-y-3">
              <div className="flex items-center gap-2">
                <Route className="w-4 h-4 text-cyan-400" />
                <h3 className="font-semibold text-white">{pol.display_name}</h3>
                {pol.is_default && (
                  <span className="text-[10px] px-2 py-0.5 rounded-full bg-cyan-500/20 text-cyan-300">
                    DEFAULT
                  </span>
                )}
              </div>
              <p className="text-xs text-slate-400">{pol.description}</p>
              <div className="text-xs space-y-1 pt-2 border-t border-slate-800/70">
                <div className="text-slate-300">
                  Strategy: <code className="text-cyan-300">{pol.strategy}</code>
                </div>
                <div className="text-slate-300">
                  Fallback order: <code className="text-blue-300">{pol.provider_order.join(" → ")}</code>
                </div>
              </div>
              <button
                onClick={() => toggleAB(pol)}
                className={`w-full py-2 rounded-lg text-xs font-medium border ${
                  pol.ab_test_enabled
                    ? "bg-violet-500/20 border-violet-500/40 text-violet-200"
                    : "bg-navy-950 border-slate-700 text-slate-300 hover:border-cyan-500/30"
                }`}
              >
                {pol.ab_test_enabled ? "A/B Routing Enabled (50/50)" : "Enable A/B Split Routing"}
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
