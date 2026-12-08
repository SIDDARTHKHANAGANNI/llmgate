"""Offline evaluation: 500 prompts, hit rate, false-hit rate, latency delta.

Usage:
    python -m scripts.eval --base-url http://localhost:8000 --model mock-small

If no --api-key is provided the script creates a throwaway account and key so the
cache namespace is guaranteed to start empty.
"""
from __future__ import annotations

import argparse
import asyncio
import math
import os
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx

TOPICS = [
    "semantic caching",
    "circuit breakers",
    "token bucket rate limiting",
    "observability pipelines",
    "database connection pooling",
    "vector search",
    "prompt injection defenses",
    "idempotency keys",
    "SSE streaming",
    "monthly budget enforcement",
    "retry with exponential backoff",
    "provider failover",
    "API key rotation",
    "structured logging",
    "p95 latency",
    "cost attribution",
    "multi-tenant isolation",
    "load shedding",
    "embedding drift",
    "cache eviction policies",
]

ASPECTS = [
    "in the context of an LLM gateway",
    "for a production system",
    "with a focus on reliability",
    "using a concrete example",
    "in two or three sentences",
    "from an operator's perspective",
]

PARAPHRASES = [
    "Give a concise, practical explanation of {topic} {aspect}.",
    "In simple terms, what does {topic} {aspect} mean?",
    "Can you describe {topic} {aspect} for a junior engineer?",
    "I need a short overview of {topic} {aspect}.",
    "Describe {topic} {aspect} without unnecessary jargon.",
]

PROBE_PROMPTS = [
    "Write a recipe for lemon garlic pasta.",
    "Explain how photosynthesis works in plants.",
    "Draft a birthday message for my grandmother.",
    "What are the rules of cricket?",
    "Suggest three names for a coffee shop.",
    "Translate 'good morning' into Japanese.",
    "How do I change a flat bicycle tire?",
    "Write a haiku about autumn leaves.",
    "What is the capital of Mongolia?",
    "Give me a weekly beginner running plan.",
    "How does a four-stroke engine work?",
    "Recommend a book about ancient Rome.",
    "Write a short poem about the ocean at night.",
    "How do you make sourdough starter?",
    "Explain the offside rule in football.",
    "What are good stretches before swimming?",
    "Plan a three-day trip to Kyoto.",
    "How do noise-cancelling headphones work?",
    "Write a limerick about a sleepy cat.",
    "What is the difference between jazz and blues?",
    "How do I prune a rose bush?",
    "Suggest a vegetarian dinner for four people.",
    "Explain how vaccines train the immune system.",
    "What causes thunder and lightning?",
    "How do you tune a guitar by ear?",
    "Write a thank-you note to a teacher.",
    "What is the history of the printing press?",
    "How do I remove a red wine stain?",
    "Describe the water cycle for a child.",
    "What are the benefits of strength training?",
    "How do solar panels generate electricity?",
    "Suggest a podcast about marine biology.",
    "Write instructions for brewing pour-over coffee.",
    "What is the plot of Romeo and Juliet?",
    "How do you fold a fitted sheet?",
    "Explain the rules of chess castling.",
    "What is a good houseplant for low light?",
    "How do bees communicate with each other?",
    "Write a two-line joke about Mondays.",
    "Plan a picnic menu for a sunny afternoon.",
    "How does a refrigerator keep food cold?",
    "What are the phases of the moon?",
    "Give me a beginner yoga routine.",
    "How do you make a paper airplane?",
    "Explain the basics of photography exposure.",
    "What is the best way to store fresh basil?",
    "Write a short story about a lost dog.",
    "How do mountains form over time?",
    "Recommend a movie for a rainy day.",
    "What is the difference between baking soda and powder?",
]


@dataclass(slots=True)
class Sample:
    text: str
    kind: str
    expect_hit: bool


def build_samples(pairs: int) -> tuple[list[Sample], list[Sample], list[Sample]]:
    firsts: list[Sample] = []
    seconds: list[Sample] = []
    for index in range(pairs):
        topic = TOPICS[index % len(TOPICS)]
        aspect = ASPECTS[(index // len(TOPICS)) % len(ASPECTS)]
        base = f"Explain {topic} {aspect}."
        firsts.append(Sample(base, "warmup", False))
        if index % 3 == 0:
            variant = "  " + base.upper().replace(".", "!") + "  "
            seconds.append(Sample(variant, "exact", True))
        else:
            template = PARAPHRASES[index % len(PARAPHRASES)]
            seconds.append(Sample(template.format(topic=topic, aspect=aspect), "paraphrase", True))

    probes = [Sample(text, "probe", False) for text in PROBE_PROMPTS[:50]]
    return firsts, seconds, probes


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[int(position)]
    return ordered[lower] * (upper - position) + ordered[upper] * (position - lower)


async def ensure_key(client: httpx.AsyncClient, base_url: str, provided: str | None) -> str:
    if provided:
        return provided
    email = f"eval-{uuid.uuid4().hex[:12]}@llmgate.dev"
    password = "eval-password-123"
    response = await client.post(
        f"{base_url}/api/auth/signup", json={"email": email, "password": password}
    )
    response.raise_for_status()
    token = response.json()["access_token"]
    response = await client.post(
        f"{base_url}/api/keys",
        headers={"Authorization": f"Bearer {token}"},
        json={"name": "eval", "monthly_budget_usd": 10000, "cache_enabled": True},
    )
    response.raise_for_status()
    return str(response.json()["key"])


async def send(
    client: httpx.AsyncClient,
    base_url: str,
    api_key: str,
    model: str,
    text: str,
    temperature: float,
) -> tuple[float, str, float, int]:
    started = time.perf_counter()
    response = await client.post(
        f"{base_url}/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": model,
            "messages": [{"role": "user", "content": text}],
            "temperature": temperature,
            "max_tokens": 120,
            "stream": False,
        },
    )
    latency = (time.perf_counter() - started) * 1000
    cache = response.headers.get("x-cache", "UNKNOWN")
    overhead = float(response.headers.get("x-llmgate-overhead-ms", "0") or 0)
    return latency, cache, overhead, response.status_code


async def run(args: argparse.Namespace) -> int:
    firsts, seconds, probes = build_samples(args.pairs)
    miss_latency: list[float] = []
    hit_latency: list[float] = []
    miss_overhead: list[float] = []
    hit_overhead: list[float] = []
    exact_hits = 0
    exact_total = 0
    para_hits = 0
    para_total = 0
    false_hits = 0
    failures = 0

    async with httpx.AsyncClient(timeout=60.0) as client:
        api_key = await ensure_key(client, args.base_url, args.api_key)

        print(f"warming cache with {len(firsts)} prompts ...")
        for sample in firsts:
            latency, cache, overhead, status = await send(
                client, args.base_url, api_key, args.model, sample.text, args.temperature
            )
            if status != 200:
                failures += 1
                continue
            miss_latency.append(latency)
            miss_overhead.append(overhead)

        print(f"measuring {len(seconds)} repeat prompts ...")
        for sample in seconds:
            latency, cache, overhead, status = await send(
                client, args.base_url, api_key, args.model, sample.text, args.temperature
            )
            if status != 200:
                failures += 1
                continue
            hit = cache == "HIT"
            if sample.kind == "exact":
                exact_total += 1
                exact_hits += 1 if hit else 0
            else:
                para_total += 1
                para_hits += 1 if hit else 0
            if hit:
                hit_latency.append(latency)
                hit_overhead.append(overhead)
            else:
                miss_latency.append(latency)
                miss_overhead.append(overhead)

        print(f"sending {len(probes)} unrelated probes ...")
        for sample in probes:
            _, cache, _, status = await send(
                client, args.base_url, api_key, args.model, sample.text, args.temperature
            )
            if status != 200:
                failures += 1
                continue
            false_hits += 1 if cache == "HIT" else 0

    total_seconds = exact_total + para_total
    total_hits = exact_hits + para_hits
    report = render_report(
        args=args,
        firsts=len(firsts),
        total_seconds=total_seconds,
        exact_hits=exact_hits,
        exact_total=exact_total,
        para_hits=para_hits,
        para_total=para_total,
        total_hits=total_hits,
        probes=len(probes),
        false_hits=false_hits,
        miss_latency=miss_latency,
        hit_latency=hit_latency,
        miss_overhead=miss_overhead,
        hit_overhead=hit_overhead,
        failures=failures,
    )
    output = Path(args.output)
    output.write_text(report, encoding="utf-8")
    print(report)
    print(f"report written to {output.resolve()}")
    return 0


def render_report(
    *,
    args: argparse.Namespace,
    firsts: int,
    total_seconds: int,
    exact_hits: int,
    exact_total: int,
    para_hits: int,
    para_total: int,
    total_hits: int,
    probes: int,
    false_hits: int,
    miss_latency: list[float],
    hit_latency: list[float],
    miss_overhead: list[float],
    hit_overhead: list[float],
    failures: int,
) -> str:
    hit_rate = total_hits / total_seconds if total_seconds else 0.0
    exact_rate = exact_hits / exact_total if exact_total else 0.0
    para_rate = para_hits / para_total if para_total else 0.0
    false_rate = false_hits / probes if probes else 0.0
    miss_p50 = percentile(miss_latency, 0.50)
    miss_p95 = percentile(miss_latency, 0.95)
    hit_p50 = percentile(hit_latency, 0.50)
    hit_p95 = percentile(hit_latency, 0.95)
    improvement = (
        ((miss_p50 - hit_p50) / miss_p50 * 100) if miss_p50 and hit_p50 else 0.0
    )
    timestamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")

    def mean(values: list[float]) -> float:
        return sum(values) / len(values) if values else 0.0

    lines = [
        "# LLMGate Semantic Cache Evaluation",
        "",
        f"Generated: {timestamp}",
        "",
        "## Configuration",
        "",
        f"- Gateway: `{args.base_url}`",
        f"- Model: `{args.model}`",
        f"- Temperature: `{args.temperature}`",
        f"- Pairs: `{args.pairs}` (500 total requests in the main corpus)",
        f"- Unrelated probes: `{probes}`",
        f"- Failed requests: `{failures}`",
        "",
        "## Cache correctness",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Exact/near-duplicate hit rate | {exact_rate:.1%} ({exact_hits}/{exact_total}) |",
        f"| Paraphrase hit rate | {para_rate:.1%} ({para_hits}/{para_total}) |",
        f"| Overall hit rate | {hit_rate:.1%} ({total_hits}/{total_seconds}) |",
        f"| **False-hit rate** (unrelated probes) | **{false_rate:.1%}** ({false_hits}/{probes}) |",
        "",
        "## Latency",
        "",
        "| Path | n | mean (ms) | p50 (ms) | p95 (ms) |",
        "| --- | --- | --- | --- | --- |",
        f"| Cache miss | {len(miss_latency)} | {mean(miss_latency):.2f} | {miss_p50:.2f} | {miss_p95:.2f} |",
        f"| Cache hit | {len(hit_latency)} | {mean(hit_latency):.2f} | {hit_p50:.2f} | {hit_p95:.2f} |",
        "",
        f"p50 improvement with cache: **{improvement:.1f}%**",
        "",
        "## Gateway overhead (server-reported, excludes provider)",
        "",
        "| Path | mean (ms) | p50 (ms) | p95 (ms) |",
        "| --- | --- | --- | --- |",
        f"| Cache miss | {mean(miss_overhead):.3f} | {percentile(miss_overhead, 0.50):.3f} | {percentile(miss_overhead, 0.95):.3f} |",
        f"| Cache hit | {mean(hit_overhead):.3f} | {percentile(hit_overhead, 0.50):.3f} | {percentile(hit_overhead, 0.95):.3f} |",
        "",
        "## Notes",
        "",
        "- A false hit is counted when an unrelated probe returns `X-Cache: HIT`.",
        "- The exact/near-duplicate subset exercises normalization plus the exact key lookup.",
        "- The paraphrase subset exercises the MiniLM cosine threshold configured on the server.",
        "- Run with `EMBEDDINGS_BACKEND=sentence-transformers` for meaningful semantic results.",
        "",
    ]
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate LLMGate semantic cache behaviour")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--api-key", default=os.environ.get("LLMGATE_API_KEY"))
    parser.add_argument("--model", default="mock-small")
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--pairs", type=int, default=250)
    parser.add_argument("--output", default="eval_report.md")
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run(parse_args())))
