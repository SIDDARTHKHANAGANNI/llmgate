"""Pytest fixtures: sqlite database, fake Redis and an ASGI client."""
from __future__ import annotations

import os
from pathlib import Path

TEST_DB = Path(__file__).resolve().parent / "test_llmgate.db"
if TEST_DB.exists():
    TEST_DB.unlink()

os.environ.update(
    {
        "ENVIRONMENT": "test",
        "DATABASE_URL": f"sqlite+aiosqlite:///{TEST_DB.as_posix()}",
        "REDIS_URL": "redis://localhost:6379/15",
        "JWT_SECRET": "test-secret-do-not-use-in-prod-0123456789",
        "EMBEDDINGS_BACKEND": "hash",
        "CACHE_THRESHOLD": "0.8",
        "RATE_LIMIT_CAPACITY": "1000",
        "RATE_LIMIT_REFILL_PER_SECOND": "1000",
        "AUTO_CREATE_TABLES": "false",
        "PROVIDER_MAX_RETRIES": "2",
        "PROVIDER_BACKOFF_BASE_SECONDS": "0",
        "FALLBACK_PROVIDER": "mock",
        "ENABLE_MOCK_FALLBACK": "true",
        "LOG_STREAM": "test:logs",
        "LOG_GROUP": "test-workers",
        "WORKER_BLOCK_MS": "10",
        "DEFAULT_MAX_TOKENS": "64",
        "CACHE_MAX_ENTRIES": "100",
    }
)

import fakeredis.aioredis  # noqa: E402
import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from app.db import Base, SessionLocal, engine, get_session  # noqa: E402
from app.main import app  # noqa: E402
from app.providers import reset_providers  # noqa: E402
from app.redis_client import redis_dep, set_redis  # noqa: E402
from tests.helpers import create_key, signup  # noqa: E402


@pytest.fixture
async def db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield


@pytest.fixture
async def redis_client():
    client = fakeredis.aioredis.FakeRedis(decode_responses=False)
    await client.flushall()
    set_redis(client)
    yield client
    await client.flushall()
    await client.aclose()


@pytest.fixture
async def client(db, redis_client):
    async def override_session():
        async with SessionLocal() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[redis_dep] = lambda: redis_client
    reset_providers()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()
    reset_providers()


@pytest.fixture
async def tenant(client):
    data = await signup(client)
    key = await create_key(client, data["access_token"])
    return {
        "token": data["access_token"],
        "user": data["user"],
        "key": key["key"],
        "key_id": key["id"],
    }
