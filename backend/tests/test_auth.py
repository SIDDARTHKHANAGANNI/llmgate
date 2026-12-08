"""Authentication and API-key lifecycle tests."""
from __future__ import annotations

import uuid

from app.security import create_access_token, hash_api_key
from tests.helpers import bearer, chat, create_key, signup


async def test_signup_returns_token_and_user(client):
    response = await client.post(
        "/api/auth/signup", json={"email": "alice@example.com", "password": "password123"}
    )
    assert response.status_code == 201
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"]
    assert body["user"]["email"] == "alice@example.com"


async def test_signup_duplicate_email_conflict(client):
    payload = {"email": "dup@example.com", "password": "password123"}
    assert (await client.post("/api/auth/signup", json=payload)).status_code == 201
    assert (await client.post("/api/auth/signup", json=payload)).status_code == 409


async def test_signup_rejects_short_password(client):
    response = await client.post(
        "/api/auth/signup", json={"email": "short@example.com", "password": "abc"}
    )
    assert response.status_code == 422


async def test_login_success(client):
    await signup(client, email="bob@example.com", password="password123")
    response = await client.post(
        "/api/auth/login", json={"email": "bob@example.com", "password": "password123"}
    )
    assert response.status_code == 200
    assert response.json()["access_token"]


async def test_login_wrong_password(client):
    await signup(client, email="carl@example.com", password="password123")
    response = await client.post(
        "/api/auth/login", json={"email": "carl@example.com", "password": "nope-nope"}
    )
    assert response.status_code == 401


async def test_me_requires_token(client):
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_me_returns_current_user(client):
    data = await signup(client, email="dana@example.com")
    response = await client.get("/api/auth/me", headers=bearer(data["access_token"]))
    assert response.status_code == 200
    assert response.json()["email"] == "dana@example.com"


async def test_create_key_returns_raw_once(client):
    data = await signup(client)
    key = await create_key(client, data["access_token"], name="production")
    assert key["key"].startswith("llmg_")
    assert key["prefix"] == key["key"][:12]

    listing = await client.get("/api/keys", headers=bearer(data["access_token"]))
    assert listing.status_code == 200
    keys = listing.json()
    assert len(keys) == 1
    assert "key" not in keys[0] or keys[0]["key"] is None
    assert "key_hash" not in keys[0]


async def test_key_is_stored_hashed(client):
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import ApiKey

    data = await signup(client)
    key = await create_key(client, data["access_token"])
    async with SessionLocal() as session:
        row = (
            await session.execute(select(ApiKey).where(ApiKey.id == uuid.UUID(key["id"])))
        ).scalar_one()
    assert row.key_hash == hash_api_key(key["key"])
    assert row.key_hash != key["key"]


async def test_revoked_key_is_rejected(client):
    data = await signup(client)
    key = await create_key(client, data["access_token"])
    revoke = await client.post(
        f"/api/keys/{key['id']}/revoke", headers=bearer(data["access_token"])
    )
    assert revoke.status_code == 200
    assert revoke.json()["revoked"] is True
    response = await chat(client, key["key"])
    assert response.status_code == 401


async def test_invalid_api_key_rejected(client):
    data = await signup(client)
    response = await chat(client, "llmg_not-a-real-key")
    assert response.status_code == 401
    assert data  # keep fixture explicit


async def test_expired_jwt_rejected(client):
    data = await signup(client)
    expired = create_access_token(data["user"]["id"], expires_minutes=-5)
    response = await client.get("/api/auth/me", headers=bearer(expired))
    assert response.status_code == 401
