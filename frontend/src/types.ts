export interface User {
  id: string;
  email: string;
  created_at: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user: User;
}

export interface ApiKey {
  id: string;
  name: string;
  prefix: string;
  cache_enabled: boolean;
  monthly_budget_usd: number;
  revoked: boolean;
  created_at: string;
  last_used_at: string | null;
  key?: string | null;
}

export interface KeyUsage {
  key_id: string;
  spent_usd: number;
  monthly_budget_usd: number;
  remaining_usd: number;
}

export interface SeriesPoint {
  minute: string;
  requests: number;
  errors: number;
  cache_hits: number;
  p50: number;
  p95: number;
  cost: number;
}

export interface CostBucket {
  name: string;
  requests: number;
  cost: number;
  tokens: number;
}

export interface RecentLog {
  id: string;
  request_id: string;
  model: string;
  provider: string;
  status: number;
  cache_hit: boolean;
  stream: boolean;
  latency_ms: number;
  gateway_overhead_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  cost_usd: number;
  error: string | null;
  created_at: string;
}

export interface DashboardSummary {
  window_minutes: number;
  requests: number;
  requests_per_minute: number;
  error_rate: number;
  cache_hit_rate: number;
  p50_latency_ms: number;
  p95_latency_ms: number;
  total_cost_usd: number;
  total_tokens: number;
  series: SeriesPoint[];
  cost_by_key: CostBucket[];
  cost_by_model: CostBucket[];
  recent: RecentLog[];
}

export interface ChatCompletion {
  id: string;
  object: string;
  created: number;
  model: string;
  choices: {
    index: number;
    message: { role: string; content: string };
    finish_reason: string;
  }[];
  usage: { prompt_tokens: number; completion_tokens: number; total_tokens: number };
  llmgate: {
    provider: string;
    cache_hit: boolean;
    cache_score: number | null;
    cost_usd: number;
    latency_ms: number;
    overhead_ms: number;
  };
}
