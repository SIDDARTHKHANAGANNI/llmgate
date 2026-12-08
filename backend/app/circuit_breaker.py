"""Redis-backed circuit breaker, one state machine per provider."""
from __future__ import annotations

import time
from enum import StrEnum

from redis.asyncio import Redis

from app.config import settings


class CircuitState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreaker:
    def __init__(self, redis: Redis, provider: str) -> None:
        self.redis = redis
        self.provider = provider
        self._state_key = f"cb:{provider}:state"
        self._failures_key = f"cb:{provider}:failures"
        self._opened_key = f"cb:{provider}:opened_at"
        self._probe_key = f"cb:{provider}:probe"

    async def state(self) -> CircuitState:
        raw = await self.redis.get(self._state_key)
        if raw is None:
            return CircuitState.CLOSED
        value = raw.decode() if isinstance(raw, bytes) else str(raw)
        try:
            return CircuitState(value)
        except ValueError:
            return CircuitState.CLOSED

    async def allow(self, now: float | None = None) -> bool:
        current_time = now if now is not None else time.time()
        state = await self.state()
        if state is CircuitState.CLOSED:
            return True
        if state is CircuitState.OPEN:
            opened_raw = await self.redis.get(self._opened_key)
            opened_at = float(opened_raw) if opened_raw is not None else 0.0
            if current_time - opened_at < settings.circuit_reset_seconds:
                return False
            await self.redis.set(self._state_key, CircuitState.HALF_OPEN.value)
            state = CircuitState.HALF_OPEN
        # Only one half-open probe at a time.
        acquired = await self.redis.set(
            self._probe_key,
            "1",
            nx=True,
            ex=settings.circuit_half_open_probe_seconds,
        )
        return bool(acquired)

    async def record_success(self) -> None:
        pipe = self.redis.pipeline()
        pipe.set(self._state_key, CircuitState.CLOSED.value)
        pipe.delete(self._failures_key, self._opened_key, self._probe_key)
        await pipe.execute()

    async def record_failure(self, now: float | None = None) -> None:
        current_time = now if now is not None else time.time()
        failures = await self.redis.incr(self._failures_key)
        await self.redis.expire(self._failures_key, settings.circuit_reset_seconds * 10)
        state = await self.state()
        if failures >= settings.circuit_failure_threshold or state is CircuitState.HALF_OPEN:
            pipe = self.redis.pipeline()
            pipe.set(self._state_key, CircuitState.OPEN.value)
            pipe.set(self._opened_key, current_time)
            pipe.delete(self._probe_key)
            await pipe.execute()

    async def reset(self) -> None:
        await self.record_success()
