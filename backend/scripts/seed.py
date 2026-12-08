"""Idempotent demo seed: user, API key and 60 minutes of request logs."""
from __future__ import annotations

import asyncio
import random
import uuid
from datetime import timedelta

from sqlalchemy import func, select

from app.budget import budget_key
from app.config import settings
from app.db import SessionLocal, engine
from app.logging_config import configure_logging
from app.models import ApiKey, RequestLog, User, utcnow
from app.redis_client import close_redis, get_redis
from app.security import hash_api_key, hash_password

MODELS = ("mock-small", "mock-large", "gpt-4o-mini")
PROVIDERS = {"mock-small": "mock", "mock-large": "mock", "gpt-4o-mini": "openai"}
PROMPTS = (
    "Summarize the benefits of semantic caching for LLM gateways.",
    "Write a haiku about observable systems.",
    "Explain circuit breakers in distributed systems.",
    "Draft a friendly release note for an API gateway.",
    "What is a token bucket rate limiter?",
)


async def main() -> None:
    configure_logging(settings.log_level)
    async with SessionLocal() as session:
        user = (
            await session.execute(select(User).where(User.email == settings.demo_user_email))
        ).scalar_one_or_none()
        if user is None:
            user = User(
                email=settings.demo_user_email,
                password_hash=hash_password(settings.demo_user_password),
            )
            session.add(user)
            await session.flush()

        key_hash = hash_api_key(settings.demo_api_key)
        key = (
            await session.execute(select(ApiKey).where(ApiKey.key_hash == key_hash))
        ).scalar_one_or_none()
        if key is None:
            key = ApiKey(
                user_id=user.id,
                name="Demo key",
                key_hash=key_hash,
                prefix=settings.demo_api_key[:12],
                cache_enabled=True,
                monthly_budget_usd=100.0,
            )
            session.add(key)
            await session.flush()

        existing = (
            await session.execute(
                select(func.count(RequestLog.id)).where(RequestLog.api_key_id == key.id)
            )
        ).scalar_one()
        seeded_cost = 0.0
        if existing == 0:
            seeded_cost = await _seed_logs(session, user, key)
        await session.commit()

    await _seed_budget(key.id, seeded_cost)
    await close_redis()
    await engine.dispose()

    print("=" * 78)
    print("LLMGate demo data ready")
    print("  dashboard : http://localhost:3000")
    print("  api docs  : http://localhost:8000/docs")
    print(f"  email     : {settings.demo_user_email}")
    print(f"  password  : {settings.demo_user_password}")
    print(f"  api key   : {settings.demo_api_key}")
    print("=" * 78)


async def _seed_logs(session, user: User, key: ApiKey) -> float:
    rng = random.Random(42)
    now = utcnow()
    total_cost = 0.0
    for index in range(240):
        minutes_ago = rng.randint(0, 59)
        created = now - timedelta(minutes=minutes_ago, seconds=rng.randint(0, 59))
        model = rng.choices(MODELS, weights=(6, 2, 2), k=1)[0]
        cache_hit = rng.random() < 0.32
        status = rng.choices((200, 429, 502), weights=(94, 4, 2), k=1)[0]
        latency = rng.uniform(8, 45) if cache_hit else rng.uniform(120, 950)
        if status != 200:
            latency = rng.uniform(5, 80)
        prompt_tokens = rng.randint(40, 400)
        completion_tokens = 0 if status != 200 else rng.randint(30, 320)
        cost = 0.0
        if status == 200 and not cache_hit:
            cost = round(
                prompt_tokens * 0.00005 / 1000 + completion_tokens * 0.0001 / 1000, 8
            )
        total_cost += cost
        session.add(
            RequestLog(
                request_id=f"seed-{index:04d}-{uuid.uuid4().hex[:12]}",
                user_id=user.id,
                api_key_id=key.id,
                model=model,
                provider="cache" if cache_hit else PROVIDERS[model],
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
                cost_usd=cost,
                latency_ms=latency,
                gateway_overhead_ms=max(1.0, latency * (0.08 if not cache_hit else 1.0)),
                cache_hit=cache_hit,
                stream=rng.random() < 0.15,
                status=status,
                error="rate limit exceeded" if status == 429 else (
                    "mock provider injected failure" if status == 502 else None
                ),
                created_at=created,
            )
        )
    print(f"seeded 240 request logs, spent ${total_cost:.6f}")
    return round(total_cost, 6)


async def _seed_budget(key_id: uuid.UUID, spent_usd: float) -> None:
    """Initialise the month-to-date counter without clobbering real usage."""
    try:
        redis = get_redis()
        await redis.set(budget_key(key_id), spent_usd, ex=40 * 24 * 3600, nx=True)
    except Exception as exc:
        print(f"warning: could not seed redis budget counter: {exc}")


if __name__ == "__main__":
    asyncio.run(main())
