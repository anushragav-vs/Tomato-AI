"use client";

import { useEffect, useState } from "react";
import { FlaskConical, Play } from "lucide-react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apiFetch } from "@/lib/api";
import type { PromptItem } from "./types";

interface EvalRun {
  id: string;
  name: string;
  status: string;
  summary: {
    comparisons?: {
      prompt_version: number;
      model: string;
      avg_accuracy: number;
      avg_latency_ms: number;
      total_cost_inr: number;
    }[];
  };
  created_at: string;
}

export function EvaluationsView({ prompts }: { prompts: PromptItem[] }) {
  const [runs, setRuns] = useState<EvalRun[]>([]);
  const [datasets, setDatasets] = useState<{ id: string; name: string; case_count: number }[]>([]);
  const [running, setRunning] = useState(false);

  async function load() {
    const [r, d] = await Promise.all([
      apiFetch<EvalRun[]>("/api/evaluations/runs"),
      apiFetch<{ id: string; name: string; case_count: number }[]>("/api/evaluations/datasets"),
    ]);
    setRuns(r);
    setDatasets(d);
  }

  useEffect(() => {
    load().catch(() => {});
  }, []);

  async function launchEval() {
    if (!datasets.length) return;
    setRunning(true);
    try {
      await apiFetch("/api/evaluations/runs", {
        method: "POST",
        body: JSON.stringify({
          name: "Prompt v1 vs v2 · Gemini vs Groq",
          dataset_id: datasets[0].id,
          prompt_template_id: prompts[0]?.id || null,
          prompt_versions: [1, 2],
          models: ["gemini-flash-latest", "openai/gpt-oss-120b"],
        }),
      });
      await load();
    } finally {
      setRunning(false);
    }
  }

  const latest = runs[0];
  const chartData = (latest?.summary?.comparisons || []).map((c) => ({
    label: `v${c.prompt_version} · ${c.model.split("-")[0]}`,
    accuracy_pct: Math.round(c.avg_accuracy * 100),
    latency_ms: c.avg_latency_ms,
  }));

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-xl font-semibold text-white">Evaluation Runner</h2>
          <p className="text-sm text-slate-400">
            Compare prompt versions and multiple LLM models on accuracy, latency, and INR cost.
          </p>
        </div>
        <button
          onClick={launchEval}
          disabled={running || !datasets.length}
          className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-gradient-to-r from-cyan-500 to-violet-600 text-white text-sm font-semibold disabled:opacity-50"
        >
          <Play className="w-4 h-4" />
          {running ? "Running Matrix..." : "Run Comparison Eval"}
        </button>
      </div>

      {chartData.length > 0 && (
        <div className="glass-card p-5">
          <h3 className="text-sm font-semibold text-white mb-4 flex items-center gap-2">
            <FlaskConical className="w-4 h-4 text-cyan-400" /> Latest Run Comparison ({latest.name})
          </h3>
          <ResponsiveContainer width="100%" height={260}>
            <BarChart data={chartData}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
              <XAxis dataKey="label" stroke="#94a3b8" fontSize={12} />
              <YAxis stroke="#94a3b8" fontSize={12} />
              <Tooltip contentStyle={{ backgroundColor: "#0a1020", borderColor: "#1e293b" }} />
              <Legend />
              <Bar dataKey="accuracy_pct" name="Accuracy (%)" fill="#06b6d4" radius={[6, 6, 0, 0]} />
              <Bar dataKey="latency_ms" name="Latency (ms)" fill="#8b5cf6" radius={[6, 6, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}

      <div className="glass-card p-5 overflow-x-auto">
        <h3 className="text-sm font-semibold text-white mb-3">Evaluation History</h3>
        {runs.length === 0 ? (
          <p className="text-sm text-slate-500 py-4">No evaluation runs yet. Click &ldquo;Run Comparison Eval&rdquo; above.</p>
        ) : (
          <table className="w-full text-sm text-left">
            <thead className="text-xs uppercase text-slate-400 border-b border-slate-800">
              <tr>
                <th className="py-2 pr-3">Run Name</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3">Comparisons</th>
                <th className="py-2">Timestamp</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {runs.map((r) => (
                <tr key={r.id}>
                  <td className="py-2.5 pr-3 text-white font-medium">{r.name}</td>
                  <td className="py-2.5 pr-3">
                    <span className="text-xs px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300">{r.status}</span>
                  </td>
                  <td className="py-2.5 pr-3 text-xs text-slate-300">
                    {(r.summary?.comparisons || []).map((c, idx) => (
                      <span key={idx} className="inline-block mr-3">
                        v{c.prompt_version}/{c.model}: <strong>{Math.round(c.avg_accuracy * 100)}%</strong> (₹{c.total_cost_inr.toFixed(5)})
                      </span>
                    ))}
                  </td>
                  <td className="py-2.5 text-xs text-slate-400">{new Date(r.created_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
