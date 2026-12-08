"""Auth dependencies for JWT users and gateway API keys."""
from __future__ import annotations

import uuid
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import ApiKey, User
from app.security import decode_access_token, hash_api_key

bearer_scheme = HTTPBearer(auto_error=False)


def _unauthorized(message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=message,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> User:
    if credentials is None or not credentials.credentials:
        raise _unauthorized("Missing bearer token")
    try:
        payload = decode_access_token(credentials.credentials)
        user_id = uuid.UUID(str(payload.get("sub")))
    except (jwt.InvalidTokenError, ValueError, TypeError) as exc:
        raise _unauthorized("Invalid or expired token") from exc

    user = await session.get(User, user_id)
    if user is None:
        raise _unauthorized("User not found")
    return user


async def get_api_key(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ApiKey:
    header = request.headers.get("authorization", "")
    raw = header[7:].strip() if header.lower().startswith("bearer ") else ""
    if not raw:
        raw = request.headers.get("x-api-key", "").strip()
    if not raw or not raw.startswith("llmg_"):
        raise _unauthorized("Missing or malformed API key")

    result = await session.execute(select(ApiKey).where(ApiKey.key_hash == hash_api_key(raw)))
    key = result.scalar_one_or_none()
    if key is None or key.revoked:
        raise _unauthorized("Invalid or revoked API key")
    return key
