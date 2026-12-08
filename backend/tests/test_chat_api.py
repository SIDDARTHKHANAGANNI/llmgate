"""End-to-end chat completions, SSE, metrics and health tests."""
from __future__ import annotations

import json

from app.config import settings
from tests.helpers import chat


async def test_non_stream_completion_shape(client, tenant):
    response = await chat(client, tenant["key"], content="Tell me about gateways")
    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "chat.completion"
    assert body["model"] == "mock-small"
    assert body["choices"][0]["message"]["role"] == "assistant"
    assert body["choices"][0]["message"]["content"]
    assert body["usage"]["total_tokens"] > 0
    assert body["llmgate"]["cache_hit"] is False
    assert response.headers["x-provider"] == "mock"
    assert response.headers["x-cache"] == "MISS"
    assert response.headers["x-request-id"]
    assert float(response.headers["x-response-time-ms"]) > 0


async def test_streaming_sse_contains_chunks_and_done(client, tenant):
    async with client.stream(
        "POST",
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {tenant['key']}"},
        json={
            "model": "mock-small",
            "messages": [{"role": "user", "content": "stream this response"}],
            "max_tokens": 64,
            "stream": True,
        },
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        body = "".join([chunk async for chunk in response.aiter_text()])

    assert "data: [DONE]" in body
    data_lines = [line for line in body.splitlines() if line.startswith("data: {")]
    assert len(data_lines) >= 2
    first = json.loads(data_lines[0][6:])
    assert first["object"] == "chat.completion.chunk"
    assert first["choices"][0]["delta"]["content"]
    final = json.loads(data_lines[-1][6:])
    assert final["usage"]["total_tokens"] > 0


async def test_repeated_prompt_hits_cache(client, tenant):
    first = await chat(client, tenant["key"], content="cache me if you can")
    second = await chat(client, tenant["key"], content="cache me if you can")
    assert first.headers["x-cache"] == "MISS"
    assert second.headers["x-cache"] == "HIT"
    assert (
        first.json()["choices"][0]["message"]["content"]
        == second.json()["choices"][0]["message"]["content"]
    )
    assert second.json()["llmgate"]["cost_usd"] == 0.0
    assert second.json()["llmgate"]["provider"] == "cache"


async def test_stream_can_replay_cached_answer(client, tenant):
    first = await chat(client, tenant["key"], content="stream replay prompt")
    assert first.status_code == 200
    async with client.stream(
        "POST",
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {tenant['key']}"},
        json={
            "model": "mock-small",
            "messages": [{"role": "user", "content": "stream replay prompt"}],
            "max_tokens": 64,
            "stream": True,
        },
    ) as response:
        assert response.headers["x-cache"] == "HIT"
        body = "".join([chunk async for chunk in response.aiter_text()])
    assert "data: [DONE]" in body
    assert first.json()["choices"][0]["message"]["content"][:20] in body


async def test_request_log_is_enqueued(client, tenant, redis_client):
    await chat(client, tenant["key"], content="log me")
    assert await redis_client.xlen(settings.log_stream) == 1


async def test_missing_provider_keys_fall_back_to_mock(client, tenant):
    response = await chat(client, tenant["key"], model="gpt-4o-mini", content="no keys here")
    assert response.status_code == 200
    assert response.headers["x-provider"] == "mock"


async def test_models_endpoint(client):
    response = await client.get("/v1/models")
    assert response.status_code == 200
    ids = [model["id"] for model in response.json()["data"]]
    assert "mock-small" in ids
    assert "gpt-4o-mini" in ids


async def test_metrics_endpoint_exposes_prometheus(client, tenant):
    await chat(client, tenant["key"], content="metrics please")
    response = await client.get("/metrics")
    assert response.status_code == 200
    assert "llmgate_requests_total" in response.text
    assert "llmgate_request_latency_seconds" in response.text


async def test_healthz_reports_dependencies(client):
    response = await client.get("/healthz")
    assert response.status_code == 200
    body = response.json()
    assert body["redis"] is True
    assert body["database"] is True
