"""Pydantic request/response schemas for the public API."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class SignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class KeyCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    monthly_budget_usd: float | None = Field(default=None, ge=0)
    cache_enabled: bool = True


class KeyUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    monthly_budget_usd: float | None = Field(default=None, ge=0)
    cache_enabled: bool | None = None


class KeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    prefix: str
    cache_enabled: bool
    monthly_budget_usd: float
    revoked: bool
    created_at: datetime
    last_used_at: datetime | None
    key: str | None = None


class KeyUsageOut(BaseModel):
    key_id: uuid.UUID
    spent_usd: float
    monthly_budget_usd: float
    remaining_usd: float


class ChatMessageIn(BaseModel):
    role: str
    content: str | list[dict[str, Any]]

    @field_validator("content")
    @classmethod
    def _flatten_content(cls, value: str | list[dict[str, Any]]) -> str:
        if isinstance(value, str):
            return value
        parts: list[str] = []
        for block in value:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "\n".join(parts)


class ChatCompletionRequest(BaseModel):
    model: str = Field(min_length=1, max_length=160)
    messages: list[ChatMessageIn] = Field(min_length=1)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=32000)
    top_p: float | None = Field(default=None, ge=0, le=1)
    stop: str | list[str] | None = None
    stream: bool = False
    user: str | None = None
    presence_penalty: float | None = None
    frequency_penalty: float | None = None


class SeriesPoint(BaseModel):
    minute: str
    requests: int
    errors: int
    cache_hits: int
    p50: float
    p95: float
    cost: float


class CostBucket(BaseModel):
    name: str
    requests: int
    cost: float
    tokens: int


class RecentLogOut(BaseModel):
    id: uuid.UUID
    request_id: str
    model: str
    provider: str
    status: int
    cache_hit: bool
    stream: bool
    latency_ms: float
    gateway_overhead_ms: float
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    error: str | None
    created_at: datetime


class DashboardSummary(BaseModel):
    window_minutes: int
    requests: int
    requests_per_minute: float
    error_rate: float
    cache_hit_rate: float
    p50_latency_ms: float
    p95_latency_ms: float
    total_cost_usd: float
    total_tokens: int
    series: list[SeriesPoint]
    cost_by_key: list[CostBucket]
    cost_by_model: list[CostBucket]
    recent: list[RecentLogOut]
