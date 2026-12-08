"""Monthly budget reservation and hard-stop tests."""
from __future__ import annotations

import uuid

from app.budget import get_spent, reconcile_budget, reserve_budget
from tests.helpers import chat, create_key, signup


async def test_reserve_allows_under_cap(redis_client):
    key_id = uuid.uuid4()
    decision = await reserve_budget(redis_client, key_id, cap_usd=10.0, estimate_usd=1.5)
    assert decision.allowed is True
    assert decision.spent == 1.5
    assert decision.remaining == 8.5


async def test_reserve_denies_over_cap(redis_client):
    key_id = uuid.uuid4()
    decision = await reserve_budget(redis_client, key_id, cap_usd=1.0, estimate_usd=1.5)
    assert decision.allowed is False
    assert decision.spent == 0.0
    assert await get_spent(redis_client, key_id) == 0.0


async def test_reservation_accumulates(redis_client):
    key_id = uuid.uuid4()
    assert (await reserve_budget(redis_client, key_id, 1.0, 0.6)).allowed
    assert (await reserve_budget(redis_client, key_id, 1.0, 0.6)).allowed is False
    assert abs(await get_spent(redis_client, key_id) - 0.6) < 1e-9


async def test_reconcile_refunds_overestimate(redis_client):
    key_id = uuid.uuid4()
    await reserve_budget(redis_client, key_id, 5.0, 2.0)
    await reconcile_budget(redis_client, key_id, -1.25)
    assert abs(await get_spent(redis_client, key_id) - 0.75) < 1e-9


async def test_reconcile_never_goes_negative(redis_client):
    key_id = uuid.uuid4()
    await reconcile_budget(redis_client, key_id, -10.0)
    assert await get_spent(redis_client, key_id) == 0.0


async def test_budget_hard_stop_returns_402(client):
    data = await signup(client)
    key = await create_key(client, data["access_token"], monthly_budget_usd=0.000000001)
    response = await chat(client, key["key"], content="this should be blocked by budget")
    assert response.status_code == 402
    body = response.json()
    assert body["error"]["type"] == "budget_exceeded"
    assert body["error"]["cap_usd"] == 0.000000001


async def test_budget_usage_endpoint(client):
    data = await signup(client)
    key = await create_key(client, data["access_token"], monthly_budget_usd=5.0)
    response = await client.get(
        f"/api/keys/{key['id']}/usage",
        headers={"Authorization": f"Bearer {data['access_token']}"},
    )
    assert response.status_code == 200
    assert response.json()["remaining_usd"] == 5.0
