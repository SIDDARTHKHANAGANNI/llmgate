"""Shared API helpers for tests."""
from __future__ import annotations

import uuid
from typing import Any

from httpx import AsyncClient, Response


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def signup(
    client: AsyncClient,
    email: str | None = None,
    password: str = "password123",
) -> dict[str, Any]:
    payload = {
        "email": email or f"user-{uuid.uuid4().hex[:10]}@example.com",
        "password": password,
    }
    response = await client.post("/api/auth/signup", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def create_key(
    client: AsyncClient,
    token: str,
    name: str = "test-key",
    monthly_budget_usd: float = 50.0,
    cache_enabled: bool = True,
) -> dict[str, Any]:
    response = await client.post(
        "/api/keys",
        headers=bearer(token),
        json={
            "name": name,
            "monthly_budget_usd": monthly_budget_usd,
            "cache_enabled": cache_enabled,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def chat(
    client: AsyncClient,
    api_key: str,
    content: str = "Hello from the test suite",
    model: str = "mock-small",
    max_tokens: int = 64,
    **overrides: Any,
) -> Response:
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": max_tokens,
    }
    payload.update(overrides)
    return await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json=payload,
    )
