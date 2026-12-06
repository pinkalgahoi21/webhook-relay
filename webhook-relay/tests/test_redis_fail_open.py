"""
Tests verifying fail-open behavior when Redis is unreachable.

Design requirement:
PostgreSQL is the authoritative source of truth. Redis is an ephemeral caching,
rate limiting, and circuit breaking layer.
If Redis experiences an outage, network partition, or connection error:
1. Ingestion (`POST /events`) MUST NOT fail with 500 — it must fail open and accept the event (HTTP 202).
2. Outbound delivery (`dispatch_single_delivery`) MUST NOT fail — it must fail open and deliver the webhook.
"""

from unittest.mock import MagicMock
import pytest
import redis

from app.services.delivery import ClaimedDelivery, dispatch_single_delivery
import app.redis_client as redis_client_module


def test_ingest_event_succeeds_when_redis_unreachable(client, create_account, monkeypatch):
    """
    When Redis is down (ConnectionError), POST /events logs a warning and
    accepts the event (HTTP 202) instead of raising HTTP 500 or 429.
    """
    acc = create_account("redis_fail_open@example.com")
    key_resp = client.post("/api-keys", headers=acc["headers"], json={"name": "fail-open-key"}).json()
    raw_key = key_resp["key"]

    # Mock Redis client to raise ConnectionError on eval
    broken_redis = MagicMock()
    broken_redis.eval.side_effect = redis.ConnectionError("Could not connect to Redis at localhost:6379")
    monkeypatch.setattr(redis_client_module, "_client", broken_redis)

    resp = client.post(
        "/events",
        headers={"X-API-Key": raw_key, "Idempotency-Key": "idemp-fail-open-1"},
        json={"type": "order.completed", "payload": {"id": 123}},
    )
    assert resp.status_code == 202
    data = resp.json()
    assert data["type"] == "order.completed"
    assert "id" in data


@pytest.mark.asyncio
async def test_dispatch_delivery_succeeds_when_redis_unreachable(httpx_mock, monkeypatch):
    """
    When Redis is down (ConnectionError), dispatch_single_delivery fails open
    (treats circuit as closed) and dispatches the HTTP request normally.
    """
    import uuid
    import socket
    from app.security.encryption import encrypt_secret

    endpoint_id = uuid.uuid4()
    delivery_id = uuid.uuid4()
    event_id = uuid.uuid4()

    url = "https://mock.example.com/webhook"
    # Mock DNS resolution to public IP so SSRF check passes
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))])

    httpx_mock.add_response(url=url, method="POST", status_code=200, text="OK")

    claimed = ClaimedDelivery(
        claim_token=uuid.uuid4(),
        id=delivery_id,
        event_id=event_id,
        endpoint_id=endpoint_id,
        url=url,
        secret_encrypted=encrypt_secret("test-signing-secret"),
        event_type="payment.succeeded",
        payload={"amount": 9900},
        attempt_count=1,
    )

    # Broken Redis client raising ConnectionError
    broken_redis = MagicMock()
    broken_redis.eval.side_effect = redis.ConnectionError("Redis cluster unavailable")
    broken_redis.pipeline.side_effect = redis.ConnectionError("Redis cluster unavailable")

    import httpx
    async with httpx.AsyncClient() as http_client:
        result = await dispatch_single_delivery(
            client=http_client,
            delivery=claimed,
            allow_http_for_dev=False,
            redis_client=broken_redis,
        )

    # Delivery should succeed despite Redis outage
    assert result.is_success is True
    assert result.response_status == 200
    assert result.is_circuit_open is False
