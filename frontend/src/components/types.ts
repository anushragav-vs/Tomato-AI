export interface OverviewData {
  total_requests: number;
  successful_requests: number;
  failed_requests: number;
  error_rate: number;
  p50_latency_ms: number;
  p95_latency_ms: number;
  avg_latency_ms: number;
  total_spend_inr: number;
  total_tokens: number;
  active_teams: number;
  cache_hit_rate: number;
  fallback_count: number;
  pii_redactions: number;
  spend_by_team: { team: string; spend_inr: number }[];
  provider_usage: { provider: string; requests: number; tokens: number }[];
  provider_health: {
    name: string;
    display_name: string;
    is_enabled: boolean;
    live_configured: boolean;
    circuit_state: string;
    consecutive_failures: number;
    total_failures: number;
    avg_latency_ms: number;
    default_model: string;
  }[];
  recent_traces: TraceItem[];
}

export interface TeamItem {
  id: string;
  name: string;
  description: string;
  rpm_limit: number;
  token_budget: number;
  inr_budget: number;
  routing_policy: string;
  blocked_topics: string[];
  is_active: boolean;
  api_key_count: number;
  tokens_used: number;
  inr_spent: number;
  created_at: string;
}

export interface APIKeyItem {
  id: string;
  team_id: string;
  team_name: string;
  name: string;
  key_prefix: string;
  rpm_limit: number | null;
  is_active: boolean;
  last_used_at: string | null;
  created_at: string;
}

export interface ProviderItem {
  id: string;
  name: string;
  display_name: string;
  default_model: string;
  available_models: string[];
  input_price_inr_per_1m: number;
  output_price_inr_per_1m: number;
  avg_latency_ms: number;
  quality_score: number;
  priority: number;
  is_enabled: boolean;
  live_configured: boolean;
  circuit_breaker: {
    state: string;
    consecutive_failures: number;
    total_failures: number;
    total_requests: number;
    avg_latency_ms: number;
  };
}

export interface RoutingPolicyItem {
  id: string;
  name: string;
  display_name: string;
  strategy: string;
  description: string;
  provider_order: string[];
  fallback_enabled: boolean;
  ab_test_enabled: boolean;
  ab_split_ratio: number;
  ab_secondary_provider: string | null;
  is_default: boolean;
}

export interface CacheItem {
  id: string;
  team_id: string;
  prompt_version: string;
  routing_policy: string;
  query_text_redacted: string;
  provider: string;
  model: string;
  hit_count: number;
  expires_at: string;
  created_at: string;
}

export interface PromptVersionItem {
  id: string;
  version_number: number;
  system_prompt: string;
  user_template: string;
  variables: string[];
  change_note: string;
  is_active: boolean;
  created_by: string;
  created_at: string;
}

export interface PromptItem {
  id: string;
  slug: string;
  name: string;
  description: string;
  team_id: string | null;
  active_version_number: number;
  active_version_id: string | null;
  versions: PromptVersionItem[];
}

export interface TraceItem {
  request_id: string;
  team_id?: string | null;
  team_name?: string | null;
  selected_provider?: string;
  provider?: string;
  model: string;
  selected_route?: string;
  route?: string;
  input_tokens?: number;
  output_tokens?: number;
  total_tokens: number;
  cost_inr: number;
  latency_ms: number;
  gateway_overhead_ms?: number;
  cache_hit: boolean;
  fallback_occurred: boolean;
  provider_failure?: string | null;
  pii_redacted: boolean;
  redacted_entity_types?: string[];
  blocked_topic?: string | null;
  is_mock?: boolean;
  is_streaming?: boolean;
  status_code: number;
  status: string;
  error_message?: string | null;
  created_at: string;
}
