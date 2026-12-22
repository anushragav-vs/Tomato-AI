"use client";

import { useState } from "react";
import { CheckCircle2, Trash2 } from "lucide-react";
import { apiFetch } from "@/lib/api";
import type { CacheItem, PromptItem } from "./types";

export function CacheAndPromptsView({
  mode,
  cacheEntries,
  prompts,
  onReload,
}: {
  mode: "cache" | "prompts";
  cacheEntries: CacheItem[];
  prompts: PromptItem[];
  onReload: () => void;
}) {
  const [slug, setSlug] = useState("");
  const [name, setName] = useState("");
  const [systemPrompt, setSystemPrompt] = useState("You are Tomato AI assistant for {{customer_name}}.");
  const [userTemplate, setUserTemplate] = useState("Help with order {{order_id}}.");
  const [msg, setMsg] = useState<string | null>(null);

  async function clearCache() {
    const res = await apiFetch<{ deleted: number }>("/api/cache", { method: "DELETE" });
    setMsg(`Cleared ${res.deleted} cached entries.`);
    onReload();
  }

  async function createPrompt(e: React.FormEvent) {
    e.preventDefault();
    await apiFetch("/api/prompts", {
      method: "POST",
      body: JSON.stringify({
        slug,
        name,
        system_prompt: systemPrompt,
        user_template: userTemplate,
        variables: ["customer_name", "order_id"],
      }),
    });
    setSlug("");
    setName("");
    setMsg("Prompt template created with v1 active.");
    onReload();
  }

  async function promote(templateId: string, versionNumber: number) {
    await apiFetch(`/api/prompts/${templateId}/promote/${versionNumber}`, { method: "POST" });
    setMsg(`Atomically promoted version v${versionNumber} with zero downtime.`);
    onReload();
  }

  if (mode === "cache") {
    return (
      <div className="space-y-5">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-xl font-semibold text-white">Semantic Cache</h2>
            <p className="text-sm text-slate-400">
              Partitioned by team, prompt version, policy, system prompt, tools & schema. PII is never cached.
            </p>
          </div>
          <button
            onClick={clearCache}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-rose-500/15 border border-rose-500/30 text-rose-300 hover:bg-rose-500/25 text-xs font-medium"
          >
            <Trash2 className="w-3.5 h-3.5" /> Invalidate All
          </button>
        </div>

        {msg && <div className="p-3 rounded-lg bg-cyan-500/10 border border-cyan-500/30 text-xs text-cyan-200">{msg}</div>}

        <div className="glass-card p-5 overflow-x-auto">
          {cacheEntries.length === 0 ? (
            <p className="text-sm text-slate-500 py-6 text-center">
              No active cache entries yet. Send two identical non-streaming prompts with low temperature to observe a cache HIT.
            </p>
          ) : (
            <table className="w-full text-sm text-left">
              <thead className="text-xs uppercase text-slate-400 border-b border-slate-800">
                <tr>
                  <th className="py-2 pr-3">Redacted Query</th>
                  <th className="py-2 pr-3">Team</th>
                  <th className="py-2 pr-3">Provider / Model</th>
                  <th className="py-2 pr-3">Policy</th>
                  <th className="py-2">Hits</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {cacheEntries.map((c) => (
                  <tr key={c.id}>
                    <td className="py-2.5 pr-3 text-slate-200 max-w-md truncate">{c.query_text_redacted}</td>
                    <td className="py-2.5 pr-3 font-mono text-xs text-slate-400">{c.team_id}</td>
                    <td className="py-2.5 pr-3 text-xs text-cyan-300">{c.provider} / {c.model}</td>
                    <td className="py-2.5 pr-3 text-xs text-slate-300">{c.routing_policy}</td>
                    <td className="py-2.5 font-semibold text-emerald-300">{c.hit_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-xl font-semibold text-white">Prompt Registry & Versioning</h2>
        <p className="text-sm text-slate-400">
          Compare prompt versions side-by-side and promote or roll back atomically without redeploying.
        </p>
      </div>

      {msg && <div className="p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-xs text-emerald-300">{msg}</div>}

      <form onSubmit={createPrompt} className="glass-card p-5 space-y-3">
        <h3 className="text-sm font-semibold text-white">Create Prompt Template</h3>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <input
            required
            value={slug}
            onChange={(e) => setSlug(e.target.value)}
            placeholder="slug (e.g. eta-explainer)"
            className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white font-mono"
          />
          <input
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Display name"
            className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white"
          />
          <textarea
            rows={2}
            value={systemPrompt}
            onChange={(e) => setSystemPrompt(e.target.value)}
            placeholder="System prompt"
            className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-xs text-white"
          />
          <textarea
            rows={2}
            value={userTemplate}
            onChange={(e) => setUserTemplate(e.target.value)}
            placeholder="User template"
            className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-xs text-white"
          />
        </div>
        <button type="submit" className="px-4 py-2 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-sm text-white font-medium">
          Create Prompt
        </button>
      </form>

      <div className="space-y-4">
        {prompts.map((p) => (
          <div key={p.id} className="glass-card p-5 space-y-4">
            <div className="flex items-center justify-between">
              <div>
                <h3 className="text-base font-semibold text-white">{p.name}</h3>
                <p className="text-xs font-mono text-slate-400">
                  {p.slug} · Active: <span className="text-emerald-300">v{p.active_version_number}</span>
                </p>
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {p.versions.map((v) => (
                <div
                  key={v.id}
                  className={`p-4 rounded-xl border ${
                    v.is_active
                      ? "bg-emerald-500/5 border-emerald-500/35"
                      : "bg-navy-950/70 border-slate-800"
                  }`}
                >
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-sm font-semibold text-white">Version v{v.version_number}</span>
                    {v.is_active ? (
                      <span className="inline-flex items-center gap-1 text-[11px] text-emerald-300">
                        <CheckCircle2 className="w-3.5 h-3.5" /> Active
                      </span>
                    ) : (
                      <button
                        onClick={() => promote(p.id, v.version_number)}
                        className="text-xs px-2.5 py-1 rounded bg-cyan-500/20 text-cyan-300 hover:bg-cyan-500/30"
                      >
                        Promote v{v.version_number}
                      </button>
                    )}
                  </div>
                  <p className="text-xs text-slate-300 whitespace-pre-wrap">{v.system_prompt}</p>
                  <p className="text-[11px] text-slate-500 mt-2">Note: {v.change_note || "—"}</p>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
