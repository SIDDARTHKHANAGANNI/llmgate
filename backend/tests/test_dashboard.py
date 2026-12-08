"""Dashboard aggregation tests using directly inserted request logs."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from app.db import SessionLocal
from app.models import RequestLog, utcnow
from app.routers.dashboard import _iso, _naive_utc
from tests.helpers import bearer, create_key, signup


def test_timezone_aware_timestamps_are_normalised():
    """Postgres returns aware datetimes; series bucketing must use naive UTC."""
    aware = datetime(2026, 1, 1, 12, 34, 56, tzinfo=UTC)
    assert _naive_utc(aware) == datetime(2026, 1, 1, 12, 34, 56)
    assert _iso(aware) == "2026-01-01T12:34:56Z"
    assert _iso(datetime(2026, 1, 1, 12, 34, 56)) == "2026-01-01T12:34:56Z"


async def _insert_logs(tenant, latencies, cache_hits, statuses, costs):
    async with SessionLocal() as session:
        for index, latency in enumerate(latencies):
            session.add(
                RequestLog(
                    request_id=f"dash-{index}-{uuid.uuid4().hex[:8]}",
                    user_id=uuid.UUID(tenant["user"]["id"]),
                    api_key_id=uuid.UUID(tenant["key_id"]),
                    model="mock-small",
                    provider="mock",
                    prompt_tokens=10,
                    completion_tokens=5,
                    total_tokens=15,
                    cost_usd=costs[index],
                    latency_ms=latency,
                    gateway_overhead_ms=2.5,
                    cache_hit=cache_hits[index],
                    stream=False,
                    status=statuses[index],
                    error=None,
                    created_at=utcnow(),
                )
            )
        await session.commit()


async def test_summary_aggregates_metrics(client, tenant):
    await _insert_logs(
        tenant,
        latencies=[100.0, 200.0, 300.0, 400.0],
        cache_hits=[False, False, True, True],
        statuses=[200, 200, 200, 500],
        costs=[0.001, 0.002, 0.0, 0.0],
    )
    response = await client.get(
        "/api/dashboard/summary?window_minutes=60", headers=bearer(tenant["token"])
    )
    assert response.status_code == 200
    body = response.json()
    assert body["requests"] == 4
    assert body["cache_hit_rate"] == 0.5
    assert body["error_rate"] == 0.25
    assert body["p50_latency_ms"] == 250.0
    assert body["p95_latency_ms"] == 385.0
    assert abs(body["total_cost_usd"] - 0.003) < 1e-9
    assert body["total_tokens"] == 60
    assert body["cost_by_key"][0]["name"] == "test-key"
    assert body["cost_by_model"][0]["name"] == "mock-small"
    assert len(body["recent"]) == 4
    assert len(body["series"]) >= 60


async def test_empty_summary_is_zeroed(client):
    data = await signup(client)
    await create_key(client, data["access_token"])
    response = await client.get(
        "/api/dashboard/summary", headers=bearer(data["access_token"])
    )
    assert response.status_code == 200
    body = response.json()
    assert body["requests"] == 0
    assert body["p50_latency_ms"] == 0
    assert body["cache_hit_rate"] == 0
    assert body["recent"] == []


async def test_dashboard_requires_auth(client):
    assert (await client.get("/api/dashboard/summary")).status_code == 401
