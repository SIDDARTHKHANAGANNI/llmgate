"""Redis Stream based request-log queue and Postgres batch writer."""
from __future__ import annotations

import json
import logging
import os
import uuid
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.db import SessionLocal
from app.models import ApiKey, RequestLog, utcnow

logger = logging.getLogger(__name__)


def consumer_name() -> str:
    return f"{settings.worker_consumer}-{os.getpid()}"


async def enqueue_log(redis: Redis, payload: dict[str, Any]) -> str:
    """Fire-and-forget enqueue; the request path never waits on Postgres."""
    message_id = await redis.xadd(
        settings.log_stream,
        {"payload": json.dumps(payload)},
        maxlen=100_000,
        approximate=True,
    )
    return message_id.decode() if isinstance(message_id, bytes) else str(message_id)


async def ensure_group(redis: Redis) -> None:
    try:
        await redis.xgroup_create(settings.log_stream, settings.log_group, id="0", mkstream=True)
    except Exception as exc:  # BUSYGROUP means it already exists
        if "BUSYGROUP" not in str(exc):
            raise


def _decode_fields(fields: dict) -> dict[str, str]:
    decoded: dict[str, str] = {}
    for key, value in fields.items():
        k = key.decode() if isinstance(key, bytes) else key
        v = value.decode() if isinstance(value, bytes) else value
        decoded[k] = v
    return decoded


def _row_from_payload(payload: dict[str, Any]) -> RequestLog:
    created_raw = payload.get("created_at")
    if created_raw:
        created_at = datetime.fromisoformat(str(created_raw).replace("Z", "+00:00"))
        if created_at.tzinfo is not None:
            created_at = created_at.astimezone(UTC).replace(tzinfo=None)
    else:
        created_at = utcnow()
    return RequestLog(
        id=uuid.uuid4(),
        request_id=str(payload["request_id"]),
        user_id=uuid.UUID(str(payload["user_id"])),
        api_key_id=uuid.UUID(str(payload["api_key_id"])),
        model=str(payload.get("model", "unknown")),
        provider=str(payload.get("provider", "unknown")),
        prompt_tokens=int(payload.get("prompt_tokens", 0)),
        completion_tokens=int(payload.get("completion_tokens", 0)),
        total_tokens=int(payload.get("total_tokens", 0)),
        cost_usd=float(payload.get("cost_usd", 0.0)),
        latency_ms=float(payload.get("latency_ms", 0.0)),
        gateway_overhead_ms=float(payload.get("gateway_overhead_ms", 0.0)),
        cache_hit=bool(payload.get("cache_hit", False)),
        stream=bool(payload.get("stream", False)),
        status=int(payload.get("status", 200)),
        error=payload.get("error"),
        created_at=created_at,
    )


async def process_batch(
    redis: Redis,
    session_factory: async_sessionmaker[AsyncSession] = SessionLocal,
    count: int | None = None,
    block_ms: int | None = None,
    consumer: str | None = None,
) -> int:
    await ensure_group(redis)
    response = await redis.xreadgroup(
        settings.log_group,
        consumer or consumer_name(),
        {settings.log_stream: ">"},
        count=count or settings.worker_batch_size,
        block=block_ms if block_ms is not None else settings.worker_block_ms,
    )
    if not response:
        return 0

    entries = response[0][1]
    if not entries:
        return 0

    rows: list[RequestLog] = []
    message_ids: list[str] = []
    key_ids: set[uuid.UUID] = set()
    for message_id, fields in entries:
        decoded = _decode_fields(fields)
        try:
            payload = json.loads(decoded["payload"])
            row = _row_from_payload(payload)
        except Exception:
            logger.exception("discarding malformed log entry %s", message_id)
            message_ids.append(message_id)
            continue
        rows.append(row)
        key_ids.add(row.api_key_id)
        message_ids.append(message_id)

    if rows:
        async with session_factory() as session:
            session.add_all(rows)
            if key_ids:
                await session.execute(
                    update(ApiKey)
                    .where(ApiKey.id.in_(key_ids))
                    .values(last_used_at=utcnow())
                )
            await session.commit()

    if message_ids:
        await redis.xack(settings.log_stream, settings.log_group, *message_ids)
    return len(rows)
