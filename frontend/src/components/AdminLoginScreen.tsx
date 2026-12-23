"use client";

import { useState } from "react";
import { Eye, EyeOff, Lock, ShieldCheck } from "lucide-react";
import { ADMIN_API_BASE } from "@/lib/api";
import { TomatoLogo } from "./TomatoLogo";

export function AdminLoginScreen({ onAuthenticated }: { onAuthenticated: () => void }) {
  const [adminKey, setAdminKey] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!adminKey.trim()) {
      setError("Enter the server-configured admin credential.");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${ADMIN_API_BASE}/api/auth/login`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ admin_key: adminKey.trim() }),
      });
      if (!res.ok) {
        let msg = "Invalid admin credential.";
        try {
          const data = await res.json();
          msg = data?.error?.message || msg;
        } catch {
          // ignore parse errors
        }
        setError(msg);
        return;
      }
      // Clear input from React state immediately; session lives in HttpOnly cookie only.
      setAdminKey("");
      onAuthenticated();
    } catch {
      setError("Unable to reach the backend API. Check your network or backend URL.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="min-h-screen bg-[#050914] flex items-center justify-center p-4">
      <div className="w-full max-w-md glass-card p-8 space-y-6 border border-cyan-500/20">
        <div className="flex flex-col items-center text-center space-y-3">
          <TomatoLogo className="w-12 h-12 drop-shadow-[0_0_16px_rgba(34,211,238,0.3)]" />
          <div>
            <h1 className="text-xl font-semibold tracking-tight bg-gradient-to-r from-cyan-300 via-sky-300 to-sky-400 bg-clip-text text-transparent">
              Tomato AI
            </h1>
            <p className="text-xs text-slate-400 mt-0.5">LLM Gateway Platform — Admin Sign In</p>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="admin-key-input" className="block text-xs font-medium text-slate-300 mb-1.5">
              Admin Credential
            </label>
            <div className="relative">
              <Lock className="w-4 h-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                id="admin-key-input"
                type={showKey ? "text" : "password"}
                autoComplete="off"
                value={adminKey}
                onChange={(e) => setAdminKey(e.target.value)}
                placeholder="Enter ADMIN_API_KEY"
                className="w-full bg-[#070e1d] border border-slate-700/80 focus:border-cyan-400/60 focus:outline-none focus:ring-2 focus:ring-cyan-400/20 rounded-lg pl-9 pr-10 py-2.5 text-sm text-white font-mono"
              />
              <button
                type="button"
                onClick={() => setShowKey((prev) => !prev)}
                aria-label={showKey ? "Hide credential" : "Show credential"}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-300"
              >
                {showKey ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
            </div>
          </div>

          {error && (
            <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-xs text-rose-300">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full py-2.5 rounded-lg bg-gradient-to-r from-cyan-500 to-sky-600 hover:from-cyan-400 hover:to-sky-500 text-white text-sm font-semibold transition disabled:opacity-50"
          >
            {loading ? "Signing in..." : "Sign in to Console"}
          </button>
        </form>

        <div className="pt-3 border-t border-slate-800/70 flex items-center justify-center gap-2 text-[11px] text-slate-500">
          <ShieldCheck className="w-3.5 h-3.5 text-cyan-400/70" />
          <span>Signed HttpOnly session cookie — credentials are never stored in browser storage.</span>
        </div>
      </div>
    </div>
  );
}
