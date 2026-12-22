"use client";

import {
  Activity,
  AlertTriangle,
  Database,
  IndianRupee,
  RefreshCw,
  ShieldCheck,
  Users,
  Zap,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { OverviewData } from "./types";

const CHART_COLORS = ["#06b6d4", "#3b82f6", "#8b5cf6", "#10b981", "#f59e0b"];

export function OverviewView({
  data,
  loading,
  error,
  onRefresh,
}: {
  data: OverviewData | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
}) {
  if (loading && !data) {
    return (
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4 animate-pulse">
        {Array.from({ length: 8 }).map((_, i) => (
          <div key={i} className="glass-card h-28" />
        ))}
      </div>
    );
  }

  if (error) {
    return (
      <div className="glass-card p-6 border-rose-500/40 text-rose-300 flex items-center justify-between">
        <div>
          <p className="font-semibold">Unable to load overview telemetry</p>
          <p className="text-sm text-rose-200/80 mt-1">{error}</p>
        </div>
        <button
          onClick={onRefresh}
          className="px-4 py-2 rounded-lg bg-rose-500/20 hover:bg-rose-500/30 text-sm font-medium"
        >
          Retry
        </button>
      </div>
    );
  }

  if (!data) return null;

  const kpis = [
    {
      label: "Total Requests",
      value: data.total_requests.toLocaleString(),
      sub: `${data.successful_requests} ok · ${data.failed_requests} failed`,
      icon: Activity,
      accent: "text-cyan-400",
    },
    {
      label: "Total Spend (INR)",
      value: `₹${data.total_spend_inr.toFixed(4)}`,
      sub: `${data.total_tokens.toLocaleString()} tokens`,
      icon: IndianRupee,
      accent: "text-emerald-400",
    },
    {
      label: "Active Teams",
      value: data.active_teams.toString(),
      sub: `${data.fallback_count} fallbacks routed`,
      icon: Users,
      accent: "text-blue-400",
    },
    {
      label: "Avg / p95 Latency",
      value: `${data.avg_latency_ms} ms`,
      sub: `p50 ${data.p50_latency_ms} ms · p95 ${data.p95_latency_ms} ms`,
      icon: Zap,
      accent: "text-violet-400",
    },
    {
      label: "Error Rate",
      value: `${data.error_rate}%`,
      sub: `${data.failed_requests} non-200 responses`,
      icon: AlertTriangle,
      accent: data.error_rate > 5 ? "text-rose-400" : "text-emerald-400",
    },
    {
      label: "Cache Hit Rate",
      value: `${data.cache_hit_rate}%`,
      sub: "Partitioned semantic cache",
      icon: Database,
      accent: "text-cyan-400",
    },
    {
      label: "PII Redactions",
      value: data.pii_redactions.toString(),
      sub: "Phone, Email, Aadhaar, PAN",
      icon: ShieldCheck,
      accent: "text-amber-400",
    },
    {
      label: "Healthy Providers",
      value: `${data.provider_health.filter((p) => p.is_enabled && p.circuit_state !== "OPEN").length}/${data.provider_health.length}`,
      sub: "Circuit-breaker guarded",
      icon: Activity,
      accent: "text-blue-400",
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-xl font-semibold text-white">Platform Telemetry Overview</h2>
          <p className="text-sm text-slate-400">
            Live data plane metrics ingested asynchronously from Redis Streams.
          </p>
        </div>
        <button
          onClick={onRefresh}
          className="inline-flex items-center gap-2 px-3.5 py-2 rounded-lg bg-navy-800 border border-cyan-500/20 hover:border-cyan-400/50 text-sm text-slate-200"
        >
          <RefreshCw className="w-4 h-4" />
          Refresh
        </button>
      </div>

      {/* KPI Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {kpis.map((k) => {
          const Icon = k.icon;
          return (
            <div key={k.label} className="glass-card glass-card-hover p-4">
              <div className="flex items-center justify-between">
                <span className="text-xs uppercase tracking-wider text-slate-400">{k.label}</span>
                <Icon className={`w-4 h-4 ${k.accent}`} />
              </div>
              <div className="text-2xl font-bold text-white mt-2">{k.value}</div>
              <div className="text-xs text-slate-400 mt-1">{k.sub}</div>
            </div>
          );
        })}
      </div>

      {/* Provider Health Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {data.provider_health.map((p) => (
          <div key={p.name} className="glass-card p-5 flex items-center justify-between">
            <div>
              <div className="flex items-center gap-2">
                <span className="text-base font-semibold text-white">{p.display_name}</span>
                <span
                  className={`text-[11px] px-2 py-0.5 rounded-full font-medium ${
                    p.circuit_state === "CLOSED"
                      ? "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30"
                      : p.circuit_state === "HALF_OPEN"
                      ? "bg-amber-500/15 text-amber-300 border border-amber-500/30"
                      : "bg-rose-500/15 text-rose-300 border border-rose-500/30"
                  }`}
                >
                  {p.circuit_state}
                </span>
                <span className="text-[11px] px-2 py-0.5 rounded-full bg-slate-800 text-slate-300">
                  {p.live_configured ? "LIVE KEY" : "MOCK MODE"}
                </span>
              </div>
              <p className="text-xs text-slate-400 mt-1">
                Model: <code className="text-cyan-300">{p.default_model}</code> · Failures: {p.total_failures}
              </p>
            </div>
            <div className="text-right">
              <div className="text-lg font-semibold text-cyan-300">{Math.round(p.avg_latency_ms)} ms</div>
              <div className="text-xs text-slate-400">avg latency</div>
            </div>
          </div>
        ))}
      </div>

      {/* Charts */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="glass-card p-5">
          <h3 className="text-sm font-semibold text-white mb-4">Spend by Team (INR)</h3>
          {data.spend_by_team.length === 0 ? (
            <div className="h-56 flex items-center justify-center text-sm text-slate-500">
              Send requests via the API Gateway playground to see team spend.
            </div>
          ) : (
            <ResponsiveContainer width="100%" height={240}>
              <BarChart data={data.spend_by_team}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis dataKey="team" stroke="#94a3b8" fontSize={12} />
                <YAxis stroke="#94a3b8" fontSize={12} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "#0a1020",
                    borderColor: "#1e293b",
                    borderRadius: "8px",
                  }}
                />
                <Bar dataKey="spend_inr" fill="#06b6d4" radius={[6, 6, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          )}
        </div>

        <div className="glass-card p-5">
          <h3 className="text-sm font-semibold text-white mb-4">Provider Request Share</h3>
          {data.provider_usage.length === 0 ? (
            <div className="h-56 flex items-center justify-center text-sm text-slate-500">
              No requests traced yet.
            </div>
          ) : (
            <ResponsiveContainer width="100%" height={240}>
              <PieChart>
                <Pie
                  data={data.provider_usage}
                  dataKey="requests"
                  nameKey="provider"
                  cx="50%"
                  cy="50%"
                  outerRadius={80}
                  label
                >
                  {data.provider_usage.map((_, idx) => (
                    <Cell key={idx} fill={CHART_COLORS[idx % CHART_COLORS.length]} />
                  ))}
                </Pie>
                <Tooltip
                  contentStyle={{
                    backgroundColor: "#0a1020",
                    borderColor: "#1e293b",
                    borderRadius: "8px",
                  }}
                />
              </PieChart>
            </ResponsiveContainer>
          )}
        </div>
      </div>

      {/* Recent Activity */}
      <div className="glass-card p-5 overflow-x-auto">
        <h3 className="text-sm font-semibold text-white mb-3">Recent Gateway Traces</h3>
        {data.recent_traces.length === 0 ? (
          <p className="text-sm text-slate-500 py-4">No gateway traffic recorded yet.</p>
        ) : (
          <table className="w-full text-sm text-left">
            <thead className="text-xs uppercase text-slate-400 border-b border-slate-800">
              <tr>
                <th className="py-2 pr-3">Request ID</th>
                <th className="py-2 pr-3">Team</th>
                <th className="py-2 pr-3">Provider</th>
                <th className="py-2 pr-3">Route</th>
                <th className="py-2 pr-3">Latency</th>
                <th className="py-2 pr-3">Cost</th>
                <th className="py-2 pr-3">Flags</th>
                <th className="py-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {data.recent_traces.map((t) => (
                <tr key={t.request_id} className="hover:bg-slate-800/30">
                  <td className="py-2.5 pr-3 font-mono text-xs text-cyan-300">{t.request_id}</td>
                  <td className="py-2.5 pr-3 text-slate-200">{t.team_name || "—"}</td>
                  <td className="py-2.5 pr-3 text-slate-300">{t.provider || t.selected_provider}</td>
                  <td className="py-2.5 pr-3 text-slate-400">{t.route || t.selected_route}</td>
                  <td className="py-2.5 pr-3 text-slate-300">{t.latency_ms} ms</td>
                  <td className="py-2.5 pr-3 text-emerald-300">₹{t.cost_inr.toFixed(5)}</td>
                  <td className="py-2.5 pr-3 space-x-1">
                    {t.cache_hit && <span className="text-[10px] px-1.5 py-0.5 rounded bg-cyan-500/20 text-cyan-300">CACHE</span>}
                    {t.fallback_occurred && <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300">FALLBACK</span>}
                    {t.pii_redacted && <span className="text-[10px] px-1.5 py-0.5 rounded bg-violet-500/20 text-violet-300">PII</span>}
                    {t.is_mock && <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-700 text-slate-300">MOCK</span>}
                  </td>
                  <td className="py-2.5">
                    <span
                      className={`text-xs px-2 py-0.5 rounded-full ${
                        t.status === "success"
                          ? "bg-emerald-500/15 text-emerald-300"
                          : "bg-rose-500/15 text-rose-300"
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
