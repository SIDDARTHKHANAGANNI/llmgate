import type {
  ApiKey,
  AuthResponse,
  ChatCompletion,
  DashboardSummary,
  KeyUsage,
  User,
} from "./types";

const TOKEN_KEY = "llmgate.token";
const API_KEY_STORAGE = "llmgate.apikey";

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

export function getPlaygroundKey(): string {
  return localStorage.getItem(API_KEY_STORAGE) ?? "";
}

export function setPlaygroundKey(value: string): void {
  localStorage.setItem(API_KEY_STORAGE, value);
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const response = await fetch(path, { ...options, headers });
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      message = body.detail ?? body.error?.message ?? JSON.stringify(body);
    } catch {
      /* keep status text */
    }
    throw new ApiError(response.status, message);
  }
  return (await response.json()) as T;
}

export const api = {
  signup: (email: string, password: string) =>
    request<AuthResponse>("/api/auth/signup", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  login: (email: string, password: string) =>
    request<AuthResponse>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  me: () => request<User>("/api/auth/me"),
  keys: () => request<ApiKey[]>("/api/keys"),
  createKey: (name: string, monthlyBudget: number, cacheEnabled: boolean) =>
    request<ApiKey>("/api/keys", {
      method: "POST",
      body: JSON.stringify({
        name,
        monthly_budget_usd: monthlyBudget,
        cache_enabled: cacheEnabled,
      }),
    }),
  updateKey: (
    id: string,
    payload: Partial<{ name: string; monthly_budget_usd: number; cache_enabled: boolean }>,
  ) =>
    request<ApiKey>(`/api/keys/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  revokeKey: (id: string) =>
    request<ApiKey>(`/api/keys/${id}/revoke`, { method: "POST" }),
  keyUsage: (id: string) => request<KeyUsage>(`/api/keys/${id}/usage`),
  dashboard: (windowMinutes = 60) =>
    request<DashboardSummary>(`/api/dashboard/summary?window_minutes=${windowMinutes}`),
};

export interface ChatOptions {
  apiKey: string;
  model: string;
  system: string;
  prompt: string;
  temperature: number;
  maxTokens: number;
  stream: boolean;
  onDelta?: (delta: string) => void;
}

export interface ChatOutcome {
  completion: ChatCompletion | null;
  text: string;
  cache: string;
  provider: string;
  latencyMs: number;
}

export async function sendChat(options: ChatOptions): Promise<ChatOutcome> {
  const messages: { role: string; content: string }[] = [];
  if (options.system.trim()) messages.push({ role: "system", content: options.system });
  messages.push({ role: "user", content: options.prompt });

  const started = performance.now();
  const response = await fetch("/v1/chat/completions", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${options.apiKey}`,
    },
    body: JSON.stringify({
      model: options.model,
      messages,
      temperature: options.temperature,
      max_tokens: options.maxTokens,
      stream: options.stream,
    }),
  });

  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      message = body.error?.message ?? body.detail ?? JSON.stringify(body);
    } catch {
      /* ignore */
    }
    throw new ApiError(response.status, message);
  }

  const cache = response.headers.get("x-cache") ?? "?";
  const provider = response.headers.get("x-provider") ?? "?";

  if (!options.stream) {
    const completion = (await response.json()) as ChatCompletion;
    return {
      completion,
      text: completion.choices[0]?.message.content ?? "",
      cache,
      provider,
      latencyMs: performance.now() - started,
    };
  }

  const reader = response.body?.getReader();
  if (!reader) throw new Error("Streaming is not supported by this browser");
  const decoder = new TextDecoder();
  let buffer = "";
  let text = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const events = buffer.split("\n\n");
    buffer = events.pop() ?? "";
    for (const event of events) {
      for (const line of event.split("\n")) {
        if (!line.startsWith("data:")) continue;
        const data = line.slice(5).trim();
        if (!data || data === "[DONE]") continue;
        const parsed = JSON.parse(data);
        if (parsed.error) throw new ApiError(502, parsed.error.message);
        const delta = parsed.choices?.[0]?.delta?.content;
        if (delta) {
          text += delta;
          options.onDelta?.(delta);
        }
      }
    }
  }

  return {
    completion: null,
    text,
    cache,
    provider,
    latencyMs: performance.now() - started,
  };
}
