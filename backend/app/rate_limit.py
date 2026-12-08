"""Per-key token bucket implemented atomically in Redis via Lua."""
from __future__ import annotations

import math
import time
from dataclasses import dataclass

from redis.asyncio import Redis

# KEYS[1] bucket key, ARGV: now, capacity, refill_per_second, cost
_TOKEN_BUCKET_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local capacity = tonumber(ARGV[2])
local refill = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])

local state = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(state[1])
local ts = tonumber(state[2])
if tokens == nil or ts == nil then
  tokens = capacity
  ts = now
end

local elapsed = now - ts
if elapsed < 0 then elapsed = 0 end
tokens = math.min(capacity, tokens + elapsed * refill)

local allowed = 0
local retry_after = 0
if tokens >= cost then
  allowed = 1
  tokens = tokens - cost
else
  if refill > 0 then
    retry_after = (cost - tokens) / refill
  else
    retry_after = 3600
  end
end

redis.call('HSET', key, 'tokens', tokens, 'ts', now)
local ttl = 3600
if refill > 0 then
  ttl = math.ceil(capacity / refill) + 1
end
redis.call('EXPIRE', key, ttl)
return {allowed, tostring(tokens), tostring(retry_after)}
"""


@dataclass(slots=True)
class RateLimitResult:
    allowed: bool
    remaining: float
    retry_after: float
    capacity: int

    @property
    def reset_seconds(self) -> int:
        return max(0, math.ceil(self.retry_after))


async def check_rate_limit(
    redis: Redis,
    identity: str,
    capacity: int,
    refill_per_second: float,
    cost: int = 1,
    now: float | None = None,
) -> RateLimitResult:
    timestamp = now if now is not None else time.time()
    raw = await redis.eval(
        _TOKEN_BUCKET_LUA,
        1,
        f"ratelimit:{identity}",
        timestamp,
        capacity,
        refill_per_second,
        cost,
    )
    allowed = bool(int(raw[0]))
    remaining = float(raw[1])
    retry_after = float(raw[2])
    return RateLimitResult(
        allowed=allowed,
        remaining=max(0.0, remaining),
        retry_after=max(0.0, retry_after),
        capacity=capacity,
    )
