"""
Redis connection pool – shared singleton.

We use a module-level lazy singleton so the connection pool is created
once per process and reused across requests and the delivery worker.
Tests can monkey-patch `get_redis()` to return a `fakeredis.FakeRedis`
instance without touching environment variables.

redis-py's ConnectionPool is thread-safe; `.from_url` parses the URL and
creates the pool automatically.  `decode_responses=True` means every
Redis value comes back as a str (not bytes), which is what our counter
and circuit-breaker logic expects.
"""

import redis

from app.config import settings

_client: redis.Redis | None = None


def get_redis() -> redis.Redis:
    """Return the shared Redis client, creating it on first call."""
    global _client
    if _client is None:
        _client = redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
            retry_on_timeout=True,
        )
    return _client
