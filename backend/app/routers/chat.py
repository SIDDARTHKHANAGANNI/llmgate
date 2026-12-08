"""OpenAI-compatible /v1/chat/completions with SSE streaming."""
from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from redis.asyncio import Redis

from app import metrics
from app.config import settings
from app.deps import get_api_key
from app.gateway import (
    BudgetExceededError,
    KeyContext,
    ProviderUnavailableError,
    execute_chat,
    stream_chat,
)
from app.models import ApiKey
from app.pricing import PRICING
from app.providers.base import ChatMessage, ChatRequest
from app.rate_limit import check_rate_limit
from app.redis_client import redis_dep
from app.schemas import ChatCompletionRequest

router = APIRouter(prefix="/v1", tags=["openai"])


def _rate_headers(capacity: int, remaining: float, retry_after: float) -> dict[str, str]:
    return {
        "X-RateLimit-Limit": str(capacity),
        "X-RateLimit-Remaining": str(int(remaining)),
        "X-RateLimit-Reset": str(max(0, int(retry_after))),
    }


def _build_request(body: ChatCompletionRequest) -> ChatRequest:
    stop = body.stop
    if isinstance(stop, str):
        stop = [stop]
    return ChatRequest(
        model=body.model,
        messages=[ChatMessage(role=m.role, content=m.content) for m in body.messages],
        temperature=body.temperature if body.temperature is not None else 1.0,
        max_tokens=body.max_tokens or settings.default_max_tokens,
        top_p=body.top_p,
        stop=stop,
        stream=body.stream,
        user=body.user,
    )


def _context(request: Request, key: ApiKey) -> KeyContext:
    return KeyContext(
        key_id=key.id,
        user_id=key.user_id,
        cache_enabled=key.cache_enabled,
        monthly_budget_usd=key.monthly_budget_usd,
        request_id=getattr(request.state, "request_id", ""),
    )


@router.get("/models")
async def list_models() -> dict[str, Any]:
    created = int(time.time())
    return {
        "object": "list",
        "data": [
            {"id": name, "object": "model", "created": created, "owned_by": "llmgate"}
            for name in PRICING
        ],
    }


@router.post("/chat/completions")
async def chat_completions(
    body: ChatCompletionRequest,
    request: Request,
    key: Annotated[ApiKey, Depends(get_api_key)],
    redis: Annotated[Redis, Depends(redis_dep)],
):
    limit = await check_rate_limit(
        redis,
        identity=f"key:{key.id}",
        capacity=settings.rate_limit_capacity,
        refill_per_second=settings.rate_limit_refill_per_second,
        cost=settings.rate_limit_cost,
    )
    limit_headers = _rate_headers(limit.capacity, limit.remaining, limit.retry_after)
    if not limit.allowed:
        metrics.RATE_LIMITED.inc()
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded",
            headers={**limit_headers, "Retry-After": str(max(1, limit.reset_seconds))},
        )

    chat_request = _build_request(body)
    ctx = _context(request, key)
    request_id = ctx.request_id or f"req_{int(time.time() * 1000)}"
    base_headers = {
        **limit_headers,
        "X-Request-ID": request_id,
        "X-Cache": "BYPASS",
    }

    try:
        if body.stream:
            iterator, meta = await stream_chat(chat_request, ctx, redis)
            base_headers["X-Cache"] = "HIT" if meta.cache_hit else "MISS"
            base_headers["X-Provider"] = meta.provider
            return StreamingResponse(
                _sse_stream(iterator, chat_request.model, request_id),
                media_type="text/event-stream",
                headers={
                    **base_headers,
                    "Cache-Control": "no-cache",
                    "X-Accel-Buffering": "no",
                },
            )

        result = await execute_chat(chat_request, ctx, redis)
        content = {
            "id": f"chatcmpl-{request_id[:24]}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": result.model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": result.content},
                    "finish_reason": result.finish_reason,
                }
            ],
            "usage": {
                "prompt_tokens": result.usage.prompt_tokens,
                "completion_tokens": result.usage.completion_tokens,
                "total_tokens": result.usage.total_tokens,
            },
            "llmgate": {
                "provider": result.provider,
                "cache_hit": result.cache_hit,
                "cache_score": result.cache_score,
                "cost_usd": result.cost_usd,
                "latency_ms": round(result.latency_ms, 3),
                "overhead_ms": round(result.overhead_ms, 3),
            },
        }
        headers = {
            **base_headers,
            "X-Cache": "HIT" if result.cache_hit else "MISS",
            "X-Provider": result.provider,
            "X-LLMGate-Cost-USD": f"{result.cost_usd:.8f}",
            "X-LLMGate-Overhead-Ms": f"{result.overhead_ms:.3f}",
        }
        return JSONResponse(content=content, headers=headers)
    except BudgetExceededError as exc:
        return JSONResponse(
            status_code=402,
            content={
                "error": {
                    "message": str(exc),
                    "type": "budget_exceeded",
                    "code": 402,
                    "spent_usd": round(exc.spent, 6),
                    "cap_usd": exc.cap,
                }
            },
            headers=base_headers,
        )
    except ProviderUnavailableError as exc:
        return _error_response(
            502,
            "provider_unavailable",
            str(exc),
            headers=base_headers,
        )


async def _sse_stream(
    iterator: AsyncIterator,
    model: str,
    request_id: str,
) -> AsyncIterator[str]:
    created = int(time.time())
    chunk_id = f"chatcmpl-{request_id[:24]}"

    def chunk(delta: dict[str, Any], finish: str | None = None, usage: dict | None = None) -> str:
        payload: dict[str, Any] = {
            "id": chunk_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }
        if usage is not None:
            payload["usage"] = usage
        return f"data: {json.dumps(payload)}\n\n"

    async for event in iterator:
        if event.error:
            error_payload = {
                "error": {
                    "message": event.error,
                    "type": "provider_unavailable",
                    "code": 502,
                }
            }
            yield f"data: {json.dumps(error_payload)}\n\n"
            yield "data: [DONE]\n\n"
            return
        if event.done:
            usage = None
            if event.usage is not None:
                usage = {
                    "prompt_tokens": event.usage.prompt_tokens,
                    "completion_tokens": event.usage.completion_tokens,
                    "total_tokens": event.usage.total_tokens,
                }
            yield chunk({}, event.finish_reason or "stop", usage)
            yield "data: [DONE]\n\n"
            return
        if event.delta:
            yield chunk({"content": event.delta})


def _error_response(
    status_code: int, error_type: str, message: str, headers: dict[str, str]
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"message": message, "type": error_type, "code": status_code}},
        headers=headers,
    )
