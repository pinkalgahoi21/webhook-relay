"""
Integration tests for POST /events rate limiting.

These tests go through the full FastAPI TestClient stack to verify the
HTTP 429 response, headers, and that normal requests are still served.

The `fake_redis` fixture from conftest.py is automatically active
(because `client` depends on it), so no real Redis is needed.
"""

import socket

import pytest
import app.redis_client as redis_client_module


@pytest.fixture(autouse=True)
def mock_dns_public(monkeypatch):
    """Prevent SSRF DNS checks from failing in a test environment."""
    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


@pytest.fixture()
def tenant(client, create_account):
    """Create a test tenant with an API key."""
    acc = create_account("ratelimit_user@example.com")
    resp = client.post("/api-keys", headers=acc["headers"], json={"name": "test-key"})
    assert resp.status_code == 201
    data = resp.json()
    return {"jwt_headers": acc["headers"], "raw_key": data["key"], "key_id": data["id"]}


def _ingest(client, raw_key, idempotency_key):
    return client.post(
        "/events",
        headers={"X-API-Key": raw_key, "Idempotency-Key": idempotency_key},
        json={"type": "test.event", "payload": {}},
    )


class TestRateLimitHTTP:
    def test_requests_within_limit_succeed(self, client, tenant, fake_redis, monkeypatch):
        """
        With a limit of 5, the first 5 requests should return 202/200.
        """
        from app.services import rate_limiter
        monkeypatch.setattr(rate_limiter, "_LUA_FIXED_WINDOW", rate_limiter._LUA_FIXED_WINDOW)

        # Override fake_redis with a limit of 5
        from app.services.rate_limiter import check_rate_limit as orig_check

        call_count = [0]

        def limited_check(r, identifier=None, api_key_prefix=None, limit=None, window_seconds=None, fail_open=True):
            call_count[0] += 1
            return orig_check(r, identifier=identifier or api_key_prefix, limit=5, window_seconds=60)

        from unittest.mock import patch
        with patch("app.routers.events.check_rate_limit", limited_check):
            for i in range(5):
                r = _ingest(client, tenant["raw_key"], f"rl-ok-{i}")
                assert r.status_code in (200, 202), f"Request {i+1} failed: {r.text}"

    def test_429_on_limit_exceeded(self, client, tenant):
        """
        Manually set the Redis counter above the configured limit using key ID
        and verify the endpoint returns 429 with a Retry-After header.
        """
        from app.config import settings

        # Saturate the rate limit bucket directly in fake_redis using key ID
        r = redis_client_module._client
        key_id = tenant["key_id"]
        import time
        window_start = int(time.time()) // settings.rate_limit_window_seconds
        bucket_key = f"rl:{key_id}:{window_start}"

        # Set counter to limit+1 (already over budget)
        r.set(bucket_key, settings.rate_limit_requests + 1, ex=settings.rate_limit_window_seconds)

        resp = _ingest(client, tenant["raw_key"], "rl-over-limit")
        assert resp.status_code == 429
        assert "Retry-After" in resp.headers
        assert "Rate limit exceeded" in resp.json()["detail"]

    def test_different_keys_independent_budgets(self, client, create_account, fake_redis):
        """Two different API keys have completely independent rate limit buckets."""
        acc_a = create_account("rl_tenant_a@example.com")
        acc_b = create_account("rl_tenant_b@example.com")

        res_a = client.post("/api-keys", headers=acc_a["headers"], json={"name": "k_a"}).json()
        res_b = client.post("/api-keys", headers=acc_b["headers"], json={"name": "k_b"}).json()

        key_a, id_a = res_a["key"], res_a["id"]
        key_b = res_b["key"]

        import time
        from app.config import settings
        window_start = int(time.time()) // settings.rate_limit_window_seconds

        # Exhaust key_a's budget
        r = redis_client_module._client
        bucket_a = f"rl:{id_a}:{window_start}"
        r.set(bucket_a, settings.rate_limit_requests + 1, ex=60)

        # key_a should be 429
        resp_a = _ingest(client, key_a, "rl-tenant-a-test")
        assert resp_a.status_code == 429

        # key_b should still work
        resp_b = _ingest(client, key_b, "rl-tenant-b-test")
        assert resp_b.status_code in (200, 202)

    def test_invalid_api_key_rejected_before_rate_limiter(self, client, fake_redis):
        """
        An invalid API key returns HTTP 401 Unauthorized immediately.
        The rate limiter in Redis is never invoked or incremented.
        """
        r = redis_client_module._client
        assert len(r.keys("rl:*")) == 0

        resp = _ingest(client, "whr_live_invalidkey1234567890", "idemp-invalid")
        assert resp.status_code == 401

        # Redis rate limit bucket was never written
        assert len(r.keys("rl:*")) == 0
