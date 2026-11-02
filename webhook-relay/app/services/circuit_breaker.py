"""
Per-endpoint circuit breaker backed by Redis.

States
------
  CLOSED   → Normal operation.  Every failure increments a counter.
             When the counter reaches `failure_threshold`, the breaker opens.
  OPEN     → All delivery attempts are rejected immediately (no HTTP call).
             After `open_seconds`, the breaker transitions to HALF-OPEN.
  HALF-OPEN → A limited number of probe requests are allowed through.
               * If the probe succeeds → CLOSED (counter reset).
               * If the probe fails   → OPEN again (reset timer).

Why Redis?
----------
The delivery worker runs as multiple concurrent asyncio tasks (and potentially
multiple processes).  A per-process in-memory counter would not share state:
worker A could be oblivious to failures observed by worker B.  Redis gives a
single authoritative view with sub-millisecond latency.

Redis key schema
----------------
  cb:fail:<endpoint_id>   → integer consecutive failure count  (TTL = open_seconds * 10, refreshed on each failure)
  cb:open:<endpoint_id>   → sentinel for open state           (TTL = open_seconds)
  cb:probe:<endpoint_id>  → half-open probe lock, SET NX EX   (TTL = probe_seconds, default 30)

The fail counter outlives the open sentinel on purpose: when cb:open expires but
cb:fail is still at or above the threshold, the breaker is HALF-OPEN.

Lua atomicity
-------------
The transition from CLOSED→OPEN must be atomic: check count, compare threshold,
write open sentinel.  We use a single Lua script for this so no other worker
can interleave a success reset between the check and the write.

References
----------
- Michael Nygard, "Release It!" – Chapter 5 (Circuit Breaker pattern)
- Martin Fowler: https://martinfowler.com/bliki/CircuitBreaker.html
"""

import logging
import uuid

import redis

from app.config import settings

logger = logging.getLogger("webhook_relay.breaker")

# ──────────────────────────────────────────────────────────────────────────────
# Key helpers
# ──────────────────────────────────────────────────────────────────────────────

def _fail_key(endpoint_id: uuid.UUID) -> str:
    return f"cb:fail:{endpoint_id}"


def _open_key(endpoint_id: uuid.UUID) -> str:
    return f"cb:open:{endpoint_id}"


def _probe_key(endpoint_id: uuid.UUID) -> str:
    return f"cb:probe:{endpoint_id}"


# Alias for backward compatibility with existing tests
_hopen_key = _probe_key


# ──────────────────────────────────────────────────────────────────────────────
# State query
# ──────────────────────────────────────────────────────────────────────────────

class CircuitOpen(Exception):
    """Raised when the circuit breaker is open and blocks the delivery attempt."""

    def __init__(self, endpoint_id: uuid.UUID) -> None:
        self.endpoint_id = endpoint_id
        super().__init__(f"Circuit breaker OPEN for endpoint {endpoint_id}")


def get_breaker_state(
    r: redis.Redis,
    endpoint_id: uuid.UUID,
    failure_threshold: int | None = None,
) -> str:
    """
    Return current breaker state: 'closed', 'open', or 'half_open'.

    Fails open (returns 'closed') if Redis is unreachable.
    """
    try:
        if r.exists(_open_key(endpoint_id)):
            return "open"
        threshold = failure_threshold if failure_threshold is not None else settings.breaker_failure_threshold
        fail_count = r.get(_fail_key(endpoint_id))
        if fail_count and int(fail_count) >= threshold:
            return "half_open"
        return "closed"
    except redis.RedisError as exc:
        logger.warning("Redis error getting breaker state for %s (%s); defaulting to closed.", endpoint_id, exc)
        return "closed"


# ──────────────────────────────────────────────────────────────────────────────
# Guard: call before dispatching
# ──────────────────────────────────────────────────────────────────────────────

# Lua script: check open sentinel; if open, reject immediately.
# If open sentinel has expired, check if we're in HALF-OPEN (fail_key >= threshold).
# In HALF-OPEN: atomically acquire a probe lock via SET probe_key 1 EX probe_seconds NX.
# If acquired, caller may send a probe. If locked by another worker, reject (open).
# Otherwise, return "closed".
_LUA_ALLOW_REQUEST = """
local open_key      = KEYS[1]
local probe_key     = KEYS[2]
local fail_key      = KEYS[3]
local probe_seconds = tonumber(ARGV[1])
local open_seconds  = tonumber(ARGV[2])
local threshold     = tonumber(ARGV[3])

-- 1. If open sentinel exists, breaker is OPEN -> reject immediately
if redis.call('EXISTS', open_key) == 1 then
    return "open"
end

-- 2. Check if circuit was open and is now waiting for probes (HALF-OPEN)
local fail_count = tonumber(redis.call('GET', fail_key) or 0)
if fail_count < threshold then
    return "closed"
end

-- 3. In HALF-OPEN: atomically acquire a single probe slot via SET NX EX
local acquired = redis.call('SET', probe_key, '1', 'EX', probe_seconds, 'NX')
if acquired then
    return "probe"
end
return "open"
"""


def allow_request(
    r: redis.Redis,
    endpoint_id: uuid.UUID,
    failure_threshold: int | None = None,
    open_seconds: int | None = None,
    probe_seconds: int | None = None,
    half_open_max: int | None = None,  # retained for backward compatibility
    fail_open: bool = True,
) -> str:
    """
    Check whether a delivery attempt is allowed.

    Returns:
        'closed'   – send normally
        'probe'    – send as a half-open probe (lock acquired)
        'open'     – reject without sending

    If Redis is unreachable and fail_open is True, logs a warning and
    returns 'closed' to ensure deliveries are not dropped.
    """
    threshold = failure_threshold if failure_threshold is not None else settings.breaker_failure_threshold
    open_sec = open_seconds if open_seconds is not None else settings.breaker_open_seconds
    probe_sec = probe_seconds if probe_seconds is not None else 30

    try:
        state = r.eval(  # type: ignore[arg-type]
            _LUA_ALLOW_REQUEST,
            3,
            _open_key(endpoint_id),
            _probe_key(endpoint_id),
            _fail_key(endpoint_id),
            probe_sec,
            open_sec,
            threshold,
        )
        return state  # type: ignore[return-value]
    except redis.RedisError as exc:
        if fail_open:
            logger.warning("Redis error in allow_request for %s (%s); failing open.", endpoint_id, exc)
            return "closed"
        raise


# ──────────────────────────────────────────────────────────────────────────────
# Record outcomes
# ──────────────────────────────────────────────────────────────────────────────

# Lua: increment failure count, refresh TTL, and if threshold reached, write open sentinel.
_LUA_RECORD_FAILURE = """
local fail_key      = KEYS[1]
local open_key      = KEYS[2]
local probe_key     = KEYS[3]
local threshold     = tonumber(ARGV[1])
local open_seconds  = tonumber(ARGV[2])
local fail_ttl      = open_seconds * 10

local count = redis.call('INCR', fail_key)
-- Refresh fail_key TTL on every failure so it never leaks
redis.call('EXPIRE', fail_key, fail_ttl)

if count >= threshold then
    redis.call('SET', open_key, '1', 'EX', open_seconds)
    redis.call('DEL', probe_key)  -- clear any existing probe lock
end

return count
"""


def record_failure(
    r: redis.Redis,
    endpoint_id: uuid.UUID,
    failure_threshold: int | None = None,
    open_seconds: int | None = None,
    fail_open: bool = True,
) -> int:
    """
    Record a delivery failure for the given endpoint.

    Increments consecutive failure counter and refreshes TTL. If count >= threshold,
    atomically opens the circuit and resets any probe lock.
    """
    threshold = failure_threshold if failure_threshold is not None else settings.breaker_failure_threshold
    open_sec = open_seconds if open_seconds is not None else settings.breaker_open_seconds

    try:
        count = r.eval(  # type: ignore[arg-type]
            _LUA_RECORD_FAILURE,
            3,
            _fail_key(endpoint_id),
            _open_key(endpoint_id),
            _probe_key(endpoint_id),
            threshold,
            open_sec,
        )
        return int(count)
    except redis.RedisError as exc:
        if fail_open:
            logger.warning("Redis error in record_failure for %s (%s); failing open.", endpoint_id, exc)
            return 1
        raise


def record_success(r: redis.Redis, endpoint_id: uuid.UUID, fail_open: bool = True) -> None:
    """
    Record a successful delivery for the given endpoint.

    Resets all circuit breaker state (failure count, open sentinel,
    and probe lock). Called on 2xx responses (both closed and half-open).
    """
    try:
        pipe = r.pipeline(transaction=True)
        pipe.delete(_fail_key(endpoint_id))
        pipe.delete(_open_key(endpoint_id))
        pipe.delete(_probe_key(endpoint_id))
        pipe.execute()
    except redis.RedisError as exc:
        if fail_open:
            logger.warning("Redis error in record_success for %s (%s); failing open.", endpoint_id, exc)
            return
        raise