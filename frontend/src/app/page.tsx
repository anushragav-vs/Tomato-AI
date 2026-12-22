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
  Menu,
  Route,
  Server,
  Settings,
  Terminal,
  Users,
  X,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import { CacheAndPromptsView } from "@/components/CacheAndPromptsView";
import { EvaluationsView } from "@/components/EvaluationsView";
import { GatewayPlayground } from "@/components/GatewayPlayground";
import { OverviewView } from "@/components/OverviewView";
import { ProvidersAndRoutingView } from "@/components/ProvidersAndRoutingView";
import { RefundAgentView } from "@/components/RefundAgentView";
import { SettingsView } from "@/components/SettingsView";
import { TeamsAndKeysView } from "@/components/TeamsAndKeysView";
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

const NAV_ITEMS: { id: NavId; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "gateway", label: "API Gateway", icon: Terminal },
  { id: "teams", label: "Teams", icon: Users },
  { id: "keys", label: "API Keys", icon: KeyRound },
  { id: "providers", label: "Providers", icon: Server },
  { id: "routing", label: "Routing Policies", icon: Route },
  { id: "budgets", label: "Budgets & Usage", icon: IndianRupee },
  { id: "cache", label: "Semantic Cache", icon: Database },
  { id: "prompts", label: "Prompt Registry", icon: FileCode2 },
  { id: "evaluations", label: "Evaluations", icon: FlaskConical },
  { id: "traces", label: "Traces", icon: Activity },
  { id: "agent", label: "Refund Agent", icon: Bot },
  { id: "settings", label: "Settings", icon: Settings },
];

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
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  return (
    <div className="min-h-screen flex bg-navy-950 text-slate-200">
      {/* Sidebar */}
      <aside
        className={`fixed inset-y-0 left-0 z-40 w-64 bg-navy-900 border-r border-cyan-500/10 flex flex-col transition-transform lg:static lg:translate-x-0 ${
          mobileOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="p-5 border-b border-slate-800/80 flex items-center justify-between">
          <div>
            <div className="text-lg font-bold bg-gradient-to-r from-cyan-400 via-blue-400 to-violet-400 bg-clip-text text-transparent">
              Tomato AI
            </div>
            <div className="text-[11px] text-slate-400">The LLM Gateway 40 Teams Ship On</div>
          </div>
          <button onClick={() => setMobileOpen(false)} className="lg:hidden text-slate-400">
            <X className="w-5 h-5" />
          </button>
        </div>

        <nav className="flex-1 overflow-y-auto p-3 space-y-1">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const isActive = active === item.id;
            return (
              <button
                key={item.id}
                onClick={() => {
                  setActive(item.id);
                  setMobileOpen(false);
                }}
                className={`w-full flex items-center gap-3 px-3 py-2 rounded-lg text-sm font-medium transition ${
                  isActive
                    ? "bg-gradient-to-r from-cyan-500/20 to-blue-500/10 text-cyan-300 border border-cyan-500/30"
                    : "text-slate-400 hover:text-white hover:bg-slate-800/50 border border-transparent"
                }`}
              >
                <Icon className="w-4 h-4 shrink-0" />
                {item.label}
              </button>
            );
          })}
        </nav>

        <div className="p-4 border-t border-slate-800/80 text-[11px] text-slate-500">
          India AI Open · Round 2 · Scale
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex-1 flex flex-col min-w-0">
        <header className="h-14 border-b border-slate-800/80 bg-navy-900/60 backdrop-blur px-4 lg:px-8 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <button onClick={() => setMobileOpen(true)} className="lg:hidden text-slate-300">
              <Menu className="w-5 h-5" />
            </button>
            <span className="text-sm font-medium text-slate-200 capitalize">
              {NAV_ITEMS.find((n) => n.id === active)?.label}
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
