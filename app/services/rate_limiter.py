"""
Redis sliding-window rate limiter with burst allowance.

Normal window : requests_per_minute over 60 seconds
Burst window  : burst_multiplier * requests_per_minute over burst_window_seconds
A request is allowed only when BOTH windows permit it.
"""
import time
import redis.asyncio as aioredis
from app.config import settings, TIER_RATE_LIMITS
from app.schemas import RateLimitState


_redis_client: aioredis.Redis | None = None


async def get_redis() -> aioredis.Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = aioredis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
        )
    return _redis_client


# Lua script: sliding-window counter using a sorted-set keyed by (key_id, window)
# KEYS[1] = redis key name
# ARGV[1] = now (float seconds * 1000 as string)
# ARGV[2] = window size in milliseconds
# ARGV[3] = limit
# Returns {current_count, oldest_timestamp_ms_or_0}
_SLIDING_WINDOW_SCRIPT = """
local key    = KEYS[1]
local now    = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit  = tonumber(ARGV[3])
local cutoff = now - window

redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)

if count < limit then
    redis.call('ZADD', key, now, now .. '-' .. math.random(1,1000000))
    redis.call('PEXPIRE', key, window)
    return {count + 1, 0}
else
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local oldest_score = oldest[2] and tonumber(oldest[2]) or now
    return {count, oldest_score}
end
"""


async def check_rate_limit(
    key_id: str,
    tier: str,
) -> tuple[bool, RateLimitState]:
    """
    Return (allowed, RateLimitState).
    Uses two sliding windows: 1-minute normal + burst window.
    """
    redis = await get_redis()
    now_ms = int(time.time() * 1000)

    rpm = TIER_RATE_LIMITS.get(tier, TIER_RATE_LIMITS["free"])
    burst_limit = rpm * settings.burst_multiplier
    minute_window_ms = 60_000
    burst_window_ms = settings.burst_window_seconds * 1000

    minute_key = f"rl:{key_id}:1m"
    burst_key = f"rl:{key_id}:burst"

    # Evaluate both windows via a pipeline
    pipe = redis.pipeline(transaction=False)
    pipe.eval(_SLIDING_WINDOW_SCRIPT, 1, minute_key, now_ms, minute_window_ms, rpm)
    pipe.eval(_SLIDING_WINDOW_SCRIPT, 1, burst_key, now_ms, burst_window_ms, burst_limit)
    results = await pipe.execute()

    minute_count, minute_oldest = results[0]
    burst_count, burst_oldest = results[1]

    # If either window is over limit the script returns count >= limit
    minute_ok = int(minute_count) <= rpm
    burst_ok = int(burst_count) <= burst_limit

    allowed = minute_ok and burst_ok

    # Compute reset timestamp (when the oldest entry exits the 1m window)
    if minute_oldest and int(minute_oldest) > 0:
        reset_at = int((int(minute_oldest) + minute_window_ms) / 1000)
    else:
        reset_at = int(time.time()) + 60

    retry_after = max(0, reset_at - int(time.time())) if not allowed else None

    state = RateLimitState(
        limit=rpm,
        remaining=max(0, rpm - int(minute_count)),
        reset_at=reset_at,
        retry_after=retry_after,
    )

    if not allowed:
        # Roll back the counter increments we just made
        await _rollback_increment(redis, minute_key, burst_key, now_ms)

    return allowed, state


async def _rollback_increment(
    redis: aioredis.Redis, minute_key: str, burst_key: str, now_ms: int
) -> None:
    """Remove the member we just added when a request is rejected."""
    # Members are scored at now_ms; remove any with exactly that score
    pipe = redis.pipeline(transaction=False)
    pipe.zremrangebyscore(minute_key, now_ms, now_ms)
    pipe.zremrangebyscore(burst_key, now_ms, now_ms)
    await pipe.execute()


async def get_current_usage(key_id: str) -> int:
    """Return the current 1-minute request count for a key."""
    redis = await get_redis()
    now_ms = int(time.time() * 1000)
    cutoff = now_ms - 60_000
    minute_key = f"rl:{key_id}:1m"
    await redis.zremrangebyscore(minute_key, "-inf", cutoff)
    return await redis.zcard(minute_key)
