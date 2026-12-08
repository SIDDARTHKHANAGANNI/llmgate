"""Redis-stream log queue and batch writer tests."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.logging_queue import enqueue_log, process_batch
from app.models import ApiKey, RequestLog


def payload_for(tenant, request_id: str = "req-log-1") -> dict:
    return {
        "request_id": request_id,
        "user_id": tenant["user"]["id"],
        "api_key_id": tenant["key_id"],
        "model": "mock-small",
        "provider": "mock",
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "total_tokens": 15,
        "cost_usd": 0.0001,
        "latency_ms": 12.5,
        "gateway_overhead_ms": 2.0,
        "cache_hit": False,
        "stream": False,
        "status": 200,
        "error": None,
        "created_at": datetime.now(UTC).isoformat(),
    }


async def test_batch_writer_persists_and_acks(client, tenant, redis_client):
    await enqueue_log(redis_client, payload_for(tenant))
    written = await process_batch(redis_client, count=10, block_ms=10, consumer="test-1")
    assert written == 1

    async with SessionLocal() as session:
        row = (
            await session.execute(
                select(RequestLog).where(RequestLog.request_id == "req-log-1")
            )
        ).scalar_one()
        assert row.total_tokens == 15
        assert row.cost_usd == 0.0001
        key = await session.get(ApiKey, uuid.UUID(tenant["key_id"]))
        assert key is not None and key.last_used_at is not None

    assert await process_batch(redis_client, count=10, block_ms=10, consumer="test-1") == 0


async def test_malformed_entry_is_dropped_not_retried(client, tenant, redis_client):
    await redis_client.xadd(settings.log_stream, {"payload": "{not json"})
    written = await process_batch(redis_client, count=10, block_ms=10, consumer="test-2")
    assert written == 0
    assert await process_batch(redis_client, count=10, block_ms=10, consumer="test-2") == 0


async def test_multiple_entries_are_batched(client, tenant, redis_client):
    for index in range(5):
        await enqueue_log(redis_client, payload_for(tenant, request_id=f"req-{index}"))
    written = await process_batch(redis_client, count=10, block_ms=10, consumer="test-3")
    assert written == 5
    async with SessionLocal() as session:
        rows = (
            await session.execute(
                select(RequestLog).where(RequestLog.request_id.like("req-%"))
            )
        ).scalars().all()
    assert len(rows) == 5
