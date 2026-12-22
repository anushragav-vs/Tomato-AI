"use client";

import { useState } from "react";
import { KeyRound, Plus, Trash2 } from "lucide-react";
import { apiFetch } from "@/lib/api";
import type { APIKeyItem, TeamItem } from "./types";

export function TeamsAndKeysView({
  mode,
  teams,
  apiKeys,
  onReload,
}: {
  mode: "teams" | "keys" | "budgets";
  teams: TeamItem[];
  apiKeys: APIKeyItem[];
  onReload: () => void;
}) {
  const [name, setName] = useState("");
  const [rpm, setRpm] = useState(60);
  const [inrBudget, setInrBudget] = useState(500);
  const [tokenBudget, setTokenBudget] = useState(1000000);
  const [policy, setPolicy] = useState("cheapest");
  const [blockedTopics, setBlockedTopics] = useState("gambling");
  const [newKeyReveal, setNewKeyReveal] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function createTeam(e: React.FormEvent) {
    e.preventDefault();
    setErr(null);
    setMsg(null);
    try {
      const res = await apiFetch<{ api_key: string; name: string }>("/api/teams", {
        method: "POST",
        body: JSON.stringify({
          name,
          rpm_limit: Number(rpm),
          inr_budget: Number(inrBudget),
          token_budget: Number(tokenBudget),
          routing_policy: policy,
          blocked_topics: blockedTopics
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
        }),
      });
      setNewKeyReveal(res.api_key);
      setMsg(`Team '${res.name}' created. Copy the API key below — it is shown only once.`);
      setName("");
      onReload();
    } catch (ex) {
      setErr((ex as Error).message);
    }
  }

  async function toggleActive(team: TeamItem) {
    await apiFetch(`/api/teams/${team.id}`, {
      method: "PATCH",
      body: JSON.stringify({ is_active: !team.is_active }),
    });
    onReload();
  }

  async function issueKey(teamId: string) {
    const res = await apiFetch<{ api_key: string }>("/api/api-keys", {
      method: "POST",
      body: JSON.stringify({ team_id: teamId, name: "Dashboard Generated Key" }),
    });
    setNewKeyReveal(res.api_key);
    setMsg("New API key issued. Copy it now — only the SHA-256 hash is stored.");
    onReload();
  }

  async function revokeKey(keyId: string) {
    await apiFetch(`/api/api-keys/${keyId}/revoke`, { method: "POST" });
    onReload();
  }

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-xl font-semibold text-white">
          {mode === "teams" ? "Teams & Multi-Tenancy" : mode === "keys" ? "API Keys" : "Budgets & Usage"}
        </h2>
        <p className="text-sm text-slate-400">
          Per-team isolation, SHA-256 hashed API keys, RPM limits, and atomic INR/token budget enforcement.
        </p>
      </div>

      {msg && (
        <div className="p-4 rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-sm text-emerald-300">
          <p>{msg}</p>
          {newKeyReveal && (
            <code className="block mt-2 p-2 rounded bg-navy-950 text-cyan-300 text-xs select-all">
              {newKeyReveal}
            </code>
          )}
        </div>
      )}
      {err && (
        <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-sm text-rose-300">
          {err}
        </div>
      )}

      {mode === "teams" && (
        <form onSubmit={createTeam} className="glass-card p-5 space-y-4">
          <h3 className="text-sm font-semibold text-white flex items-center gap-2">
            <Plus className="w-4 h-4 text-cyan-400" /> Create New Product Team
          </h3>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <input
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Team name (e.g. Payments ML)"
              className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white"
            />
            <select
              value={policy}
              onChange={(e) => setPolicy(e.target.value)}
              className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white"
            >
              <option value="cheapest">cheapest</option>
              <option value="fastest">fastest</option>
              <option value="best_quality">best_quality</option>
            </select>
            <input
              value={blockedTopics}
              onChange={(e) => setBlockedTopics(e.target.value)}
              placeholder="Blocked topics (comma-separated)"
              className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white"
            />
            <input
              type="number"
              value={rpm}
              onChange={(e) => setRpm(Number(e.target.value))}
              placeholder="RPM limit"
              className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white"
            />
            <input
              type="number"
              value={inrBudget}
              onChange={(e) => setInrBudget(Number(e.target.value))}
              placeholder="INR Budget"
              className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white"
            />
            <input
              type="number"
              value={tokenBudget}
              onChange={(e) => setTokenBudget(Number(e.target.value))}
              placeholder="Token Budget"
              className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white"
            />
          </div>
          <button
            type="submit"
            className="px-4 py-2 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-sm font-medium"
          >
            Create Team & Provision Key
          </button>
        </form>
      )}

      {mode !== "keys" && (
        <div className="glass-card p-5 overflow-x-auto">
          <table className="w-full text-sm text-left">
            <thead className="text-xs uppercase text-slate-400 border-b border-slate-800">
              <tr>
                <th className="py-2 pr-3">Team</th>
                <th className="py-2 pr-3">Policy</th>
                <th className="py-2 pr-3">RPM</th>
                <th className="py-2 pr-3">INR Spend / Budget</th>
                <th className="py-2 pr-3">Tokens</th>
                <th className="py-2 pr-3">Blocked Topics</th>
                <th className="py-2">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {teams.map((t) => {
                const pct = t.inr_budget > 0 ? Math.min(100, (t.inr_spent / t.inr_budget) * 100) : 0;
                return (
                  <tr key={t.id} className="hover:bg-slate-800/30">
                    <td className="py-3 pr-3">
                      <div className="font-medium text-white">{t.name}</div>
                      <div className="text-[11px] font-mono text-slate-500">{t.id}</div>
                    </td>
                    <td className="py-3 pr-3">
                      <span className="text-xs px-2 py-0.5 rounded bg-blue-500/15 text-blue-300">
                        {t.routing_policy}
                      </span>
                    </td>
                    <td className="py-3 pr-3 text-slate-300">{t.rpm_limit}/min</td>
                    <td className="py-3 pr-3 min-w-[180px]">
                      <div className="text-xs text-slate-200 mb-1">
                        ₹{t.inr_spent.toFixed(4)} / ₹{t.inr_budget.toFixed(2)}
                      </div>
                      <div className="h-1.5 w-full rounded-full bg-slate-800 overflow-hidden">
                        <div
                          className={`h-full ${pct > 80 ? "bg-rose-500" : "bg-cyan-400"}`}
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                    </td>
                    <td className="py-3 pr-3 text-xs text-slate-300">
                      {t.tokens_used.toLocaleString()} / {t.token_budget.toLocaleString()}
                    </td>
                    <td className="py-3 pr-3 text-xs text-slate-400">
                      {t.blocked_topics.length ? t.blocked_topics.join(", ") : "None"}
                    </td>
                    <td className="py-3 space-x-2 whitespace-nowrap">
                      <button
                        onClick={() => issueKey(t.id)}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-cyan-500/15 text-cyan-300 hover:bg-cyan-500/25 text-xs"
                      >
                        <KeyRound className="w-3 h-3" /> New Key
                      </button>
                      <button
                        onClick={() => toggleActive(t)}
                        className={`px-2.5 py-1 rounded text-xs ${
                          t.is_active
                            ? "bg-emerald-500/15 text-emerald-300"
                            : "bg-slate-700 text-slate-300"
                        }`}
                      >
                        {t.is_active ? "Active" : "Paused"}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {mode === "keys" && (
        <div className="glass-card p-5 overflow-x-auto">
          <table className="w-full text-sm text-left">
            <thead className="text-xs uppercase text-slate-400 border-b border-slate-800">
              <tr>
                <th className="py-2 pr-3">Prefix (Masked)</th>
                <th className="py-2 pr-3">Team</th>
                <th className="py-2 pr-3">Label</th>
                <th className="py-2 pr-3">RPM</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {apiKeys.map((k) => (
                <tr key={k.id} className="hover:bg-slate-800/30">
                  <td className="py-2.5 pr-3 font-mono text-xs text-cyan-300">{k.key_prefix}</td>
                  <td className="py-2.5 pr-3 text-white">{k.team_name}</td>
                  <td className="py-2.5 pr-3 text-slate-300">{k.name}</td>
                  <td className="py-2.5 pr-3 text-slate-400">{k.rpm_limit || "Team default"}</td>
                  <td className="py-2.5 pr-3">
                    <span
                      className={`text-xs px-2 py-0.5 rounded-full ${
                        k.is_active ? "bg-emerald-500/15 text-emerald-300" : "bg-rose-500/15 text-rose-300"
                      }`}
                    >
                      {k.is_active ? "Active" : "Revoked"}
                    </span>
                  </td>
                  <td className="py-2.5">
                    {k.is_active && (
                      <button
                        onClick={() => revokeKey(k.id)}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-rose-500/15 text-rose-300 hover:bg-rose-500/25 text-xs"
                      >
                        <Trash2 className="w-3 h-3" /> Revoke
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
