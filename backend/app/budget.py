"""Monthly per-key budget accounting with atomic Redis reservation."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from redis.asyncio import Redis

_BUDGET_TTL_SECONDS = 40 * 24 * 3600

# KEYS[1] monthly spend key; ARGV: cap, estimate, ttl
_RESERVE_LUA = """
local spent = tonumber(redis.call('GET', KEYS[1]) or '0')
local cap = tonumber(ARGV[1])
local estimate = tonumber(ARGV[2])
local ttl = tonumber(ARGV[3])
if spent + estimate > cap then
  return {0, tostring(spent)}
end
local new_spent = redis.call('INCRBYFLOAT', KEYS[1], estimate)
redis.call('EXPIRE', KEYS[1], ttl)
return {1, tostring(new_spent)}
"""

# KEYS[1] monthly spend key; ARGV: delta, ttl
_RECONCILE_LUA = """
local spent = tonumber(redis.call('GET', KEYS[1]) or '0')
local delta = tonumber(ARGV[1])
local new_spent = spent + delta
if new_spent < 0 then new_spent = 0 end
redis.call('SET', KEYS[1], new_spent, 'EX', tonumber(ARGV[2]))
return tostring(new_spent)
"""


@dataclass(slots=True)
class BudgetDecision:
    allowed: bool
    spent: float
    cap: float

    @property
    def remaining(self) -> float:
        return max(0.0, self.cap - self.spent)


def budget_key(key_id: uuid.UUID | str) -> str:
    month = datetime.now(UTC).strftime("%Y-%m")
    return f"budget:{key_id}:{month}"


async def reserve_budget(
    redis: Redis,
    key_id: uuid.UUID | str,
    cap_usd: float,
    estimate_usd: float,
) -> BudgetDecision:
    raw = await redis.eval(
        _RESERVE_LUA,
        1,
        budget_key(key_id),
        cap_usd,
        max(0.0, estimate_usd),
        _BUDGET_TTL_SECONDS,
    )
    return BudgetDecision(
        allowed=bool(int(raw[0])),
        spent=float(raw[1]),
        cap=cap_usd,
    )


async def reconcile_budget(
    redis: Redis,
    key_id: uuid.UUID | str,
    delta_usd: float,
) -> float:
    raw = await redis.eval(
        _RECONCILE_LUA,
        1,
        budget_key(key_id),
        delta_usd,
        _BUDGET_TTL_SECONDS,
    )
    return float(raw)


async def get_spent(redis: Redis, key_id: uuid.UUID | str) -> float:
    value = await redis.get(budget_key(key_id))
    if value is None:
        return 0.0
    if isinstance(value, bytes):
        value = value.decode()
    return float(value)
