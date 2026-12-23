"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Bot,
  Database,
  FileCode2,
  FlaskConical,
  IndianRupee,
  KeyRound,
  LayoutDashboard,
  LogOut,
  Menu,
  Route,
  Server,
  Settings,
  Terminal,
  Users,
  X,
} from "lucide-react";
import { apiFetch, AuthRequiredError } from "@/lib/api";
import { AdminLoginScreen } from "@/components/AdminLoginScreen";
import { CacheAndPromptsView } from "@/components/CacheAndPromptsView";
import { EvaluationsView } from "@/components/EvaluationsView";
import { GatewayPlayground } from "@/components/GatewayPlayground";
import { OverviewView } from "@/components/OverviewView";
import { ProvidersAndRoutingView } from "@/components/ProvidersAndRoutingView";
import { RefundAgentView } from "@/components/RefundAgentView";
import { SettingsView } from "@/components/SettingsView";
import { TeamsAndKeysView } from "@/components/TeamsAndKeysView";
import { TomatoLogo } from "@/components/TomatoLogo";
import { TracesView } from "@/components/TracesView";
import type {
  APIKeyItem,
  CacheItem,
  OverviewData,
  PromptItem,
  ProviderItem,
  RoutingPolicyItem,
  TeamItem,
} from "@/components/types";

type NavId =
  | "overview"
  | "gateway"
  | "teams"
  | "keys"
  | "providers"
  | "routing"
  | "budgets"
  | "cache"
  | "prompts"
  | "evaluations"
  | "traces"
  | "agent"
  | "settings";

interface NavItem {
  id: NavId;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}

const NAV_GROUPS: { title: string; items: NavItem[] }[] = [
  {
    title: "PLATFORM",
    items: [
      { id: "overview", label: "Overview", icon: LayoutDashboard },
      { id: "gateway", label: "API Gateway", icon: Terminal },
      { id: "teams", label: "Teams", icon: Users },
      { id: "keys", label: "API Keys", icon: KeyRound },
    ],
  },
  {
    title: "AI INFRASTRUCTURE",
    items: [
      { id: "providers", label: "Providers", icon: Server },
      { id: "routing", label: "Routing Policies", icon: Route },
      { id: "cache", label: "Semantic Cache", icon: Database },
      { id: "prompts", label: "Prompt Registry", icon: FileCode2 },
    ],
  },
  {
    title: "OPERATIONS",
    items: [
      { id: "budgets", label: "Budgets & Usage", icon: IndianRupee },
      { id: "evaluations", label: "Evaluations", icon: FlaskConical },
      { id: "traces", label: "Traces", icon: Activity },
      { id: "agent", label: "Refund Agent", icon: Bot },
    ],
  },
  {
    title: "SYSTEM",
    items: [{ id: "settings", label: "Settings", icon: Settings }],
  },
];

const ALL_NAV_ITEMS: NavItem[] = NAV_GROUPS.flatMap((g) => g.items);

export default function DashboardPage() {
  const [active, setActive] = useState<NavId>("overview");
  const [mobileOpen, setMobileOpen] = useState(false);

  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [teams, setTeams] = useState<TeamItem[]>([]);
  const [apiKeys, setApiKeys] = useState<APIKeyItem[]>([]);
  const [providers, setProviders] = useState<ProviderItem[]>([]);
  const [policies, setPolicies] = useState<RoutingPolicyItem[]>([]);
  const [cacheEntries, setCacheEntries] = useState<CacheItem[]>([]);
  const [prompts, setPrompts] = useState<PromptItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [authRequired, setAuthRequired] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);

  const checkAuth = useCallback(async () => {
    try {
      const status = await apiFetch<{ authenticated: boolean; auth_required: boolean }>("/api/auth/status");
      setAuthRequired(status.auth_required);
      setAuthenticated(status.authenticated);
    } catch {
      // Allow UI to show connection error cleanly on overview if backend is unreachable
      setAuthRequired(false);
      setAuthenticated(true);
    } finally {
      setAuthChecked(true);
    }
  }, []);

  const handleLogout = useCallback(async () => {
    try {
      await apiFetch("/api/auth/logout", { method: "POST" });
    } catch {
      // ignore
    }
    setAuthenticated(false);
  }, []);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ov, tm, ks, pr, po, cc, pm] = await Promise.all([
        apiFetch<OverviewData>("/api/overview"),
        apiFetch<TeamItem[]>("/api/teams"),
        apiFetch<APIKeyItem[]>("/api/api-keys"),
        apiFetch<ProviderItem[]>("/api/providers"),
        apiFetch<RoutingPolicyItem[]>("/api/routing-policies"),
        apiFetch<CacheItem[]>("/api/cache"),
        apiFetch<PromptItem[]>("/api/prompts"),
      ]);
      setOverview(ov);
      setTeams(tm);
      setApiKeys(ks);
      setProviders(pr);
      setPolicies(po);
      setCacheEntries(cc);
      setPrompts(pm);
    } catch (e) {
      if (e instanceof AuthRequiredError) {
        setAuthRequired(true);
        setAuthenticated(false);
        return;
      }
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    checkAuth();
  }, [checkAuth]);

  useEffect(() => {
    if (authChecked && (!authRequired || authenticated)) {
      loadAll();
    }
  }, [authChecked, authRequired, authenticated, loadAll]);

  if (!authChecked) {
    return (
      <div className="min-h-screen bg-navy-950 flex items-center justify-center text-sm text-slate-400">
        Connecting to Tomato AI...
      </div>
    );
  }

  if (authRequired && !authenticated) {
    return <AdminLoginScreen onAuthenticated={() => setAuthenticated(true)} />;
  }

  return (
    <div className="min-h-screen flex bg-navy-950 text-slate-200">
      {/* Mobile backdrop overlay */}
      {mobileOpen && (
        <div
          className="fixed inset-0 z-30 bg-slate-950/70 backdrop-blur-sm lg:hidden"
          onClick={() => setMobileOpen(false)}
          aria-hidden="true"
        />
      )}

      {/* Sidebar */}
      <aside
        aria-label="Primary navigation"
        className={`fixed inset-y-0 left-0 z-40 w-[260px] shrink-0 bg-[#070d1b] border-r border-slate-800/80 flex flex-col transition-transform duration-200 ease-out lg:static lg:translate-x-0 ${
          mobileOpen ? "translate-x-0 shadow-2xl shadow-black/60" : "-translate-x-full"
        }`}
      >
        {/* Brand Header */}
        <div className="px-5 py-5 border-b border-slate-800/70 flex items-center justify-between">
          <div className="flex items-center gap-3 min-w-0">
            <TomatoLogo className="w-9 h-9 shrink-0 drop-shadow-[0_0_10px_rgba(34,211,238,0.22)]" />
            <div className="min-w-0">
              <div className="text-[17px] font-semibold tracking-tight leading-tight bg-gradient-to-r from-cyan-300 via-sky-300 to-sky-400 bg-clip-text text-transparent">
                Tomato AI
              </div>
              <div className="text-[11px] font-medium text-slate-400/90 tracking-wide mt-0.5 truncate">
                LLM Gateway Platform
              </div>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setMobileOpen(false)}
            aria-label="Close navigation menu"
            className="lg:hidden p-1.5 rounded-md text-slate-400 hover:text-white hover:bg-slate-800/70 transition-colors"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Grouped Navigation */}
        <nav className="flex-1 overflow-y-auto px-3 py-4 space-y-5">
          {NAV_GROUPS.map((group, groupIdx) => (
            <div
              key={group.title}
              className={groupIdx > 0 ? "pt-4 border-t border-slate-800/60" : ""}
            >
              <div className="px-3 mb-2 text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-500">
                {group.title}
              </div>
              <div className="space-y-0.5">
                {group.items.map((item) => {
                  const Icon = item.icon;
                  const isActive = active === item.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => {
                        setActive(item.id);
                        setMobileOpen(false);
                      }}
                      aria-current={isActive ? "page" : undefined}
                      className={`group relative w-full flex items-center gap-3 px-3 py-2.5 rounded-lg text-[13px] font-medium transition-all duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/50 ${
                        isActive
                          ? "bg-cyan-500/12 text-white shadow-[inset_0_0_0_1px_rgba(34,211,238,0.18),0_0_18px_rgba(6,182,212,0.08)]"
                          : "text-slate-400 hover:text-slate-100 hover:bg-slate-800/55"
                      }`}
                    >
                      {isActive && (
                        <span
                          className="absolute left-0 top-1/2 -translate-y-1/2 w-[3px] h-5 rounded-r-full bg-gradient-to-b from-cyan-300 to-sky-500 shadow-[0_0_8px_rgba(34,211,238,0.75)]"
                          aria-hidden="true"
                        />
                      )}
                      <Icon
                        className={`w-[17px] h-[17px] shrink-0 transition-colors ${
                          isActive
                            ? "text-cyan-300"
                            : "text-slate-500 group-hover:text-slate-300"
                        }`}
                      />
                      <span className="truncate">{item.label}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </nav>

        {/* Footer */}
        <div className="px-5 py-3.5 border-t border-slate-800/70 flex items-center justify-between text-[11px] text-slate-500">
          {authRequired && authenticated ? (
            <button
              type="button"
              onClick={handleLogout}
              className="inline-flex items-center gap-1.5 text-slate-400 hover:text-rose-300 transition-colors"
            >
              <LogOut className="w-3.5 h-3.5" />
              Sign Out
            </button>
          ) : (
            <span>India AI Open</span>
          )}
          <span className="px-1.5 py-0.5 rounded bg-slate-800/80 text-slate-400 font-mono text-[10px]">
            v1.0
          </span>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex-1 flex flex-col min-w-0">
        <header className="h-14 border-b border-slate-800/80 bg-navy-900/60 backdrop-blur px-4 lg:px-8 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              aria-label="Open navigation menu"
              className="lg:hidden p-1.5 rounded-md text-slate-300 hover:bg-slate-800/70 transition-colors"
            >
              <Menu className="w-5 h-5" />
            </button>
            <span className="text-sm font-medium text-slate-200 capitalize">
              {ALL_NAV_ITEMS.find((n) => n.id === active)?.label}
            </span>
          </div>
          <div className="flex items-center gap-2 text-xs">
            <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
            <span className="text-slate-400">Gateway Online</span>
          </div>
        </header>

        <main className="flex-1 p-4 lg:p-8 max-w-7xl w-full mx-auto">
          {active === "overview" && (
            <OverviewView data={overview} loading={loading} error={error} onRefresh={loadAll} />
          )}
          {active === "gateway" && <GatewayPlayground onTrafficSent={loadAll} />}
          {active === "teams" && (
            <TeamsAndKeysView mode="teams" teams={teams} apiKeys={apiKeys} onReload={loadAll} />
          )}
          {active === "keys" && (
            <TeamsAndKeysView mode="keys" teams={teams} apiKeys={apiKeys} onReload={loadAll} />
          )}
          {active === "budgets" && (
            <TeamsAndKeysView mode="budgets" teams={teams} apiKeys={apiKeys} onReload={loadAll} />
          )}
          {active === "providers" && (
            <ProvidersAndRoutingView mode="providers" providers={providers} policies={policies} onReload={loadAll} />
          )}
          {active === "routing" && (
            <ProvidersAndRoutingView mode="routing" providers={providers} policies={policies} onReload={loadAll} />
          )}
          {active === "cache" && (
            <CacheAndPromptsView mode="cache" cacheEntries={cacheEntries} prompts={prompts} onReload={loadAll} />
          )}
          {active === "prompts" && (
            <CacheAndPromptsView mode="prompts" cacheEntries={cacheEntries} prompts={prompts} onReload={loadAll} />
          )}
          {active === "evaluations" && <EvaluationsView prompts={prompts} />}
          {active === "traces" && <TracesView teams={teams} />}
          {active === "agent" && <RefundAgentView onActivity={loadAll} />}
          {active === "settings" && <SettingsView />}
        </main>
      </div>
    </div>
  );
}
