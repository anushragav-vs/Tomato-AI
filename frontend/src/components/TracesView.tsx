"use client";

import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { apiFetch } from "@/lib/api";
import type { TeamItem, TraceItem } from "./types";

export function TracesView({ teams }: { teams: TeamItem[] }) {
  const [traces, setTraces] = useState<TraceItem[]>([]);
  const [teamFilter, setTeamFilter] = useState("");
  const [providerFilter, setProviderFilter] = useState("");

  async function load() {
    const params = new URLSearchParams();
    if (teamFilter) params.set("team_id", teamFilter);
    if (providerFilter) params.set("provider", providerFilter);
    const data = await apiFetch<TraceItem[]>(`/api/traces?${params.toString()}`);
    setTraces(data);
  }

  useEffect(() => {
    load().catch(() => {});
  }, [teamFilter, providerFilter]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold text-white">Request Traces</h2>
          <p className="text-sm text-slate-400">
            PII-safe observability records ingested asynchronously via Redis Streams.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={teamFilter}
            onChange={(e) => setTeamFilter(e.target.value)}
            className="bg-navy-900 border border-slate-700 rounded-lg px-3 py-1.5 text-xs text-white"
          >
            <option value="">All Teams</option>
            {teams.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
          <select
            value={providerFilter}
            onChange={(e) => setProviderFilter(e.target.value)}
            className="bg-navy-900 border border-slate-700 rounded-lg px-3 py-1.5 text-xs text-white"
          >
            <option value="">All Providers</option>
            <option value="gemini">gemini</option>
            <option value="groq">groq</option>
            <option value="guardrails">guardrails</option>
          </select>
          <button
            onClick={load}
            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-navy-800 border border-slate-700 text-xs text-slate-200"
          >
            <RefreshCw className="w-3.5 h-3.5" /> Refresh
          </button>
        </div>
      </div>

      <div className="glass-card p-5 overflow-x-auto">
        {traces.length === 0 ? (
          <p className="text-sm text-slate-500 py-8 text-center">No traces matching current filters.</p>
        ) : (
          <table className="w-full text-xs text-left">
            <thead className="uppercase text-slate-400 border-b border-slate-800">
              <tr>
                <th className="py-2 pr-3">Request ID</th>
                <th className="py-2 pr-3">Team</th>
                <th className="py-2 pr-3">Provider / Model</th>
                <th className="py-2 pr-3">Tokens</th>
                <th className="py-2 pr-3">Cost</th>
                <th className="py-2 pr-3">Latency / Overhead</th>
                <th className="py-2 pr-3">Events</th>
                <th className="py-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {traces.map((t) => (
                <tr key={t.request_id} className="hover:bg-slate-800/30">
                  <td className="py-2.5 pr-3 font-mono text-cyan-300">{t.request_id}</td>
                  <td className="py-2.5 pr-3 text-slate-200">{t.team_name || t.team_id || "—"}</td>
                  <td className="py-2.5 pr-3 text-slate-300">
                    {t.selected_provider} / <span className="text-slate-400">{t.model}</span>
                  </td>
                  <td className="py-2.5 pr-3 text-slate-300">{t.total_tokens}</td>
                  <td className="py-2.5 pr-3 text-emerald-300">₹{t.cost_inr.toFixed(5)}</td>
                  <td className="py-2.5 pr-3 text-slate-300">
                    {t.latency_ms} ms / <span className="text-cyan-400">{t.gateway_overhead_ms ?? 0} ms</span>
                  </td>
                  <td className="py-2.5 pr-3 space-x-1">
                    {t.cache_hit && <span className="px-1.5 py-0.5 rounded bg-cyan-500/20 text-cyan-300">HIT</span>}
                    {t.fallback_occurred && <span className="px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300">FALLBACK</span>}
                    {t.pii_redacted && <span className="px-1.5 py-0.5 rounded bg-violet-500/20 text-violet-300">PII</span>}
                    {t.blocked_topic && <span className="px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-300">BLOCKED</span>}
                  </td>
                  <td className="py-2.5">
                    <span
                      className={`px-2 py-0.5 rounded-full ${
                        t.status === "success" ? "bg-emerald-500/15 text-emerald-300" : "bg-rose-500/15 text-rose-300"
                      }`}
                    >
                      {t.status_code}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
