"""Global async Redis client with a swappable instance for tests."""
from __future__ import annotations

from redis.asyncio import Redis

from app.config import settings

_client: Redis | None = None


def get_redis() -> Redis:
    global _client
    if _client is None:
        _client = Redis.from_url(settings.redis_url, decode_responses=False)
    return _client


def set_redis(client: Redis) -> None:
    global _client
    _client = client


async def close_redis() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def redis_dep() -> Redis:
    """FastAPI dependency; override this in tests."""
    return get_redis()
