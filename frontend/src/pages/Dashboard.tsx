import { useCallback, useEffect, useState } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api, ApiError } from "../api";
import StatCard from "../components/StatCard";
import type { DashboardSummary, RecentLog } from "../types";

const WINDOWS = [15, 60, 360];

function money(value: number): string {
  return `$${value.toFixed(4)}`;
}

function percent(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}

function clock(value: string): string {
  const iso = value.endsWith("Z") ? value : `${value}Z`;
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function StatusBadge({ log }: { log: RecentLog }) {
  const tone =
    log.status >= 500
      ? "bg-rose-500/15 text-rose-300"
      : log.status >= 400
        ? "bg-amber-500/15 text-amber-300"
        : "bg-emerald-500/15 text-emerald-300";
  return (
    <span className={`rounded px-1.5 py-0.5 font-mono text-[11px] ${tone}`}>
      {log.status}
    </span>
  );
}

export default function Dashboard() {
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [windowMinutes, setWindowMinutes] = useState(60);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await api.dashboard(windowMinutes);
      setSummary(data);
      setError(null);
      setUpdatedAt(new Date());
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Failed to load dashboard");
    }
  }, [windowMinutes]);

  useEffect(() => {
    load();
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, [load]);

  const series = (summary?.series ?? []).map((point) => ({
    ...point,
    label: clock(point.minute),
  }));
  const modelCost = (summary?.cost_by_model ?? []).map((bucket) => ({
    ...bucket,
    cost: Number(bucket.cost.toFixed(6)),
  }));

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-white">Gateway overview</h1>
          <p className="mt-1 text-sm text-slate-400">
            Live request telemetry, cache efficiency and spend attribution.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="flex rounded-lg border border-slate-800 bg-slate-900/60 p-1">
            {WINDOWS.map((value) => (
              <button
                key={value}
                type="button"
                onClick={() => setWindowMinutes(value)}
                className={`rounded-md px-2.5 py-1 text-xs transition ${
                  windowMinutes === value
                    ? "bg-indigo-500 text-white"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {value < 60 ? `${value}m` : `${value / 60}h`}
              </button>
            ))}
          </div>
          <span className="text-xs text-slate-500">
            {updatedAt ? `updated ${updatedAt.toLocaleTimeString()}` : "loading"}
          </span>
        </div>
      </header>

      {error ? (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
          {error}
        </div>
      ) : null}

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <StatCard
          label="Requests / min"
          value={(summary?.requests_per_minute ?? 0).toFixed(1)}
          sub={`${summary?.requests ?? 0} in window`}
        />
        <StatCard
          label="p50 latency"
          value={`${(summary?.p50_latency_ms ?? 0).toFixed(0)} ms`}
          sub="end to end"
          tone="slate"
        />
        <StatCard
          label="p95 latency"
          value={`${(summary?.p95_latency_ms ?? 0).toFixed(0)} ms`}
          sub="end to end"
          tone="amber"
        />
        <StatCard
          label="Cache hit rate"
          value={percent(summary?.cache_hit_rate ?? 0)}
          sub="semantic + exact"
          tone="emerald"
        />
        <StatCard
          label="Error rate"
          value={percent(summary?.error_rate ?? 0)}
          sub="status >= 400"
          tone="rose"
        />
        <StatCard
          label="Spend"
          value={money(summary?.total_cost_usd ?? 0)}
          sub={`${(summary?.total_tokens ?? 0).toLocaleString()} tokens`}
          tone="indigo"
        />
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 xl:col-span-2">
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-sm font-medium text-slate-200">Requests per minute</h2>
            <div className="flex gap-3 text-[11px] text-slate-500">
              <span className="text-indigo-300">requests</span>
              <span className="text-rose-300">errors</span>
            </div>
          </div>
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={series} margin={{ top: 10, right: 6, left: -18, bottom: 0 }}>
                <defs>
                  <linearGradient id="requests" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#6366f1" stopOpacity={0.5} />
                    <stop offset="100%" stopColor="#6366f1" stopOpacity={0.02} />
                  </linearGradient>
                  <linearGradient id="errors" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#f43f5e" stopOpacity={0.4} />
                    <stop offset="100%" stopColor="#f43f5e" stopOpacity={0.02} />
                  </linearGradient>
                </defs>
                <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="label" tick={{ fill: "#64748b", fontSize: 10 }} tickLine={false} axisLine={false} minTickGap={40} />
                <YAxis tick={{ fill: "#64748b", fontSize: 10 }} tickLine={false} axisLine={false} allowDecimals={false} />
                <Tooltip
                  contentStyle={{
                    background: "#0f172a",
                    border: "1px solid #1e293b",
                    borderRadius: 8,
                    fontSize: 12,
                  }}
                />
                <Area type="monotone" dataKey="requests" stroke="#818cf8" strokeWidth={2} fill="url(#requests)" />
                <Area type="monotone" dataKey="errors" stroke="#fb7185" strokeWidth={1.5} fill="url(#errors)" />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </section>

        <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
          <h2 className="mb-2 text-sm font-medium text-slate-200">Cost by model</h2>
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={modelCost} margin={{ top: 10, right: 6, left: -18, bottom: 0 }}>
                <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="name" tick={{ fill: "#64748b", fontSize: 10 }} tickLine={false} axisLine={false} interval={0} />
                <YAxis tick={{ fill: "#64748b", fontSize: 10 }} tickLine={false} axisLine={false} />
                <Tooltip
                  contentStyle={{
                    background: "#0f172a",
                    border: "1px solid #1e293b",
                    borderRadius: 8,
                    fontSize: 12,
                  }}
                />
                <Bar dataKey="cost" fill="#818cf8" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </section>
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
          <h2 className="mb-3 text-sm font-medium text-slate-200">Cost by key</h2>
          <table className="w-full text-left text-xs">
            <thead className="text-[11px] uppercase tracking-wider text-slate-500">
              <tr>
                <th className="pb-2">Key</th>
                <th className="pb-2 text-right">Req</th>
                <th className="pb-2 text-right">Cost</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {(summary?.cost_by_key ?? []).map((bucket) => (
                <tr key={bucket.name}>
                  <td className="py-2 text-slate-300">{bucket.name}</td>
                  <td className="py-2 text-right font-mono text-slate-400">{bucket.requests}</td>
                  <td className="py-2 text-right font-mono text-slate-200">
                    {money(bucket.cost)}
                  </td>
                </tr>
              ))}
              {!summary?.cost_by_key.length ? (
                <tr>
                  <td className="py-4 text-slate-500" colSpan={3}>
                    No traffic yet.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </section>

        <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 xl:col-span-2">
          <h2 className="mb-3 text-sm font-medium text-slate-200">Live request log</h2>
          <div className="max-h-64 overflow-auto">
            <table className="w-full text-left text-xs">
              <thead className="sticky top-0 bg-slate-900 text-[11px] uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="pb-2">Time</th>
                  <th className="pb-2">Model</th>
                  <th className="pb-2">Provider</th>
                  <th className="pb-2">Status</th>
                  <th className="pb-2 text-right">Latency</th>
                  <th className="pb-2 text-right">Overhead</th>
                  <th className="pb-2 text-right">Cost</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {(summary?.recent ?? []).map((log) => (
                  <tr key={log.id}>
                    <td className="py-2 font-mono text-slate-500">{clock(log.created_at)}</td>
                    <td className="py-2 text-slate-300">{log.model}</td>
                    <td className="py-2">
                      <span
                        className={`rounded px-1.5 py-0.5 text-[11px] ${
                          log.cache_hit
                            ? "bg-emerald-500/15 text-emerald-300"
                            : "bg-slate-800 text-slate-400"
                        }`}
                      >
                        {log.cache_hit ? "cache" : log.provider}
                      </span>
                    </td>
                    <td className="py-2">
                      <StatusBadge log={log} />
                    </td>
                    <td className="py-2 text-right font-mono text-slate-300">
                      {log.latency_ms.toFixed(0)}ms
                    </td>
                    <td className="py-2 text-right font-mono text-slate-500">
                      {log.gateway_overhead_ms.toFixed(1)}ms
                    </td>
                    <td className="py-2 text-right font-mono text-slate-400">
                      {money(log.cost_usd)}
                    </td>
                  </tr>
                ))}
                {!summary?.recent.length ? (
                  <tr>
                    <td className="py-4 text-slate-500" colSpan={7}>
                      Send a request from the Playground to populate this table.
                    </td>
                  </tr>
                ) : null}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </div>
  );
}
