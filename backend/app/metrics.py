"""Prometheus metric definitions used by the gateway."""
from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

REQUEST_COUNT = Counter(
    "llmgate_requests_total",
    "Total gateway requests.",
    ["provider", "model", "status", "cache"],
)
REQUEST_LATENCY = Histogram(
    "llmgate_request_latency_seconds",
    "End-to-end gateway latency in seconds.",
    ["provider", "cache"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0),
)
GATEWAY_OVERHEAD = Histogram(
    "llmgate_gateway_overhead_seconds",
    "Gateway overhead excluding provider time, in seconds.",
    ["cache"],
    buckets=(0.001, 0.0025, 0.005, 0.01, 0.02, 0.03, 0.05, 0.1, 0.25, 0.5),
)
TOKENS_TOTAL = Counter(
    "llmgate_tokens_total",
    "Tokens processed by direction.",
    ["direction", "model"],
)
COST_TOTAL = Counter(
    "llmgate_cost_usd_total",
    "Estimated provider cost in USD.",
    ["model"],
)
CACHE_LOOKUPS = Counter(
    "llmgate_cache_lookups_total",
    "Semantic cache lookups by result.",
    ["result"],
)
CACHE_SIMILARITY = Histogram(
    "llmgate_cache_similarity",
    "Best cosine similarity observed on cache misses.",
    buckets=(0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.92, 0.95, 0.98, 0.99, 1.0),
)
RATE_LIMITED = Counter(
    "llmgate_rate_limited_total",
    "Requests rejected by the token bucket.",
)
PROVIDER_FAILURES = Counter(
    "llmgate_provider_failures_total",
    "Provider call failures.",
    ["provider", "kind"],
)
CIRCUIT_OPEN = Gauge(
    "llmgate_circuit_breaker_open",
    "1 when the provider circuit is open, 0 otherwise.",
    ["provider"],
)
INFLIGHT = Gauge(
    "llmgate_inflight_requests",
    "Requests currently being processed.",
)


def set_circuit_metric(provider: str, is_open: bool) -> None:
    CIRCUIT_OPEN.labels(provider=provider).set(1 if is_open else 0)
