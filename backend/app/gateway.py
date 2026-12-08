"""Gateway orchestration: cache, budget, fallback, circuit breaking, telemetry."""
from __future__ import annotations

import asyncio
import random
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis

from app import metrics
from app.budget import reconcile_budget, reserve_budget
from app.cache import CacheHit, SemanticCache, build_namespace, get_embedder
from app.circuit_breaker import CircuitBreaker, CircuitState
from app.config import settings
from app.logging_config import get_logger
from app.logging_queue import enqueue_log
from app.pricing import compute_cost, estimate_max_cost, estimate_prompt_tokens, metric_model
from app.providers import provider_chain
from app.providers.base import (
    BaseProvider,
    ChatRequest,
    Completion,
    ProviderError,
    StreamEvent,
    Usage,
)

logger = get_logger(__name__)


class BudgetExceededError(Exception):
    def __init__(self, spent: float, cap: float) -> None:
        super().__init__(f"Monthly budget exceeded: spent ${spent:.4f} of ${cap:.2f}")
        self.spent = spent
        self.cap = cap


class ProviderUnavailableError(Exception):
    pass


class InvalidRequestError(Exception):
    pass


@dataclass(slots=True)
class KeyContext:
    key_id: uuid.UUID
    user_id: uuid.UUID
    cache_enabled: bool
    monthly_budget_usd: float
    request_id: str


@dataclass(slots=True)
class GatewayResult:
    content: str
    model: str
    provider: str
    finish_reason: str
    usage: Usage
    cache_hit: bool
    cache_score: float | None
    cost_usd: float
    latency_ms: float
    overhead_ms: float
    status: int = 200


@dataclass(slots=True)
class StreamMeta:
    model: str
    cache_hit: bool = False
    cache_score: float | None = None
    provider: str = "pending"
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    overhead_ms: float = 0.0
    status: int = 200
    error: str | None = None


def _backoff_seconds(attempt: int) -> float:
    base = settings.provider_backoff_base_seconds
    if base <= 0:
        return 0.0
    return min(2.0, base * (2**attempt)) + random.uniform(0, base / 2)


def _namespace(ctx: KeyContext, request: ChatRequest) -> str:
    return build_namespace(
        key_id=str(ctx.key_id),
        model=request.model,
        temperature=request.temperature,
        system_prompt=request.system_prompt(),
        embedder_name=get_embedder().name,
    )


def _log_payload(
    ctx: KeyContext,
    request: ChatRequest,
    provider: str,
    usage: Usage,
    cost_usd: float,
    latency_ms: float,
    overhead_ms: float,
    cache_hit: bool,
    status: int,
    error: str | None,
) -> dict[str, Any]:
    return {
        "request_id": ctx.request_id,
        "user_id": str(ctx.user_id),
        "api_key_id": str(ctx.key_id),
        "model": request.model,
        "provider": provider,
        "prompt_tokens": usage.prompt_tokens,
        "completion_tokens": usage.completion_tokens,
        "total_tokens": usage.total_tokens,
        "cost_usd": cost_usd,
        "latency_ms": round(latency_ms, 3),
        "gateway_overhead_ms": round(max(0.0, overhead_ms), 3),
        "cache_hit": cache_hit,
        "stream": request.stream,
        "status": status,
        "error": error,
        "created_at": datetime.now(UTC).isoformat(),
    }


async def _emit_log(redis: Redis, payload: dict[str, Any]) -> None:
    try:
        await enqueue_log(redis, payload)
    except Exception as exc:  # logging must never break the response
        logger.warning("failed to enqueue request log: %s", exc)


def _record_metrics(
    request: ChatRequest,
    provider: str,
    cache_hit: bool,
    status: int,
    latency_ms: float,
    overhead_ms: float,
    usage: Usage,
    cost_usd: float,
) -> None:
    cache_label = "hit" if cache_hit else "miss"
    model_label = metric_model(request.model)
    metrics.REQUEST_COUNT.labels(
        provider=provider, model=model_label, status=str(status), cache=cache_label
    ).inc()
    metrics.REQUEST_LATENCY.labels(provider=provider, cache=cache_label).observe(latency_ms / 1000)
    metrics.GATEWAY_OVERHEAD.labels(cache=cache_label).observe(max(0.0, overhead_ms) / 1000)
    metrics.TOKENS_TOTAL.labels(direction="input", model=model_label).inc(usage.prompt_tokens)
    metrics.TOKENS_TOTAL.labels(direction="output", model=model_label).inc(usage.completion_tokens)
    if cost_usd > 0:
        metrics.COST_TOTAL.labels(model=model_label).inc(cost_usd)


async def _complete_with_fallback(
    request: ChatRequest, redis: Redis
) -> tuple[BaseProvider, Completion, float]:
    chain = provider_chain(request.model)
    last_error: ProviderError | None = None

    for provider in chain:
        breaker = CircuitBreaker(redis, provider.name)
        if not await breaker.allow():
            metrics.set_circuit_metric(provider.name, True)
            continue

        resolved = provider.resolve_model(request.model)
        sub_request = replace(request, model=resolved)
        for attempt in range(settings.provider_max_retries + 1):
            started = time.perf_counter()
            try:
                completion = await provider.complete(sub_request)
            except ProviderError as exc:
                last_error = exc
                metrics.PROVIDER_FAILURES.labels(
                    provider=provider.name, kind=exc.kind
                ).inc()
                if exc.retryable:
                    await breaker.record_failure()
                    state = await breaker.state()
                    metrics.set_circuit_metric(provider.name, state is CircuitState.OPEN)
                    if attempt < settings.provider_max_retries:
                        await asyncio.sleep(_backoff_seconds(attempt))
                        continue
                    break
                if exc.kind == "config_error":
                    break
                raise ProviderUnavailableError(str(exc)) from exc
            else:
                await breaker.record_success()
                metrics.set_circuit_metric(provider.name, False)
                return provider, completion, (time.perf_counter() - started) * 1000

    raise ProviderUnavailableError(
        str(last_error) if last_error else "no provider available for model"
    )


async def execute_chat(
    request: ChatRequest, ctx: KeyContext, redis: Redis
) -> GatewayResult:
    """Non-streaming path. Cache lookup -> budget reservation -> provider fallback."""
    started = time.perf_counter()
    metrics.INFLIGHT.inc()
    cache: SemanticCache | None = None
    namespace = ""
    try:
        if settings.cache_enabled and ctx.cache_enabled:
            namespace = _namespace(ctx, request)
            cache = SemanticCache(redis)
            hit = await cache.lookup(
                str(ctx.key_id), namespace, request.conversation_prompt(), settings.cache_threshold
            )
            if hit is not None:
                metrics.CACHE_LOOKUPS.labels(result="hit").inc()
                return await _finish_cache_hit(request, ctx, redis, hit, started)
            metrics.CACHE_LOOKUPS.labels(result="miss").inc()
        else:
            metrics.CACHE_LOOKUPS.labels(result="disabled").inc()

        prompt_tokens = estimate_prompt_tokens(request.messages)
        estimate = estimate_max_cost(request.model, prompt_tokens, request.max_tokens)
        decision = await reserve_budget(redis, ctx.key_id, ctx.monthly_budget_usd, estimate)
        if not decision.allowed:
            raise BudgetExceededError(decision.spent, decision.cap)

        try:
            provider, completion, provider_ms = await _complete_with_fallback(request, redis)
        except ProviderUnavailableError as exc:
            await reconcile_budget(redis, ctx.key_id, -estimate)
            latency = (time.perf_counter() - started) * 1000
            await _emit_log(
                redis,
                _log_payload(
                    ctx, request, "none", Usage(), 0.0, latency, latency, False, 502, str(exc)
                ),
            )
            _record_metrics(request, "none", False, 502, latency, latency, Usage(), 0.0)
            raise

        usage = completion.usage
        cost = compute_cost(completion.model, usage.prompt_tokens, usage.completion_tokens)
        await reconcile_budget(redis, ctx.key_id, cost - estimate)

        if cache is not None and completion.content:
            try:
                await cache.store(
                    str(ctx.key_id),
                    namespace,
                    request.conversation_prompt(),
                    completion.content,
                    usage.prompt_tokens,
                    usage.completion_tokens,
                )
            except Exception as exc:
                logger.warning("cache store failed: %s", exc)

        latency = (time.perf_counter() - started) * 1000
        overhead = max(0.0, latency - provider_ms)
        await _emit_log(
            redis,
            _log_payload(
                ctx,
                request,
                provider.name,
                usage,
                cost,
                latency,
                overhead,
                False,
                200,
                None,
            ),
        )
        _record_metrics(request, provider.name, False, 200, latency, overhead, usage, cost)
        return GatewayResult(
            content=completion.content,
            model=request.model,
            provider=provider.name,
            finish_reason=completion.finish_reason,
            usage=usage,
            cache_hit=False,
            cache_score=None,
            cost_usd=cost,
            latency_ms=latency,
            overhead_ms=overhead,
        )
    finally:
        metrics.INFLIGHT.dec()


async def _finish_cache_hit(
    request: ChatRequest,
    ctx: KeyContext,
    redis: Redis,
    hit: CacheHit,
    started: float,
) -> GatewayResult:
    latency = (time.perf_counter() - started) * 1000
    usage = Usage(hit.prompt_tokens, hit.completion_tokens)
    await _emit_log(
        redis,
        _log_payload(
            ctx, request, "cache", usage, 0.0, latency, latency, True, 200, None
        ),
    )
    _record_metrics(request, "cache", True, 200, latency, latency, usage, 0.0)
    return GatewayResult(
        content=hit.response,
        model=request.model,
        provider="cache",
        finish_reason="stop",
        usage=usage,
        cache_hit=True,
        cache_score=hit.score,
        cost_usd=0.0,
        latency_ms=latency,
        overhead_ms=latency,
    )


async def stream_chat(
    request: ChatRequest, ctx: KeyContext, redis: Redis
) -> tuple[AsyncIterator[StreamEvent], StreamMeta]:
    """Prepare a streaming response, resolving cache/budget before headers are sent."""
    meta = StreamMeta(model=request.model)
    started = time.perf_counter()
    cache: SemanticCache | None = None
    namespace = ""

    if settings.cache_enabled and ctx.cache_enabled:
        namespace = _namespace(ctx, request)
        cache = SemanticCache(redis)
        hit = await cache.lookup(
            str(ctx.key_id), namespace, request.conversation_prompt(), settings.cache_threshold
        )
        if hit is not None:
            metrics.CACHE_LOOKUPS.labels(result="hit").inc()
            meta.cache_hit = True
            meta.cache_score = hit.score
            meta.provider = "cache"
            meta.usage = Usage(hit.prompt_tokens, hit.completion_tokens)
            return _replay_cache(request, ctx, redis, hit, started, meta), meta
        metrics.CACHE_LOOKUPS.labels(result="miss").inc()
    else:
        metrics.CACHE_LOOKUPS.labels(result="disabled").inc()

    prompt_tokens = estimate_prompt_tokens(request.messages)
    estimate = estimate_max_cost(request.model, prompt_tokens, request.max_tokens)
    decision = await reserve_budget(redis, ctx.key_id, ctx.monthly_budget_usd, estimate)
    if not decision.allowed:
        raise BudgetExceededError(decision.spent, decision.cap)

    generator = _stream_with_telemetry(
        request, ctx, redis, namespace, cache, estimate, started, meta
    )
    return generator, meta


async def _replay_cache(
    request: ChatRequest,
    ctx: KeyContext,
    redis: Redis,
    hit: CacheHit,
    started: float,
    meta: StreamMeta,
) -> AsyncIterator[StreamEvent]:
    yield StreamEvent(delta=hit.response)
    yield StreamEvent(
        done=True,
        finish_reason="stop",
        usage=Usage(hit.prompt_tokens, hit.completion_tokens),
    )
    latency = (time.perf_counter() - started) * 1000
    meta.latency_ms = latency
    meta.overhead_ms = latency
    usage = Usage(hit.prompt_tokens, hit.completion_tokens)
    await _emit_log(
        redis,
        _log_payload(
            ctx, request, "cache", usage, 0.0, latency, latency, True, 200, None
        ),
    )
    _record_metrics(request, "cache", True, 200, latency, latency, usage, 0.0)


async def _open_stream_with_fallback(
    request: ChatRequest, redis: Redis
) -> tuple[AsyncIterator[StreamEvent], BaseProvider, StreamEvent | None]:
    chain = provider_chain(request.model)
    last_error: ProviderError | None = None

    for provider in chain:
        breaker = CircuitBreaker(redis, provider.name)
        if not await breaker.allow():
            metrics.set_circuit_metric(provider.name, True)
            continue

        resolved = provider.resolve_model(request.model)
        sub_request = replace(request, model=resolved, stream=True)
        for attempt in range(settings.provider_max_retries + 1):
            try:
                iterator = provider.stream(sub_request)
                first = await anext(iterator)
            except StopAsyncIteration:
                await breaker.record_success()
                return _empty_stream(), provider, None
            except ProviderError as exc:
                last_error = exc
                metrics.PROVIDER_FAILURES.labels(
                    provider=provider.name, kind=exc.kind
                ).inc()
                if exc.retryable:
                    await breaker.record_failure()
                    if attempt < settings.provider_max_retries:
                        await asyncio.sleep(_backoff_seconds(attempt))
                        continue
                    break
                if exc.kind == "config_error":
                    break
                raise ProviderUnavailableError(str(exc)) from exc
            else:
                await breaker.record_success()
                metrics.set_circuit_metric(provider.name, False)
                return iterator, provider, first

    raise ProviderUnavailableError(
        str(last_error) if last_error else "no provider available for model"
    )


async def _empty_stream() -> AsyncIterator[StreamEvent]:
    yield StreamEvent(done=True, finish_reason="stop", usage=Usage())


async def _prepend(
    first: StreamEvent | None, iterator: AsyncIterator[StreamEvent]
) -> AsyncIterator[StreamEvent]:
    if first is not None:
        yield first
    async for event in iterator:
        yield event


async def _stream_with_telemetry(
    request: ChatRequest,
    ctx: KeyContext,
    redis: Redis,
    namespace: str,
    cache: SemanticCache | None,
    estimate: float,
    started: float,
    meta: StreamMeta,
) -> AsyncIterator[StreamEvent]:
    chunks: list[str] = []
    usage = Usage()
    finish_reason = "stop"
    provider_name = "none"
    status = 200
    error_text: str | None = None
    provider_started: float | None = None
    completed = False
    metrics.INFLIGHT.inc()

    try:
        iterator, provider, first = await _open_stream_with_fallback(request, redis)
        provider_name = provider.name
        meta.provider = provider.name
        provider_started = time.perf_counter()

        async for event in _prepend(first, iterator):
            if event.delta:
                chunks.append(event.delta)
            if event.usage is not None:
                usage = event.usage
            if event.finish_reason:
                finish_reason = event.finish_reason
            if event.error:
                raise ProviderUnavailableError(event.error)
            if event.done:
                continue
            yield event

        completed = True
        yield StreamEvent(done=True, finish_reason=finish_reason, usage=usage)
    except ProviderUnavailableError as exc:
        status = 502
        error_text = str(exc)
        meta.status = status
        meta.error = error_text
        yield StreamEvent(error=error_text, done=True)
    except (asyncio.CancelledError, GeneratorExit):
        status = 499
        error_text = "client disconnected"
        raise
    finally:
        provider_ms = (
            (time.perf_counter() - provider_started) * 1000 if provider_started else 0.0
        )
        latency = (time.perf_counter() - started) * 1000
        overhead = max(0.0, latency - provider_ms)
        content = "".join(chunks)
        cost = (
            compute_cost(request.model, usage.prompt_tokens, usage.completion_tokens)
            if completed
            else 0.0
        )

        if completed:
            await reconcile_budget(redis, ctx.key_id, cost - estimate)
            if cache is not None and content:
                try:
                    await cache.store(
                        str(ctx.key_id),
                        namespace,
                        request.conversation_prompt(),
                        content,
                        usage.prompt_tokens,
                        usage.completion_tokens,
                    )
                except Exception as exc:
                    logger.warning("cache store failed: %s", exc)
        else:
            await reconcile_budget(redis, ctx.key_id, -estimate)

        meta.usage = usage
        meta.cost_usd = cost
        meta.latency_ms = latency
        meta.overhead_ms = overhead
        meta.status = status
        meta.error = error_text

        await _emit_log(
            redis,
            _log_payload(
                ctx,
                request,
                provider_name,
                usage,
                cost,
                latency,
                overhead,
                False,
                status,
                error_text,
            ),
        )
        _record_metrics(
            request, provider_name, False, status, latency, overhead, usage, cost
        )
        metrics.INFLIGHT.dec()
