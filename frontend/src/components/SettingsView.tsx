"use client";

import { useEffect, useState } from "react";
import { ShieldCheck } from "lucide-react";
import { apiFetch } from "@/lib/api";

export function SettingsView() {
  const [settings, setSettings] = useState<Record<string, unknown> | null>(null);

  useEffect(() => {
    apiFetch<Record<string, unknown>>("/api/settings").then(setSettings).catch(() => {});
  }, []);

  if (!settings) {
    return <div className="glass-card p-6 text-sm text-slate-400">Loading platform settings...</div>;
  }

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-xl font-semibold text-white">Platform Settings</h2>
        <p className="text-sm text-slate-400">Runtime environment status and security disclosures.</p>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {Object.entries(settings)
          .filter(([k]) => k !== "pii_limitation_note")
          .map(([k, v]) => (
            <div key={k} className="glass-card p-4 flex items-center justify-between">
              <span className="text-xs font-mono text-slate-400">{k}</span>
              <span className="text-sm font-semibold text-cyan-300">{String(v)}</span>
            </div>
          ))}
      </div>

      <div className="glass-card p-5 border-amber-500/30 flex items-start gap-3">
        <ShieldCheck className="w-5 h-5 text-amber-400 shrink-0 mt-0.5" />
        <div>
          <h3 className="text-sm font-semibold text-amber-300">PII Detection Scope & Limitation</h3>
          <p className="text-xs text-slate-300 mt-1">{String(settings.pii_limitation_note)}</p>
        </div>
      </div>
    </div>
  );
}
