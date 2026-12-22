"use client";

import { useState } from "react";
import { KeyRound, Play, ShieldAlert } from "lucide-react";
import { API_BASE, apiFetch } from "@/lib/api";

export function GatewayPlayground({ onTrafficSent }: { onTrafficSent: () => void }) {
  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState("auto");
  const [prompt, setPrompt] = useState("My phone number is 9876543210. Is my order eligible for a refund?");
  const [stream, setStream] = useState(false);
  const [chaosProvider, setChaosProvider] = useState("");
  const [loading, setLoading] = useState(false);
  const [responseText, setResponseText] = useState("");
  const [headersInfo, setHeadersInfo] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);

  async function provisionTestKey() {
    setError(null);
    try {
      const data = await apiFetch<{ api_key: string }>("/api/eval/team", {
        method: "POST",
        body: JSON.stringify({ rpm: 60, budget_inr: 500, blocked_topics: ["gambling"] }),
      });
      setApiKey(data.api_key);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function sendRequest() {
    if (!apiKey.trim()) {
      setError("Enter a team API key or click 'Provision Eval Key'.");
      return;
    }
    setLoading(true);
    setError(null);
    setResponseText("");
    setHeadersInfo({});

    const headers: Record<string, string> = {
      Authorization: `Bearer ${apiKey.trim()}`,
      "Content-Type": "application/json",
    };
    if (chaosProvider) {
      headers["X-Tomato-Chaos"] = `fail-provider=${chaosProvider}`;
    }

    try {
      const res = await fetch(`${API_BASE}/v1/chat/completions`, {
        method: "POST",
        headers,
        body: JSON.stringify({
          model,
          stream,
          temperature: stream ? 0.7 : 0.1,
          messages: [{ role: "user", content: prompt }],
        }),
      });

      const meta: Record<string, string> = {};
      [
        "X-Tomato-Request-Id",
        "X-Tomato-Provider",
        "X-Tomato-Route",
        "X-Tomato-Fallback",
        "X-Tomato-Cache",
        "X-Tomato-Mock",
        "X-Tomato-Gateway-Overhead-Ms",
        "X-Tomato-Provider-Latency-Ms",
        "X-Tomato-Upstream-Total-Ms",
        "X-Tomato-Fallback-Ms",
      ].forEach((h) => {
        const v = res.headers.get(h);
        if (v) meta[h] = v;
      });
      setHeadersInfo(meta);

      if (!res.ok) {
        const errBody = await res.text();
        setError(`HTTP ${res.status}: ${errBody}`);
        return;
      }

      if (stream && res.body) {
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let acc = "";
        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          const chunk = decoder.decode(value);
          for (const line of chunk.split("\n")) {
            if (!line.startsWith("data:")) continue;
            const raw = line.slice(5).trim();
            if (!raw || raw === "[DONE]") continue;
            try {
              const parsed = JSON.parse(raw);
              const token = parsed?.choices?.[0]?.delta?.content;
              if (token) {
                acc += token;
                setResponseText(acc);
              }
            } catch {
              // skip malformed line
            }
          }
        }
      } else {
        const json = await res.json();
        setResponseText(JSON.stringify(json, null, 2));
      }
      onTrafficSent();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-xl font-semibold text-white">API Gateway Playground</h2>
        <p className="text-sm text-slate-400">
          Test <code className="text-cyan-300">POST /v1/chat/completions</code> live with streaming, PII redaction, caching, and chaos fallback.
        </p>
      </div>

      <div className="glass-card p-5 space-y-4">
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div className="md:col-span-2">
            <label className="text-xs text-slate-400 block mb-1">Bearer API Key</label>
            <div className="flex gap-2">
              <input
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder="sk-tomato-..."
                className="flex-1 bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white font-mono"
              />
              <button
                onClick={provisionTestKey}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-cyan-500/15 border border-cyan-500/30 text-cyan-300 hover:bg-cyan-500/25 text-xs font-medium whitespace-nowrap"
              >
                <KeyRound className="w-3.5 h-3.5" />
                Provision Eval Key
              </button>
            </div>
          </div>

          <div>
            <label className="text-xs text-slate-400 block mb-1">Model</label>
            <select
              value={model}
              onChange={(e) => setModel(e.target.value)}
              className="w-full bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white"
            >
              <option value="auto">auto (Team Policy)</option>
              <option value="gemini-flash-latest">gemini-flash-latest (Gemini Live)</option>
              <option value="openai/gpt-oss-120b">openai/gpt-oss-120b (Groq Live)</option>
              <option value="unknown-model-xyz">unknown-model-xyz (Fallback test)</option>
            </select>
          </div>
        </div>

        <div>
          <label className="text-xs text-slate-400 block mb-1">User Prompt</label>
          <textarea
            rows={3}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            className="w-full bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white"
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-4">
            <label className="inline-flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={stream}
                onChange={(e) => setStream(e.target.checked)}
                className="rounded border-slate-600 bg-navy-950 text-cyan-500"
              />
              Enable SSE Streaming
            </label>

            <div className="inline-flex items-center gap-2 text-sm text-amber-300">
              <ShieldAlert className="w-4 h-4" />
              <span>Chaos Header:</span>
              <select
                value={chaosProvider}
                onChange={(e) => setChaosProvider(e.target.value)}
                className="bg-navy-950 border border-amber-500/30 rounded-lg px-2.5 py-1 text-xs text-amber-200"
              >
                <option value="">None (Normal)</option>
                <option value="gemini">fail-provider=gemini</option>
                <option value="groq">fail-provider=groq</option>
              </select>
            </div>
          </div>

          <button
            onClick={sendRequest}
            disabled={loading}
            className="inline-flex items-center gap-2 px-5 py-2.5 rounded-lg bg-gradient-to-r from-cyan-500 to-blue-600 hover:from-cyan-400 hover:to-blue-500 text-white text-sm font-semibold disabled:opacity-50"
          >
            <Play className="w-4 h-4" />
            {loading ? "Sending..." : "Send Request"}
          </button>
        </div>

        {error && (
          <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-sm text-rose-300">
            {error}
          </div>
        )}

        {Object.keys(headersInfo).length > 0 && (
          <div className="space-y-3">
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="p-3 rounded-lg bg-navy-950/80 border border-cyan-500/20">
                <div className="text-[11px] uppercase tracking-wider text-slate-400">Gateway Overhead</div>
                <div className="text-lg font-bold text-cyan-300 font-mono mt-0.5">
                  {headersInfo["X-Tomato-Gateway-Overhead-Ms"] ?? "—"} ms
                </div>
              </div>
              <div className="p-3 rounded-lg bg-navy-950/80 border border-emerald-500/20">
                <div className="text-[11px] uppercase tracking-wider text-slate-400">Provider Latency</div>
                <div className="text-lg font-bold text-emerald-300 font-mono mt-0.5">
                  {headersInfo["X-Tomato-Provider-Latency-Ms"] ?? "—"} ms
                </div>
              </div>
              <div className="p-3 rounded-lg bg-navy-950/80 border border-blue-500/20">
                <div className="text-[11px] uppercase tracking-wider text-slate-400">Total Upstream</div>
                <div className="text-lg font-bold text-blue-300 font-mono mt-0.5">
                  {headersInfo["X-Tomato-Upstream-Total-Ms"] ?? "—"} ms
                </div>
              </div>
              <div className="p-3 rounded-lg bg-navy-950/80 border border-amber-500/20">
                <div className="text-[11px] uppercase tracking-wider text-slate-400">Fallback Overhead</div>
                <div className="text-lg font-bold text-amber-300 font-mono mt-0.5">
                  {headersInfo["X-Tomato-Fallback-Ms"] ?? "0"} ms
                </div>
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              {[
                "X-Tomato-Request-Id",
                "X-Tomato-Provider",
                "X-Tomato-Route",
                "X-Tomato-Fallback",
                "X-Tomato-Cache",
                "X-Tomato-Mock",
              ]
                .filter((k) => headersInfo[k])
                .map((k) => (
                  <span
                    key={k}
                    className="text-xs px-2.5 py-1 rounded-full bg-navy-800 border border-cyan-500/20 text-cyan-200 font-mono"
                  >
                    {k.replace("X-Tomato-", "")}: <strong>{headersInfo[k]}</strong>
                  </span>
                ))}
            </div>
          </div>
        )}

        {responseText && (
          <pre className="p-4 rounded-lg bg-navy-950 border border-slate-800 text-xs text-emerald-300 overflow-x-auto whitespace-pre-wrap max-h-96">
            {responseText}
          </pre>
        )}
      </div>
    </div>
  );
}
