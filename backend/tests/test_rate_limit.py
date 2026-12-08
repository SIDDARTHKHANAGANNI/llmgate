"""Token bucket correctness, including concurrent bursts."""
from __future__ import annotations

import asyncio

from app.config import settings
from app.rate_limit import check_rate_limit
from tests.helpers import chat


async def test_burst_then_deny(redis_client):
    results = [
        await check_rate_limit(redis_client, "burst", capacity=3, refill_per_second=0, now=100.0)
        for _ in range(4)
    ]
    assert [result.allowed for result in results] == [True, True, True, False]


async def test_retry_after_is_computed(redis_client):
    first = await check_rate_limit(redis_client, "retry", capacity=1, refill_per_second=2, now=10.0)
    second = await check_rate_limit(redis_client, "retry", capacity=1, refill_per_second=2, now=10.0)
    assert first.allowed is True
    assert second.allowed is False
    assert 0.49 <= second.retry_after <= 0.51


async def test_refill_restores_tokens(redis_client):
    assert (
        await check_rate_limit(redis_client, "refill", capacity=1, refill_per_second=1, now=100.0)
    ).allowed
    assert not (
        await check_rate_limit(redis_client, "refill", capacity=1, refill_per_second=1, now=100.0)
    ).allowed
    assert (
        await check_rate_limit(redis_client, "refill", capacity=1, refill_per_second=1, now=101.0)
    ).allowed


async def test_concurrent_requests_are_atomic(redis_client):
    async def attempt() -> bool:
        result = await check_rate_limit(
            redis_client, "concurrent", capacity=10, refill_per_second=0, now=500.0
        )
        return result.allowed

    outcomes = await asyncio.gather(*[attempt() for _ in range(50)])
    assert sum(1 for allowed in outcomes if allowed) == 10


async def test_http_429_has_retry_after(client, tenant, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_capacity", 2)
    monkeypatch.setattr(settings, "rate_limit_refill_per_second", 0.0)
    assert (await chat(client, tenant["key"], content="one")).status_code == 200
    assert (await chat(client, tenant["key"], content="two")).status_code == 200
    response = await chat(client, tenant["key"], content="three")
    assert response.status_code == 429
    assert "retry-after" in {key.lower() for key in response.headers}
    assert int(response.headers["retry-after"]) >= 1
    assert response.headers["x-ratelimit-remaining"] == "0"
