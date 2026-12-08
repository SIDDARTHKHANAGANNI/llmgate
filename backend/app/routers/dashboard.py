"""Dashboard aggregation endpoints backed by request_logs."""
from __future__ import annotations

import math
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps import get_current_user
from app.models import ApiKey, RequestLog, User, utcnow
from app.schemas import (
    CostBucket,
    DashboardSummary,
    RecentLogOut,
    SeriesPoint,
)

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[int(position)]
    return ordered[lower] * (upper - position) + ordered[upper] * (position - lower)


def _naive_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _iso(minute: datetime) -> str:
    return _naive_utc(minute).isoformat() + "Z"


@router.get("/summary", response_model=DashboardSummary)
async def summary(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    window_minutes: Annotated[int, Query(ge=1, le=1440)] = 60,
    recent_limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> DashboardSummary:
    now = utcnow()
    since = now - timedelta(minutes=window_minutes)

    rows = (
        (
            await session.execute(
                select(RequestLog)
                .where(RequestLog.user_id == user.id, RequestLog.created_at >= since)
                .order_by(RequestLog.created_at.desc())
                .limit(20000)
            )
        )
        .scalars()
        .all()
    )
    keys = (
        (await session.execute(select(ApiKey).where(ApiKey.user_id == user.id)))
        .scalars()
        .all()
    )
    key_names: dict[uuid.UUID, str] = {key.id: key.name for key in keys}

    total = len(rows)
    errors = sum(1 for row in rows if row.status >= 400)
    cache_hits = sum(1 for row in rows if row.cache_hit)
    latencies = [row.latency_ms for row in rows]
    total_cost = round(sum(row.cost_usd for row in rows), 6)
    total_tokens = sum(row.total_tokens for row in rows)

    buckets: dict[datetime, dict[str, float]] = defaultdict(
        lambda: {"requests": 0, "errors": 0, "cache_hits": 0, "latencies": [], "cost": 0.0}
    )
    per_key: dict[uuid.UUID, dict[str, float]] = defaultdict(
        lambda: {"requests": 0, "cost": 0.0, "tokens": 0}
    )
    per_model: dict[str, dict[str, float]] = defaultdict(
        lambda: {"requests": 0, "cost": 0.0, "tokens": 0}
    )

    for row in rows:
        minute = _naive_utc(row.created_at).replace(second=0, microsecond=0)
        bucket = buckets[minute]
        bucket["requests"] += 1
        bucket["errors"] += 1 if row.status >= 400 else 0
        bucket["cache_hits"] += 1 if row.cache_hit else 0
        bucket["latencies"].append(row.latency_ms)
        bucket["cost"] += row.cost_usd

        key_bucket = per_key[row.api_key_id]
        key_bucket["requests"] += 1
        key_bucket["cost"] += row.cost_usd
        key_bucket["tokens"] += row.total_tokens

        model_bucket = per_model[row.model]
        model_bucket["requests"] += 1
        model_bucket["cost"] += row.cost_usd
        model_bucket["tokens"] += row.total_tokens

    series: list[SeriesPoint] = []
    cursor = since.replace(second=0, microsecond=0)
    end = now.replace(second=0, microsecond=0)
    while cursor <= end:
        bucket = buckets.get(cursor)
        latencies_bucket: list[float] = bucket["latencies"] if bucket else []
        series.append(
            SeriesPoint(
                minute=_iso(cursor),
                requests=int(bucket["requests"]) if bucket else 0,
                errors=int(bucket["errors"]) if bucket else 0,
                cache_hits=int(bucket["cache_hits"]) if bucket else 0,
                p50=round(_percentile(latencies_bucket, 0.50), 2),
                p95=round(_percentile(latencies_bucket, 0.95), 2),
                cost=round(float(bucket["cost"]), 6) if bucket else 0.0,
            )
        )
        cursor += timedelta(minutes=1)

    cost_by_key = sorted(
        [
            CostBucket(
                name=key_names.get(key_id, str(key_id)),
                requests=int(data["requests"]),
                cost=round(data["cost"], 6),
                tokens=int(data["tokens"]),
            )
            for key_id, data in per_key.items()
        ],
        key=lambda bucket: bucket.cost,
        reverse=True,
    )
    cost_by_model = sorted(
        [
            CostBucket(
                name=model,
                requests=int(data["requests"]),
                cost=round(data["cost"], 6),
                tokens=int(data["tokens"]),
            )
            for model, data in per_model.items()
        ],
        key=lambda bucket: bucket.cost,
        reverse=True,
    )

    recent = [
        RecentLogOut(
            id=row.id,
            request_id=row.request_id,
            model=row.model,
            provider=row.provider,
            status=row.status,
            cache_hit=row.cache_hit,
            stream=row.stream,
            latency_ms=round(row.latency_ms, 2),
            gateway_overhead_ms=round(row.gateway_overhead_ms, 2),
            prompt_tokens=row.prompt_tokens,
            completion_tokens=row.completion_tokens,
            cost_usd=round(row.cost_usd, 8),
            error=row.error,
            created_at=row.created_at,
        )
        for row in rows[:recent_limit]
    ]

    return DashboardSummary(
        window_minutes=window_minutes,
        requests=total,
        requests_per_minute=round(total / window_minutes, 2),
        error_rate=round(errors / total, 4) if total else 0.0,
        cache_hit_rate=round(cache_hits / total, 4) if total else 0.0,
        p50_latency_ms=round(_percentile(latencies, 0.50), 2),
        p95_latency_ms=round(_percentile(latencies, 0.95), 2),
        total_cost_usd=total_cost,
        total_tokens=total_tokens,
        series=series,
        cost_by_key=cost_by_key,
        cost_by_model=cost_by_model,
        recent=recent,
    )
