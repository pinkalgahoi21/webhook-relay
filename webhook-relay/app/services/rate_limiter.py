"""
Fixed-window rate limiter per API key using Redis.

Algorithm
---------
Fixed-window counter:
  1. INCR  key                → atomically increment counter; if key is new,
                                Redis creates it with value 1.
  2. EXPIRE key  window_secs  → set TTL only on new keys (the window boundary).

The Redis INCR+EXPIRE pair is NOT atomic by default.  A crash between them
leaves a key with no TTL (never expires → permanent ban).  To avoid this we
use a Lua script executed with EVAL, which Redis runs atomically.

Key schema
----------
  rl:<api_key_prefix>:<window_start>

Using a timestamp-derived window start (floor(now / window)) means windows
are aligned to clock boundaries (e.g. 00:00–01:00, 01:00–02:00) rather than
rolling.  This is the classic fixed-window; it has the known "2× burst at
boundary" limitation but is simple and correct for SDE-1 interview purposes.

Alternatives considered
-----------------------
- Sliding-window (sorted sets): Exact, but O(log N) per request.
- Token bucket (Redis + Lua): Smooth bursts, more complex.
- Leaky bucket: Guarantees output rate, complex state.
We chose fixed-window for simplicity and predictable Redis storage (one key
per tenant per window, auto-expires).
"""

import logging
import time

import redis

from app.config import settings

logger = logging.getLogger("webhook_relay.ratelimit")

# Lua script: INCR key, set EXPIRE only when the key is brand new.
# KEYS[1]  = rate limit key
# ARGV[1]  = window size in seconds
# Returns the current count after the increment.
_LUA_FIXED_WINDOW = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
end
return count
"""


class RateLimitExceeded(Exception):
    """Raised when the per-tenant request budget for the current window is exhausted."""

    def __init__(self, limit: int, window: int, count: int) -> None:
        self.limit = limit
        self.window = window
        self.count = count
        super().__init__(f"Rate limit exceeded: {count}/{limit} in {window}s window")


def check_rate_limit(
    r: redis.Redis,
    identifier: str | None = None,
    api_key_prefix: str | None = None,
    limit: int | None = None,
    window_seconds: int | None = None,
    fail_open: bool = True,
) -> int:
    """
    Increment the fixed-window counter for the given identifier (API key ID or prefix).

    Args:
        r:              Redis client.
        identifier:     Unique key ID (UUID or stored prefix), never full secret.
        api_key_prefix: Legacy alias for identifier.
        limit:          Maximum requests per window (default: settings value).
        window_seconds: Window size in seconds (default: settings value).
        fail_open:      If True, allows requests through if Redis is down/unreachable.

    Returns:
        int: Current request count within this window.

    Raises:
        RateLimitExceeded: If the counter exceeds `limit`.
    """
    bucket_id = identifier or api_key_prefix
    if not bucket_id:
        raise ValueError("Either identifier or api_key_prefix must be provided")

    limit = limit if limit is not None else settings.rate_limit_requests
    window = window_seconds if window_seconds is not None else settings.rate_limit_window_seconds

    # Window-aligned bucket: floor(unix_timestamp / window_seconds)
    window_start = int(time.time()) // window

    key = f"rl:{bucket_id}:{window_start}"

    try:
        count = r.eval(_LUA_FIXED_WINDOW, 1, key, window)  # type: ignore[arg-type]
    except redis.RedisError as exc:
        if fail_open:
            logger.warning("Redis error during rate limiting for '%s' (%s); failing open.", bucket_id, exc)
            return 1
        raise

    if count > limit:
        raise RateLimitExceeded(limit=limit, window=window, count=count)

    return count
