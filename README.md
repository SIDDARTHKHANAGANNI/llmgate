# LLMGate

A self-hosted, OpenAI-compatible LLM gateway: one endpoint in front of OpenAI, Anthropic and a deterministic mock provider, with per-key rate limiting, semantic caching, hard budget stops, automatic failover, async request logging, Prometheus metrics and a React operations dashboard.

![LLMGate operations dashboard showing requests per minute, p50/p95 latency, cache hit rate, error rate, cost by model and a live request log](docs/dashboard.jpeg)

```
                 ┌──────────────────────────────────────────────────────────┐
  Browser / SDK  │                        LLMGate                           │
  ─────────────► │  FastAPI  ──►  token bucket  ──►  semantic cache        │
   POST /v1/...  │     │              (Redis Lua)        (MiniLM + Redis)  │
                 │     │                    │                  │             │
                 │     │                    ▼                  ▼             │
                 │     │             budget reservation   provider router   │
                 │     │              (Redis Lua)         + fallback chain  │
                 │     │                                       │             │
                 │     ▼                                       ▼             │
                 │  Redis Stream ──► worker ──► Postgres   OpenAI / Anthropic / Mock
                 │                                              │             │
                 │  /metrics ──► Prometheus ──► Grafana         │             │
                 └──────────────────────────────────────────────┴─────────────┘
```

## Table of contents

- [What it does](#what-it-does)
- [Quick start](#quick-start)
- [Architecture](#architecture)
- [API](#api)
- [curl examples](#curl-examples)
- [Configuration](#configuration)
- [Semantic cache](#semantic-cache)
- [Reliability](#reliability)
- [Observability](#observability)
- [Evaluation](#evaluation)
- [Load testing](#load-testing)
- [Tests and linting](#tests-and-linting)
- [Benchmarks](#benchmarks)
- [Design decisions and trade-offs](#design-decisions-and-trade-offs)
- [Repository layout](#repository-layout)

## What it does

| Capability | Implementation |
| --- | --- |
| OpenAI-compatible API | `POST /v1/chat/completions` (JSON and SSE), `GET /v1/models` |
| Authentication | Email/password -> JWT for the dashboard; `llmg_...` API keys for inference. Keys are stored as SHA-256 hashes and shown exactly once. |
| Rate limiting | Atomic Redis token bucket implemented in Lua, per API key, with `429` + `Retry-After` and `X-RateLimit-*` headers |
| Semantic cache | `all-MiniLM-L6-v2` embeddings, cosine similarity in Redis, configurable threshold, TTL, per-key opt-in, exact-match shortcut |
| Cache isolation | Namespace includes API key, model, temperature, system prompt and embedder version. A cache hit can never cross those boundaries. |
| Cost control | Per-model token pricing, atomic budget reservation before the call, reconciliation to actual cost after, hard `402` stop |
| Reliability | Retries with exponential backoff + jitter, automatic fallback to a second provider, per-provider circuit breaker |
| Logging | Fire-and-forget Redis Stream; a separate worker batches into Postgres so the hot path never waits on the database |
| Dashboard | RPM, p50/p95, cache hit rate, cost by key/model, error rate, live request log, key and budget management |
| Observability | Prometheus `/metrics` + provisioned Grafana datasource and dashboard |
| Quality gates | 60 pytest tests, Ruff, GitHub Actions (lint, test, frontend build, Docker builds) |

## Quick start

Requirements: Docker Desktop / Docker Engine with Compose v2, and ~4 GB RAM free for the embedding model.

```bash
git clone <your-fork> llmgate
cd llmgate
cp .env.example .env
# edit .env: at minimum change JWT_SECRET and the demo password
docker compose up --build
```

The first build installs CPU-only PyTorch and bakes `all-MiniLM-L6-v2` into the backend image, so it takes a few minutes. Subsequent starts are fast.

| Service | URL | Notes |
| --- | --- | --- |
| Dashboard | http://localhost:3000 | `demo@llmgate.dev` / `demo12345` |
| API + OpenAPI | http://localhost:8000/docs | |
| Health | http://localhost:8000/healthz | Redis + Postgres readiness |
| Prometheus | http://localhost:9090 | |
| Grafana | http://localhost:3001 | `admin` / `admin`, dashboard "LLMGate — Gateway Operations" |
| Demo API key | `llmg_demo_0123456789abcdef0123456789abcdef` | Seeded for local use only |

The seed container creates the demo user, key and 240 request logs spread over the last hour, so the dashboard is populated immediately. It is idempotent and safe to run on every `up`.

Without provider keys everything is served by the mock provider, so the full demo works offline. Add `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` to `.env` to route to real providers.

### Local development (without Docker for the app)

```bash
# datastores
docker compose up -d postgres redis

cd backend
python3.11 -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
export DATABASE_URL=postgresql+asyncpg://llmgate:llmgate@localhost:5432/llmgate
export REDIS_URL=redis://localhost:6379/0
alembic upgrade head
python -m scripts.seed
uvicorn app.main:app --reload
```

```bash
cd frontend
npm install
npm run dev        # http://localhost:5173, proxies /api and /v1 to :8000
```

## Architecture

```mermaid
flowchart LR
    subgraph Clients
        SDK[OpenAI SDK / curl]
        UI[React dashboard]
    end

    subgraph Edge
        NGINX[nginx<br/>static + reverse proxy]
    end

    subgraph API[FastAPI backend]
        AUTH[Auth<br/>JWT + hashed API keys]
        RL[Token bucket<br/>Redis Lua]
        CACHE[Semantic cache<br/>MiniLM + cosine]
        BUDGET[Budget reservation<br/>Redis Lua]
        ROUTER[Provider router<br/>retry + fallback]
        CB[Circuit breaker<br/>per provider]
        METRICS[Prometheus metrics]
    end

    subgraph Providers
        OAI[OpenAI]
        ANT[Anthropic]
        MOCK[Mock provider]
    end

    subgraph Data
        PG[(Postgres)]
        RD[(Redis)]
        STREAM[[Redis Stream]]
    end

    subgraph Observability
        PROM[Prometheus]
        GRAF[Grafana]
    end

    SDK -->|/v1/chat/completions| NGINX
    UI -->|/api/*| NGINX
    NGINX --> AUTH
    AUTH --> RL --> CACHE --> BUDGET --> ROUTER
    ROUTER -.-> CB
    CB -.-> RD
    ROUTER --> OAI & ANT & MOCK
    CACHE --> RD
    RL --> RD
    BUDGET --> RD
    ROUTER --> STREAM --> WORKER[Log worker] --> PG
    API --> METRICS --> PROM --> GRAF
    UI -->|dashboard queries| PG
```

Request lifecycle (non-streaming):

1. Resolve and hash the bearer API key; load the key and owning user.
2. Apply the token bucket. Denied requests get `429` with `Retry-After`.
3. If the key opted in, look up an exact normalized match, then the top-N recent embeddings in the key/model/temperature/system-prompt namespace.
4. On a cache miss, atomically reserve the maximum estimated cost against the monthly budget. Over-budget requests get `402` before any provider call.
5. Walk the provider chain. Each provider has a circuit breaker; retryable errors are retried with exponential backoff and jitter. Missing credentials and config errors skip straight to the next provider.
6. Reconcile the reservation to the actual cost, store the completion in the cache, and enqueue a log record on a Redis Stream.
7. A separate worker consumes the stream in consumer-group batches and inserts rows into Postgres. Dashboard reads come from Postgres.

Streaming resolves cache, budget and the first provider chunk before headers are sent. Retry and fallback therefore never duplicate a partially streamed answer. A failure after the first chunk emits a terminal SSE error event and is logged with status 502.

## API

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/auth/signup` | - | Create account, returns JWT |
| `POST` | `/api/auth/login` | - | Login, returns JWT |
| `GET` | `/api/auth/me` | JWT | Current user |
| `POST` | `/api/keys` | JWT | Create key, returns raw key once |
| `GET` | `/api/keys` | JWT | List keys (hash never returned) |
| `PATCH` | `/api/keys/{id}` | JWT | Rename, change budget, toggle cache |
| `POST` | `/api/keys/{id}/revoke` | JWT | Revoke key |
| `GET` | `/api/keys/{id}/usage` | JWT | Month-to-date spend and remaining budget |
| `GET` | `/api/dashboard/summary?window_minutes=60` | JWT | RPM, p50/p95, cache hit rate, error rate, spend, series, recent logs |
| `POST` | `/v1/chat/completions` | API key | OpenAI-compatible completion, `stream: true` for SSE |
| `GET` | `/v1/models` | - | Models known to the pricing table |
| `GET` | `/metrics` | - | Prometheus exposition |
| `GET` | `/healthz` | - | Dependency health |

Response headers on inference calls: `X-Request-ID`, `X-Cache` (`HIT`/`MISS`), `X-Provider`, `X-Response-Time-Ms`, `X-LLMGate-Cost-USD`, `X-LLMGate-Overhead-Ms`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`.

Non-streaming responses include an extra `llmgate` object with `provider`, `cache_hit`, `cache_score`, `cost_usd`, `latency_ms` and `overhead_ms`. The OpenAI fields are untouched, so official SDKs keep working.

## curl examples

```bash
# 1) Sign up
curl -s http://localhost:8000/api/auth/signup \
  -H 'content-type: application/json' \
  -d '{"email":"me@example.com","password":"password123"}'
# => {"access_token":"eyJ...","token_type":"bearer","user":{...}}

TOKEN=eyJ...   # paste access_token

# 2) Create an API key (raw value is returned only here)
curl -s http://localhost:8000/api/keys \
  -H "authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' \
  -d '{"name":"local","monthly_budget_usd":25,"cache_enabled":true}'

KEY=llmg_...   # paste the returned key

# 3) Non-streaming completion
curl -s http://localhost:8000/v1/chat/completions \
  -H "authorization: Bearer $KEY" \
  -H 'content-type: application/json' \
  -d '{
    "model": "mock-small",
    "messages": [{"role":"user","content":"Explain semantic caching briefly."}],
    "temperature": 0.2,
    "max_tokens": 128
  }'

# 4) Same prompt again -> X-Cache: HIT, cost 0
curl -si http://localhost:8000/v1/chat/completions \
  -H "authorization: Bearer $KEY" \
  -H 'content-type: application/json' \
  -d '{"model":"mock-small","messages":[{"role":"user","content":"Explain semantic caching briefly."}]}' \
  | grep -iE 'x-cache|x-provider|x-llmgate-cost'

# 5) SSE streaming
curl -N http://localhost:8000/v1/chat/completions \
  -H "authorization: Bearer $KEY" \
  -H 'content-type: application/json' \
  -d '{"model":"mock-small","stream":true,"messages":[{"role":"user","content":"Stream a haiku."}]}'

# 6) Dashboard summary
curl -s 'http://localhost:8000/api/dashboard/summary?window_minutes=60' \
  -H "authorization: Bearer $TOKEN"

# 7) Use an OpenAI SDK against the gateway
python - <<'PY'
from openai import OpenAI
client = OpenAI(base_url="http://localhost:8000/v1", api_key="llmg_...")
print(client.chat.completions.create(
    model="mock-small",
    messages=[{"role": "user", "content": "Hello from the SDK"}],
).choices[0].message.content)
PY
```

Expected failure modes:

- `429` when the token bucket is empty; retry after the `Retry-After` seconds.
- `402` with `error.type = budget_exceeded` when month-to-date spend plus the maximum estimated cost of the request would exceed the key's cap.
- `502` with `error.type = provider_unavailable` when every provider in the chain is down or its circuit is open.
- `401` for a missing, invalid or revoked key.

## Configuration

All settings are environment variables parsed by `pydantic-settings` (see `backend/app/config.py` and `.env.example`). Nothing is hardcoded; secrets only ever come from the environment.

| Variable | Default | Meaning |
| --- | --- | --- |
| `ENVIRONMENT` | `dev` | `dev`, `test`, `prod` |
| `DATABASE_URL` | `postgresql+asyncpg://llmgate:llmgate@localhost:5432/llmgate` | Async SQLAlchemy URL |
| `REDIS_URL` | `redis://localhost:6379/0` | Cache, limits, budgets, streams |
| `JWT_SECRET` | dev placeholder | Change in production; >= 32 bytes |
| `RATE_LIMIT_CAPACITY` | `60` | Bucket size per key |
| `RATE_LIMIT_REFILL_PER_SECOND` | `1` | Sustained requests/sec per key |
| `CACHE_ENABLED` | `true` | Global cache switch |
| `CACHE_THRESHOLD` | `0.92` | Minimum cosine similarity |
| `CACHE_TTL_SECONDS` | `3600` | Entry lifetime |
| `CACHE_MAX_ENTRIES` | `200` | Recent vectors compared per lookup |
| `EMBEDDINGS_BACKEND` | `hash` (compose: `sentence-transformers`) | `hash` for offline tests, MiniLM for real semantics |
| `PROVIDER_MAX_RETRIES` | `2` | Retries per provider |
| `PROVIDER_BACKOFF_BASE_SECONDS` | `0.2` | Exponential backoff base + jitter |
| `FALLBACK_PROVIDER` | `mock` | Secondary provider when routing fails |
| `CIRCUIT_FAILURE_THRESHOLD` | `5` | Consecutive failures to open |
| `CIRCUIT_RESET_SECONDS` | `30` | Open interval before a half-open probe |
| `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` | empty | Empty => provider treated as unavailable, mock fallback serves |
| `DEFAULT_MONTHLY_BUDGET_USD` | `50` | Budget for newly created keys |
| `LOG_STREAM` / `LOG_GROUP` | `llmgate:logs` / `llmgate-workers` | Redis Stream + consumer group |

## Semantic cache

- Embeddings come from `sentence-transformers/all-MiniLM-L6-v2` (384 dimensions), loaded lazily. `HashEmbedder` is a deterministic n-gram fallback used by tests and offline environments.
- The cache key is a SHA-256 of the normalized conversation and is scoped by a namespace: API key, model, temperature, system prompt, embedder name. This is what prevents a hit from leaking across tenants or generation settings.
- Lookup first tries the exact hash (O(1)), then compares the query vector against the most recent `CACHE_MAX_ENTRIES` vectors for that namespace and takes the best cosine score at or above the threshold.
- The Redis index is a sorted set scored by insertion time; old vectors are trimmed to bound the comparison cost, and every entry carries a TTL.
- Cache hits are free, logged with provider `cache`, and replay through SSE for streaming clients.
- Per-key opt-out is a column on `api_keys`, editable from the dashboard or `PATCH /api/keys/{id}`.

Tuning: `0.92` is conservative. Lower it for more hits and more false hits; raise it for safety. Use `scripts/eval.py` to measure that trade-off on your own traffic rather than guessing.

## Reliability

- **Retries**: only retryable provider errors retry (`PROVIDER_MAX_RETRIES`), with exponential backoff plus jitter to avoid synchronized retries.
- **Fallback**: after a provider is exhausted, the next provider in the chain is tried. Non-retryable client errors are returned immediately; auth/config errors skip to the fallback.
- **Circuit breaker**: per provider, stored in Redis so all backend replicas share state. Closed -> open after N consecutive failures; open rejects traffic until the reset timeout, then allows one half-open probe. Success closes it, failure re-opens it.
- **Budget**: reservation is atomic Lua, so concurrent requests cannot both spend the last of a budget. The reservation uses the worst-case cost (`max_tokens`); reconciliation refunds the difference or the full reservation on failure.
- **Streaming**: provider selection and the first chunk happen before the response starts. Mid-stream failures end with an SSE error event and a 502 log row instead of a truncated 200.
- **Logging**: the request path only writes to a Redis Stream. The worker batches inserts and acknowledges entries; malformed entries are dropped so they cannot poison the group.

## Observability

`GET /metrics` exposes:

| Metric | Type | Labels |
| --- | --- | --- |
| `llmgate_requests_total` | counter | provider, model, status, cache |
| `llmgate_request_latency_seconds` | histogram | provider, cache |
| `llmgate_gateway_overhead_seconds` | histogram | cache |
| `llmgate_tokens_total` | counter | direction, model |
| `llmgate_cost_usd_total` | counter | model |
| `llmgate_cache_lookups_total` | counter | result (`hit`/`miss`/`disabled`) |
| `llmgate_cache_similarity` | histogram | - |
| `llmgate_rate_limited_total` | counter | - |
| `llmgate_provider_failures_total` | counter | provider, kind |
| `llmgate_circuit_breaker_open` | gauge | provider |
| `llmgate_inflight_requests` | gauge | - |

Grafana is provisioned with a Prometheus datasource and a dashboard covering traffic and status mix, p50/p95/p99 latency, provider mix, token throughput, spend by model, cache hit rate and similarity, rate limiting, provider failures and circuit state. Provisioning lives in `deploy/grafana/`.

The dashboard UI polls `/api/dashboard/summary` every 5 seconds. Aggregations are computed in Postgres from `request_logs`, which is why logs are written asynchronously: dashboard freshness is seconds, and the inference path stays fast.

## Evaluation

`backend/scripts/eval.py` drives a 500-request corpus (250 warm-up prompts + 250 repeats, split into near-duplicates and paraphrases) plus 50 unrelated probes, then writes a markdown report.

```bash
cd backend
python -m scripts.eval \
  --base-url http://localhost:8000 \
  --model mock-small \
  --pairs 250 \
  --output eval_report.md
```

The report includes exact and paraphrase hit rates, the **false-hit rate** on unrelated probes, p50/p95 cache-miss vs cache-hit latency, p50 improvement, and server-reported gateway overhead. Run it with `EMBEDDINGS_BACKEND=sentence-transformers` for meaningful semantic numbers.

Methodology notes:

- A false hit is any unrelated probe that returns `X-Cache: HIT` — the metric that matters for correctness.
- Near-duplicates exercise normalization and the exact-hash shortcut.
- Paraphrases exercise MiniLM cosine similarity.
- A throwaway account/key is created by default so the namespace starts empty; pass `--api-key` to reuse one.

## Load testing

```bash
export LLMGATE_API_KEY=llmg_demo_0123456789abcdef0123456789abcdef
locust -f loadtest/locustfile.py --host http://localhost:8000
# http://localhost:8089

# headless
locust -f loadtest/locustfile.py --host http://localhost:8000 \
  --headless -u 100 -r 10 -t 2m --csv loadtest/results --only-summary
```

The workload is 60% non-streaming completions (55% cacheable repeats), 20% streaming, 10% `/v1/models`, 10% dashboard. `429` responses are counted as expected backpressure, not failures. Locust is in the backend `dev` extras.

## Tests and linting

```bash
cd backend
python -m pytest -q          # 59 tests
python -m ruff check app tests scripts
```

The suite uses SQLite (async) and `fakeredis[lua]`, so it needs no external services. Coverage:

| Area | What is asserted |
| --- | --- |
| Auth | signup/login, duplicate email, short password, expired JWT, revoked/invalid API key, hashed storage, raw key shown once |
| Rate limit | burst then deny, refill, `Retry-After`, 50 concurrent calls are atomic, HTTP 429 headers |
| Cache | exact round-trip, unrelated prompt rejected, isolation by key/model/temperature/system prompt, threshold, TTL, per-key opt-out |
| Fallback | retry then succeed, fallback when exhausted, config error skips, non-retryable stops, all down, circuit open/recovery, open circuit skips provider |
| Budget | reserve/deny/accumulate, reconcile refund, never negative, HTTP 402, usage endpoint |
| Chat API | response shape, SSE chunks + `[DONE]`, cache hit, SSE cache replay, log enqueue, mock fallback, models, metrics, health |
| Dashboard | p50/p95, hit rate, error rate, cost buckets, empty state, auth required |
| Logging | batch insert + ack, malformed entry dropped, multi-entry batches, `last_used_at` update |
| Pricing | known/unknown models, dated-model prefix matching, token estimation |

CI (`.github/workflows/ci.yml`) runs backend Ruff + pytest, frontend typecheck + build, and Docker builds for both images on every push and pull request.

## Benchmarks

> Fill in after running the eval and Locust suites on your machine. Numbers below are placeholders, not claims.

Environment: `<CPU / RAM / Docker Desktop version / provider>`

| Metric | Value |
| --- | --- |
| Cache hit rate (500-prompt corpus) | `<XX.X%>` |
| False-hit rate (50 unrelated probes) | `<X.X%>` |
| p50 latency, cache miss | `<XXX ms>` |
| p50 latency, cache hit | `<XX ms>` |
| p50 improvement | `<XX%>` |
| p95 latency, cache miss | `<XXX ms>` |
| Gateway overhead p50 (miss) | `<X.X ms>` |
| Sustained throughput at p95 < 1 s | `<XXX req/s>` |
| Error rate under load (excluding 429) | `<X.X%>` |
| Monthly spend avoided by cache | `<USD>` |

Run `python -m scripts.eval` and Locust, then replace the placeholders. Keep the methodology notes honest: mock-provider numbers measure gateway overhead, not real model latency.

## Design decisions and trade-offs

| Decision | Why | Trade-off |
| --- | --- | --- |
| Redis for rate limit, budget, cache and circuit state | Single-digit-ms hot path, Lua gives atomicity without DB round-trips, shared across replicas | Redis is now a critical dependency; persistence/latency must be managed. Budget counters are reconciled from Redis, not recomputed from Postgres. |
| Semantic cache in Redis with bounded linear scan | No extra vector service to run; `CACHE_MAX_ENTRIES` bounds cost; exact-hash shortcut handles the common repeat case | Not an ANN index. At high per-namespace cardinality, compare cost grows; swap in pgvector/Redis Search when needed. |
| Namespace includes key, model, temperature, system prompt | Prevents cross-tenant and cross-setting leakage, the most damaging cache failure | Lower hit rate than a global cache. This is deliberate. |
| Reserve worst-case cost, then reconcile | Guarantees the hard stop even with concurrency, without holding a DB transaction across a provider call | Brief over-reservation can reject a request that would have fit. Refunds on failure keep accounting correct. |
| Async logging via Redis Streams | Inference latency is independent of Postgres write latency; bursts are buffered | Dashboard data is eventually consistent (sub-second to seconds), and the worker is another moving part. |
| Logs contain metadata, not prompts | Privacy and storage cost; keys are hashed | No prompt replay from the DB. Add opt-in redacted prompt storage if needed. |
| Retry/fallback before first streamed chunk | Avoids duplicating partial output to clients | Mid-stream provider failures cannot fall back; they surface as an SSE error. |
| Circuit breaker in Redis | Shared across replicas and restart-safe | Slightly more Redis traffic per call; half-open is approximate rather than strictly one probe globally. |
| Sentence Transformers with a deterministic hash fallback | Real semantics in compose, fast hermetic tests in CI | Two embedders mean the namespace includes the embedder name; tests do not validate MiniLM quality. |
| SQLite + fakeredis in tests | Fast, no services, CI-friendly | SQL dialect differences (UUID, timestamps) are possible; Postgres is exercised in compose/CI images. |
| JWT for dashboard, API keys for inference | Human sessions and machine credentials have different lifetimes and revocation needs | Two auth paths to maintain. API keys are hashed, so they cannot be recovered, only rotated. |
| Postgres for logs and dashboard aggregation | Durable history and SQL for percentiles/filters | Percentiles computed per request from window rows; at very large scale, pre-aggregate or use a time-series store. |

## Repository layout

```
llmgate/
├── docker-compose.yml          # postgres, redis, backend, worker, seed, frontend, prometheus, grafana
├── .env.example
├── Makefile
├── README.md
├── backend/
│   ├── app/
│   │   ├── main.py             # FastAPI app, middleware, error handlers
│   │   ├── worker.py           # Redis Stream -> Postgres log worker
│   │   ├── gateway.py          # cache/budget/fallback/telemetry orchestration
│   │   ├── cache.py            # MiniLM/hash embedder + semantic cache
│   │   ├── rate_limit.py       # Lua token bucket
│   │   ├── budget.py           # Lua budget reservation/reconciliation
│   │   ├── circuit_breaker.py  # Redis-backed breaker
│   │   ├── logging_queue.py    # stream enqueue + batch writer
│   │   ├── pricing.py          # per-model prices, estimates, cost
│   │   ├── providers/          # OpenAI, Anthropic, mock, routing
│   │   ├── routers/            # auth, keys, dashboard, chat
│   │   ├── models.py           # SQLAlchemy schema
│   │   ├── security.py         # PBKDF2 passwords, API key hashing, JWT
│   │   ├── config.py           # pydantic-settings
│   │   └── metrics.py          # Prometheus definitions
│   ├── alembic/                # async migrations
│   ├── scripts/seed.py         # demo user/key/logs
│   ├── scripts/eval.py         # 500-prompt cache evaluation
│   ├── tests/                  # 60 tests, sqlite + fakeredis
│   ├── pyproject.toml
│   └── Dockerfile
├── frontend/
│   ├── src/pages/              # Dashboard, Keys, Playground, Login
│   ├── src/api.ts              # typed API client + SSE parser
│   ├── nginx.conf              # SPA + /api and /v1 proxy, buffering off
│   └── Dockerfile
├── deploy/
│   ├── prometheus/prometheus.yml
│   └── grafana/                # datasource + dashboard provisioning
├── loadtest/locustfile.py
└── .github/workflows/ci.yml
```

## Production notes

- Set `JWT_SECRET` to a random value >= 32 bytes, change demo credentials, and remove the `seed` service or set a strong `DEMO_API_KEY`.
- Terminate TLS in front of nginx and set `CORS_ORIGINS` to your real origin.
- Run multiple backend replicas behind a load balancer; Redis-backed limits, budgets, cache and circuits are already shared. Keep one worker consumer group.
- Budget counters use Redis TTLs keyed by month. They are authoritative for the hard stop; reconcile from Postgres after a Redis flush or use AOF persistence (enabled in compose).
- `llmgate_cache_similarity` and `scripts/eval.py` are the tools to calibrate `CACHE_THRESHOLD` before enabling the cache for real traffic.
- Prometheus scrapes a single backend target in compose. Under multiple replicas, use service discovery or one scrape target per replica.
