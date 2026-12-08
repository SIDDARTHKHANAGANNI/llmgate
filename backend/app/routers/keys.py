"""API-key management: create (shown once), list, update, revoke."""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.budget import get_spent
from app.config import settings
from app.db import get_session
from app.deps import get_current_user
from app.models import ApiKey, User
from app.redis_client import redis_dep
from app.schemas import KeyCreateRequest, KeyOut, KeyUpdateRequest, KeyUsageOut
from app.security import generate_api_key

router = APIRouter(prefix="/keys", tags=["keys"])


async def _owned_key(
    key_id: uuid.UUID, user: User, session: AsyncSession
) -> ApiKey:
    key = await session.get(ApiKey, key_id)
    if key is None or key.user_id != user.id:
        raise HTTPException(status_code=404, detail="API key not found")
    return key


@router.post("", response_model=KeyOut, status_code=status.HTTP_201_CREATED)
async def create_key(
    body: KeyCreateRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> KeyOut:
    raw, key_hash, prefix = generate_api_key()
    key = ApiKey(
        user_id=user.id,
        name=body.name,
        key_hash=key_hash,
        prefix=prefix,
        cache_enabled=body.cache_enabled,
        monthly_budget_usd=(
            body.monthly_budget_usd
            if body.monthly_budget_usd is not None
            else settings.default_monthly_budget_usd
        ),
    )
    session.add(key)
    await session.commit()
    await session.refresh(key)
    out = KeyOut.model_validate(key)
    out.key = raw
    return out


@router.get("", response_model=list[KeyOut])
async def list_keys(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[KeyOut]:
    result = await session.execute(
        select(ApiKey).where(ApiKey.user_id == user.id).order_by(ApiKey.created_at.desc())
    )
    return [KeyOut.model_validate(key) for key in result.scalars().all()]


@router.patch("/{key_id}", response_model=KeyOut)
async def update_key(
    key_id: uuid.UUID,
    body: KeyUpdateRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> KeyOut:
    key = await _owned_key(key_id, user, session)
    if body.name is not None:
        key.name = body.name
    if body.monthly_budget_usd is not None:
        key.monthly_budget_usd = body.monthly_budget_usd
    if body.cache_enabled is not None:
        key.cache_enabled = body.cache_enabled
    await session.commit()
    await session.refresh(key)
    return KeyOut.model_validate(key)


@router.post("/{key_id}/revoke", response_model=KeyOut)
async def revoke_key(
    key_id: uuid.UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> KeyOut:
    key = await _owned_key(key_id, user, session)
    key.revoked = True
    await session.commit()
    await session.refresh(key)
    return KeyOut.model_validate(key)


@router.get("/{key_id}/usage", response_model=KeyUsageOut)
async def key_usage(
    key_id: uuid.UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis: Annotated[Redis, Depends(redis_dep)],
) -> KeyUsageOut:
    key = await _owned_key(key_id, user, session)
    spent = await get_spent(redis, key.id)
    return KeyUsageOut(
        key_id=key.id,
        spent_usd=round(spent, 6),
        monthly_budget_usd=key.monthly_budget_usd,
        remaining_usd=round(max(0.0, key.monthly_budget_usd - spent), 6),
    )
