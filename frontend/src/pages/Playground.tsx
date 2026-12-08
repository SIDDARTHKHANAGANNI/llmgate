import { useState } from "react";
import {
  ApiError,
  getPlaygroundKey,
  sendChat,
  setPlaygroundKey,
} from "../api";

const MODELS = ["mock-small", "mock-large", "gpt-4o-mini", "claude-3-5-haiku-latest"];

export default function Playground() {
  const [apiKey, setApiKey] = useState(getPlaygroundKey());
  const [model, setModel] = useState("mock-small");
  const [system, setSystem] = useState("");
  const [prompt, setPrompt] = useState(
    "Explain why semantic caching matters for an LLM gateway in two sentences.",
  );
  const [temperature, setTemperature] = useState(0.2);
  const [maxTokens, setMaxTokens] = useState(256);
  const [stream, setStream] = useState(true);
  const [output, setOutput] = useState("");
  const [meta, setMeta] = useState<{
    cache: string;
    provider: string;
    latency: number;
    cost?: number;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const run = async () => {
    if (!apiKey.trim()) {
      setError("Paste an API key from the API Keys page first.");
      return;
    }
    setPlaygroundKey(apiKey.trim());
    setLoading(true);
    setError(null);
    setOutput("");
    setMeta(null);
    try {
      const outcome = await sendChat({
        apiKey: apiKey.trim(),
        model,
        system,
        prompt,
        temperature,
        maxTokens,
        stream,
        onDelta: (delta) => setOutput((previous) => previous + delta),
      });
      if (!stream) setOutput(outcome.text);
      setMeta({
        cache: outcome.cache,
        provider: outcome.provider,
        latency: outcome.latencyMs,
        cost: outcome.completion?.llmgate.cost_usd,
      });
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Request failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight text-white">Playground</h1>
        <p className="mt-1 text-sm text-slate-400">
          Call the OpenAI-compatible endpoint with SSE streaming. Try the same prompt twice to
          see the cache engage.
        </p>
      </header>

      {error ? (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
          {error}
        </div>
      ) : null}

      <div className="grid gap-4 xl:grid-cols-2">
        <section className="space-y-3 rounded-xl border border-slate-800 bg-slate-900/50 p-4">
          <label className="block">
            <span className="mb-1 block text-[11px] uppercase tracking-wider text-slate-500">
              API key (gateway key, starts with llmg_)
            </span>
            <input
              value={apiKey}
              onChange={(event) => setApiKey(event.target.value)}
              placeholder="llmg_..."
              className="w-full rounded-lg border border-slate-700 bg-slate-950/70 px-3 py-2 font-mono text-xs text-slate-200 outline-none focus:border-indigo-500"
            />
          </label>

          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-wider text-slate-500">
                Model
              </span>
              <select
                value={model}
                onChange={(event) => setModel(event.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950/70 px-3 py-2 text-sm text-slate-200 outline-none focus:border-indigo-500"
              >
                {MODELS.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-wider text-slate-500">
                Max tokens
              </span>
              <input
                type="number"
                min={1}
                max={4096}
                value={maxTokens}
                onChange={(event) => setMaxTokens(Number(event.target.value))}
                className="w-full rounded-lg border border-slate-700 bg-slate-950/70 px-3 py-2 text-sm text-slate-200 outline-none focus:border-indigo-500"
              />
            </label>
          </div>

          <label className="block">
            <span className="mb-1 block text-[11px] uppercase tracking-wider text-slate-500">
              System prompt (optional)
            </span>
            <textarea
              value={system}
              onChange={(event) => setSystem(event.target.value)}
              rows={2}
              className="w-full resize-y rounded-lg border border-slate-700 bg-slate-950/70 px-3 py-2 text-sm text-slate-200 outline-none focus:border-indigo-500"
              placeholder="You are a concise technical assistant."
            />
          </label>

          <label className="block">
            <span className="mb-1 block text-[11px] uppercase tracking-wider text-slate-500">
              User prompt
            </span>
            <textarea
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              rows={6}
              className="w-full resize-y rounded-lg border border-slate-700 bg-slate-950/70 px-3 py-2 text-sm text-slate-200 outline-none focus:border-indigo-500"
            />
          </label>

          <div className="flex flex-wrap items-center gap-4">
            <label className="flex items-center gap-2 text-sm text-slate-300">
              <input
                type="checkbox"
                checked={stream}
                onChange={(event) => setStream(event.target.checked)}
                className="h-4 w-4 rounded border-slate-600 bg-slate-900 accent-indigo-500"
              />
              Stream (SSE)
            </label>
            <label className="flex items-center gap-2 text-xs text-slate-400">
              temp
              <input
                type="range"
                min={0}
                max={1.5}
                step={0.1}
                value={temperature}
                onChange={(event) => setTemperature(Number(event.target.value))}
                className="accent-indigo-500"
              />
              <span className="w-8 font-mono text-slate-300">{temperature.toFixed(1)}</span>
            </label>
            <button
              type="button"
              onClick={run}
              disabled={loading}
              className="ml-auto rounded-lg bg-indigo-500 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-400 disabled:opacity-60"
            >
              {loading ? "Sending..." : "Send request"}
            </button>
          </div>
        </section>

        <section className="flex min-h-[420px] flex-col rounded-xl border border-slate-800 bg-slate-900/50 p-4">
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <h2 className="mr-auto text-sm font-medium text-slate-200">Response</h2>
            {meta ? (
              <>
                <span
                  className={`rounded-full px-2 py-0.5 text-[11px] ${
                    meta.cache === "HIT"
                      ? "bg-emerald-500/15 text-emerald-300"
                      : "bg-slate-800 text-slate-400"
                  }`}
                >
                  cache {meta.cache}
                </span>
                <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[11px] text-slate-400">
                  {meta.provider}
                </span>
                <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[11px] text-slate-400">
                  {meta.latency.toFixed(0)} ms
                </span>
                {meta.cost !== undefined ? (
                  <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[11px] text-slate-400">
                    ${meta.cost.toFixed(6)}
                  </span>
                ) : null}
              </>
            ) : null}
          </div>
          <pre className="min-h-0 flex-1 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-950/70 p-4 font-mono text-sm leading-relaxed text-slate-200">
            {output || (loading ? "…" : "Response will appear here.")}
          </pre>
        </section>
      </div>
    </div>
  );
}
