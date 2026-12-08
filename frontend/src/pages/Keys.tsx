import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api";
import type { ApiKey, KeyUsage } from "../types";

export default function Keys() {
  const [keys, setKeys] = useState<ApiKey[]>([]);
  const [usage, setUsage] = useState<Record<string, KeyUsage>>({});
  const [name, setName] = useState("My application");
  const [budget, setBudget] = useState("50");
  const [cacheEnabled, setCacheEnabled] = useState(true);
  const [budgets, setBudgets] = useState<Record<string, string>>({});
  const [newKey, setNewKey] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const list = await api.keys();
      setKeys(list);
      const entries = await Promise.all(
        list.map(async (key) => [key.id, await api.keyUsage(key.id)] as const),
      );
      setUsage(Object.fromEntries(entries));
      setBudgets(
        Object.fromEntries(list.map((key) => [key.id, String(key.monthly_budget_usd)])),
      );
      setError(null);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Failed to load keys");
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      const key = await api.createKey(name, Number(budget), cacheEnabled);
      setNewKey(key.key ?? null);
      setCopied(false);
      await load();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not create key");
    } finally {
      setBusy(false);
    }
  };

  const copy = async () => {
    if (!newKey) return;
    await navigator.clipboard.writeText(newKey);
    setCopied(true);
  };

  const toggleCache = async (key: ApiKey) => {
    await api.updateKey(key.id, { cache_enabled: !key.cache_enabled });
    await load();
  };

  const saveBudget = async (key: ApiKey) => {
    const value = Number(budgets[key.id]);
    if (Number.isNaN(value) || value < 0) {
      setError("Budget must be a non-negative number");
      return;
    }
    await api.updateKey(key.id, { monthly_budget_usd: value });
    await load();
  };

  const revoke = async (key: ApiKey) => {
    if (!window.confirm(`Revoke "${key.name}"? Existing clients will receive 401.`)) return;
    await api.revokeKey(key.id);
    await load();
  };

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight text-white">API keys</h1>
        <p className="mt-1 text-sm text-slate-400">
          Keys are stored as SHA-256 hashes. The raw value is shown exactly once.
        </p>
      </header>

      {error ? (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
          {error}
        </div>
      ) : null}

      {newKey ? (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4">
          <div className="text-sm font-medium text-emerald-200">
            Copy this key now — it will not be shown again.
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <code className="min-w-0 flex-1 overflow-x-auto rounded-lg bg-slate-950/80 px-3 py-2 font-mono text-xs text-emerald-200">
              {newKey}
            </code>
            <button
              type="button"
              onClick={copy}
              className="rounded-lg bg-emerald-500 px-3 py-2 text-xs font-semibold text-emerald-950 hover:bg-emerald-400"
            >
              {copied ? "Copied" : "Copy"}
            </button>
            <button
              type="button"
              onClick={() => setNewKey(null)}
              className="rounded-lg border border-emerald-500/30 px-3 py-2 text-xs text-emerald-200"
            >
              Dismiss
            </button>
          </div>
        </div>
      ) : null}

      <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
        <h2 className="text-sm font-medium text-slate-200">Create a key</h2>
        <div className="mt-3 grid gap-3 md:grid-cols-[1fr_160px_auto_auto] md:items-end">
          <label className="block">
            <span className="mb-1 block text-[11px] uppercase tracking-wider text-slate-500">
              Name
            </span>
            <input
              value={name}
              onChange={(event) => setName(event.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950/70 px-3 py-2 text-sm text-slate-100 outline-none focus:border-indigo-500"
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[11px] uppercase tracking-wider text-slate-500">
              Monthly budget (USD)
            </span>
            <input
              type="number"
              min="0"
              step="1"
              value={budget}
              onChange={(event) => setBudget(event.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950/70 px-3 py-2 text-sm text-slate-100 outline-none focus:border-indigo-500"
            />
          </label>
          <label className="flex items-center gap-2 py-2 text-sm text-slate-300">
            <input
              type="checkbox"
              checked={cacheEnabled}
              onChange={(event) => setCacheEnabled(event.target.checked)}
              className="h-4 w-4 rounded border-slate-600 bg-slate-900 accent-indigo-500"
            />
            Semantic cache
          </label>
          <button
            type="button"
            onClick={create}
            disabled={busy}
            className="rounded-lg bg-indigo-500 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-400 disabled:opacity-60"
          >
            {busy ? "Creating..." : "Create key"}
          </button>
        </div>
      </section>

      <section className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900/50">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[980px] text-left text-sm">
            <thead className="border-b border-slate-800 text-[11px] uppercase tracking-wider text-slate-500">
              <tr>
                <th className="px-4 py-3">Name</th>
                <th className="px-4 py-3">Prefix</th>
                <th className="px-4 py-3">Cache</th>
                <th className="px-4 py-3">Spend / budget</th>
                <th className="px-4 py-3">Monthly budget</th>
                <th className="px-4 py-3">Last used</th>
                <th className="px-4 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {keys.map((key) => {
                const keyUsage = usage[key.id];
                const ratio = keyUsage
                  ? Math.min(1, keyUsage.spent_usd / Math.max(0.0001, keyUsage.monthly_budget_usd))
                  : 0;
                return (
                  <tr key={key.id} className={key.revoked ? "opacity-50" : ""}>
                    <td className="px-4 py-3">
                      <div className="font-medium text-slate-200">{key.name}</div>
                      <div className="text-[11px] text-slate-500">
                        {key.revoked ? "revoked" : "active"} · {key.id.slice(0, 8)}
                      </div>
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-400">{key.prefix}…</td>
                    <td className="px-4 py-3">
                      <button
                        type="button"
                        onClick={() => toggleCache(key)}
                        disabled={key.revoked}
                        className={`rounded-full px-2.5 py-1 text-[11px] ${
                          key.cache_enabled
                            ? "bg-emerald-500/15 text-emerald-300"
                            : "bg-slate-800 text-slate-400"
                        }`}
                      >
                        {key.cache_enabled ? "enabled" : "off"}
                      </button>
                    </td>
                    <td className="px-4 py-3">
                      <div className="text-xs text-slate-300">
                        ${(keyUsage?.spent_usd ?? 0).toFixed(4)} / $
                        {key.monthly_budget_usd.toFixed(2)}
                      </div>
                      <div className="mt-1 h-1.5 w-32 overflow-hidden rounded-full bg-slate-800">
                        <div
                          className={`h-full rounded-full ${
                            ratio > 0.9 ? "bg-rose-500" : "bg-indigo-500"
                          }`}
                          style={{ width: `${ratio * 100}%` }}
                        />
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-2">
                        <input
                          type="number"
                          min="0"
                          value={budgets[key.id] ?? ""}
                          onChange={(event) =>
                            setBudgets({ ...budgets, [key.id]: event.target.value })
                          }
                          className="w-24 rounded border border-slate-700 bg-slate-950/70 px-2 py-1 font-mono text-xs text-slate-200"
                        />
                        <button
                          type="button"
                          onClick={() => saveBudget(key)}
                          className="text-xs text-indigo-300 hover:text-indigo-200"
                        >
                          save
                        </button>
                      </div>
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-500">
                      {key.last_used_at
                        ? new Date(
                            key.last_used_at.endsWith("Z")
                              ? key.last_used_at
                              : `${key.last_used_at}Z`,
                          ).toLocaleString()
                        : "never"}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <button
                        type="button"
                        onClick={() => revoke(key)}
                        disabled={key.revoked}
                        className="rounded border border-slate-700 px-2 py-1 text-xs text-slate-400 hover:border-rose-500/40 hover:text-rose-300 disabled:opacity-40"
                      >
                        Revoke
                      </button>
                    </td>
                  </tr>
                );
              })}
              {keys.length === 0 ? (
                <tr>
                  <td className="px-4 py-6 text-sm text-slate-500" colSpan={7}>
                    No keys yet. Create one above to call the gateway.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
