"""
Tests for the fixed-window rate limiter.

Uses fakeredis.FakeRedis as a drop-in replacement for a real Redis server.
fakeredis supports the EVAL command and Lua execution, so we can test the
Lua script that makes INCR + EXPIRE atomic without running a real Redis.

Design choices tested:
1. Requests within the budget are accepted.
2. The (limit+1)th request raises RateLimitExceeded.
3. Different key prefixes have independent buckets (tenant isolation).
4. A new time window resets the counter (TTL-based expiry simulated by
   using a different window_start key).
"""

import time

import fakeredis
import pytest

from app.services.rate_limiter import RateLimitExceeded, check_rate_limit


@pytest.fixture()
def r() -> fakeredis.FakeRedis:
    """In-process fake Redis. Isolated per test (server= creates a fresh instance)."""
    return fakeredis.FakeRedis(decode_responses=True)


class TestRateLimiter:
    def test_first_request_allowed(self, r):
        """Count starts at 1 for the first request in a window."""
        count = check_rate_limit(r, api_key_prefix="abc12345", limit=5, window_seconds=60)
        assert count == 1

    def test_requests_within_budget_allowed(self, r):
        """Requests up to the limit are all accepted."""
        for expected in range(1, 6):  # 1..5
            count = check_rate_limit(r, api_key_prefix="abc12345", limit=5, window_seconds=60)
            assert count == expected

    def test_request_at_limit_allowed(self, r):
        """The exact limit-th request is still allowed."""
        for _ in range(4):
            check_rate_limit(r, api_key_prefix="abc12345", limit=5, window_seconds=60)
        # 5th request should succeed
        count = check_rate_limit(r, api_key_prefix="abc12345", limit=5, window_seconds=60)
        assert count == 5

    def test_exceeds_limit_raises(self, r):
        """The (limit+1)th request raises RateLimitExceeded."""
        for _ in range(5):
            check_rate_limit(r, api_key_prefix="abc12345", limit=5, window_seconds=60)

        with pytest.raises(RateLimitExceeded) as exc_info:
            check_rate_limit(r, api_key_prefix="abc12345", limit=5, window_seconds=60)

        exc = exc_info.value
        assert exc.limit == 5
        assert exc.count == 6
        assert exc.window == 60

    def test_different_prefixes_independent(self, r):
        """Two different API key prefixes have independent counters."""
        # Exhaust budget for prefix A
        for _ in range(3):
            check_rate_limit(r, api_key_prefix="aaaa0001", limit=3, window_seconds=60)

        # Prefix B should still have a clean slate
        count = check_rate_limit(r, api_key_prefix="bbbb0002", limit=3, window_seconds=60)
        assert count == 1

        # Prefix A should now be over limit
        with pytest.raises(RateLimitExceeded):
            check_rate_limit(r, api_key_prefix="aaaa0001", limit=3, window_seconds=60)

    def test_new_window_resets_counter(self, r, monkeypatch):
        """
        Counter resets when a new time window begins.

        We monkeypatch time.time() to simulate crossing the window boundary.
        """
        # Window 1: exhaust budget
        monkeypatch.setattr(time, "time", lambda: 1000.0)
        for _ in range(3):
            check_rate_limit(r, api_key_prefix="abc12345", limit=3, window_seconds=60)

        # Next window (1060 seconds later): counter resets
        monkeypatch.setattr(time, "time", lambda: 1060.0)
        count = check_rate_limit(r, api_key_prefix="abc12345", limit=3, window_seconds=60)
        assert count == 1

    def test_limit_one_allows_first_rejects_second(self, r):
        """Edge case: limit=1 allows exactly one request per window."""
        count = check_rate_limit(r, api_key_prefix="abc12345", limit=1, window_seconds=60)
        assert count == 1

        with pytest.raises(RateLimitExceeded):
            check_rate_limit(r, api_key_prefix="abc12345", limit=1, window_seconds=60)

    def test_rate_limit_exceeded_str(self, r):
        """RateLimitExceeded has a meaningful string representation."""
        for _ in range(2):
            check_rate_limit(r, api_key_prefix="abc12345", limit=2, window_seconds=30)
        with pytest.raises(RateLimitExceeded) as exc_info:
            check_rate_limit(r, api_key_prefix="abc12345", limit=2, window_seconds=30)
        assert "Rate limit exceeded" in str(exc_info.value)
