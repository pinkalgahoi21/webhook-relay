"""
Milestone 6 — Retries, Exponential Backoff + Jitter, Dead State, and Replay Tests.

Tests:
1. backoff_exponential_growth_and_cap: Delays double exponentially and respect the ceiling.
2. backoff_full_jitter_bounds: Delay is uniformly distributed in [0, sleep_cap].
3. retry_eligibility_decision: should_retry returns True until max_attempts reached.
4. transition_to_dead_state: When max attempts exhausted, delivery moves to 'dead'.
5. replay_dead_delivery: POST /deliveries/{id}/replay resets dead delivery to pending with attempt_count=0.
6. replay_non_dead_rejected: Replaying pending or succeeded delivery returns 400.
7. deliveries_tenant_isolation: Account B cannot view or replay Account A's delivery (404).
8. list_deliveries_filtering: GET /deliveries filters by status.
"""

import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.delivery import Delivery
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.security.encryption import encrypt_secret
from app.services.delivery import DeliveryResult, record_delivery_attempt
from app.services.retry import (
    compute_backoff_delay,
    compute_next_attempt_time,
    should_retry,
)


# ── 1. Exponential Backoff & Jitter Unit Tests ────────────────────────────

def test_backoff_exponential_growth_with_deterministic_rng():
    """With RNG returning upper bound, verify 10, 20, 40, 80, 160 exponential curve."""
    # Deterministic max-delay generator
    max_rng = lambda low, high: high

    d1 = compute_backoff_delay(attempt=1, base_delay=10.0, max_delay=3600.0, rng=max_rng)
    d2 = compute_backoff_delay(attempt=2, base_delay=10.0, max_delay=3600.0, rng=max_rng)
    d3 = compute_backoff_delay(attempt=3, base_delay=10.0, max_delay=3600.0, rng=max_rng)
    d4 = compute_backoff_delay(attempt=4, base_delay=10.0, max_delay=3600.0, rng=max_rng)

    assert d1 == 10.0
    assert d2 == 20.0
    assert d3 == 40.0
    assert d4 == 80.0


def test_backoff_respects_max_cap():
    max_rng = lambda low, high: high
    # attempt 15: 10 * 2^14 = 163,840s, capped at 3600s
    d_huge = compute_backoff_delay(attempt=15, base_delay=10.0, max_delay=3600.0, rng=max_rng)
    assert d_huge == 3600.0


def test_backoff_full_jitter_bounds():
    """Verify generated delay is within [0, cap]."""
    for _ in range(50):
        delay = compute_backoff_delay(attempt=3, base_delay=10.0, max_delay=3600.0)
        assert 0.0 <= delay <= 40.0


def test_compute_next_attempt_time_with_fake_clock():
    frozen_now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    mock_rng = lambda low, high: 25.0

    next_time = compute_next_attempt_time(attempt=2, now=frozen_now, rng=mock_rng)
    assert next_time == frozen_now + timedelta(seconds=25.0)


def test_should_retry_limit():
    max_limit = 5
    assert should_retry(attempt=1, max_attempts=max_limit) is True
    assert should_retry(attempt=4, max_attempts=max_limit) is True
    # At attempt 5, max attempts reached -> False
    assert should_retry(attempt=5, max_attempts=max_limit) is False
    assert should_retry(attempt=6, max_attempts=max_limit) is False


# ── 2. Dead State & Replay Integration Tests ──────────────────────────────

def test_transition_to_dead_state(db_session: Session, create_account):
    acc = create_account("dead_state_user@example.com")
    acc_id = uuid.UUID(acc["id"])

    ep = Endpoint(
        account_id=acc_id,
        url="https://dead.example.com/webhook",
        secret_encrypted=encrypt_secret("whsec_123"),
        event_types=[],
        status="active",
    )
    db_session.add(ep)
    db_session.flush()

    evt = Event(
        account_id=acc_id,
        type="test.dead",
        payload={},
        idempotency_key="dead-evt-01",
    )
    db_session.add(evt)
    db_session.flush()

    delivery = Delivery(
        account_id=acc_id,
        event_id=evt.id,
        endpoint_id=ep.id,
        status="in_flight",
        claim_token=uuid.uuid4(),
        lease_until=datetime.now(timezone.utc) + timedelta(minutes=1),
        attempt_count=5,  # Max attempts
    )
    db_session.add(delivery)
    db_session.commit()

    # Attempt 5 fails and retry budget is exhausted -> next_attempt_at is None
    failed_result = DeliveryResult(
        claim_token=delivery.claim_token,
        delivery_id=delivery.id,
        attempt_no=5,
        started_at=datetime.now(timezone.utc),
        duration_ms=100,
        response_status=500,
        error="HTTP 500: Server Dead",
        is_success=False,
    )
    record_delivery_attempt(db_session, failed_result, next_attempt_at=None)

    db_session.refresh(delivery)
    assert delivery.status == "dead"
    assert delivery.lease_until is None
    assert delivery.last_error == "HTTP 500: Server Dead"


def test_replay_dead_delivery(client: TestClient, create_account, db_session: Session):
    acc = create_account("replay_user@example.com")
    acc_id = uuid.UUID(acc["id"])

    ep = Endpoint(
        account_id=acc_id,
        url="https://replay.example.com/webhook",
        secret_encrypted=encrypt_secret("whsec_123"),
        event_types=[],
        status="active",
    )
    db_session.add(ep)
    db_session.flush()

    evt = Event(
        account_id=acc_id,
        type="order.failed",
        payload={"order": 1},
        idempotency_key="replay-evt-01",
    )
    db_session.add(evt)
    db_session.flush()

    delivery = Delivery(
        account_id=acc_id,
        event_id=evt.id,
        endpoint_id=ep.id,
        status="dead",
        attempt_count=5,
        last_error="HTTP 503",
    )
    db_session.add(delivery)
    db_session.commit()

    # Replay via POST /deliveries/{id}/replay
    replay_resp = client.post(f"/deliveries/{delivery.id}/replay", headers=acc["headers"])
    assert replay_resp.status_code == 200, replay_resp.text
    body = replay_resp.json()
    assert body["id"] == str(delivery.id)
    assert body["status"] == "pending"
    assert body["attempt_count"] == 0
    assert body["last_error"] is None

    # In DB, delivery is back in pending and ready for worker claim
    db_session.refresh(delivery)
    assert delivery.status == "pending"
    assert delivery.attempt_count == 0
    assert delivery.lease_until is None


def test_replay_non_dead_delivery_rejected(client: TestClient, create_account, db_session: Session):
    acc = create_account("replay_err_user@example.com")
    acc_id = uuid.UUID(acc["id"])

    ep = Endpoint(
        account_id=acc_id,
        url="https://pending.example.com/webhook",
        secret_encrypted=encrypt_secret("whsec_123"),
        event_types=[],
        status="active",
    )
    db_session.add(ep)
    db_session.flush()

    evt = Event(account_id=acc_id, type="test", payload={}, idempotency_key="k1")
    db_session.add(evt)
    db_session.flush()

    # Delivery in pending status
    delivery = Delivery(account_id=acc_id, event_id=evt.id, endpoint_id=ep.id, status="pending")
    db_session.add(delivery)
    db_session.commit()

    # Attempt to replay a pending delivery -> 400 Bad Request
    resp = client.post(f"/deliveries/{delivery.id}/replay", headers=acc["headers"])
    assert resp.status_code == 400
    assert "Only dead deliveries can be replayed" in resp.json()["detail"]


def test_delivery_tenant_isolation(client: TestClient, create_account, db_session: Session):
    tenant_a = create_account("tenant_a_deliv@example.com")
    tenant_b = create_account("tenant_b_deliv@example.com")
    a_id = uuid.UUID(tenant_a["id"])

    ep = Endpoint(
        account_id=a_id,
        url="https://tenant-a.com/hook",
        secret_encrypted=encrypt_secret("whsec_123"),
        event_types=[],
        status="active",
    )
    db_session.add(ep)
    db_session.flush()

    evt = Event(account_id=a_id, type="test.iso", payload={}, idempotency_key="iso-d-01")
    db_session.add(evt)
    db_session.flush()

    delivery_a = Delivery(account_id=a_id, event_id=evt.id, endpoint_id=ep.id, status="dead")
    db_session.add(delivery_a)
    db_session.commit()

    # Tenant B tries to replay Tenant A's dead delivery -> 404
    resp = client.post(f"/deliveries/{delivery_a.id}/replay", headers=tenant_b["headers"])
    assert resp.status_code == 404

    # Tenant B tries to query Tenant A's delivery attempts -> 404
    attempts_resp = client.get(f"/deliveries/{delivery_a.id}/attempts", headers=tenant_b["headers"])
    assert attempts_resp.status_code == 404

    # Tenant B list deliveries -> empty
    list_b = client.get("/deliveries", headers=tenant_b["headers"]).json()
    assert len(list_b) == 0


def test_list_deliveries_filtering(client: TestClient, create_account, db_session: Session):
    acc = create_account("filter_deliv_user@example.com")
    acc_id = uuid.UUID(acc["id"])

    ep = Endpoint(
        account_id=acc_id,
        url="https://filter.example.com/hook",
        secret_encrypted=encrypt_secret("whsec_123"),
        event_types=[],
        status="active",
    )
    db_session.add(ep)
    db_session.flush()

    evt1 = Event(account_id=acc_id, type="test.filter", payload={}, idempotency_key="filt-01")
    evt2 = Event(account_id=acc_id, type="test.filter", payload={}, idempotency_key="filt-02")
    evt3 = Event(account_id=acc_id, type="test.filter", payload={}, idempotency_key="filt-03")
    db_session.add_all([evt1, evt2, evt3])
    db_session.flush()

    d1 = Delivery(account_id=acc_id, event_id=evt1.id, endpoint_id=ep.id, status="pending")
    d2 = Delivery(account_id=acc_id, event_id=evt2.id, endpoint_id=ep.id, status="succeeded")
    d3 = Delivery(account_id=acc_id, event_id=evt3.id, endpoint_id=ep.id, status="dead")
    db_session.add_all([d1, d2, d3])
    db_session.commit()

    # Filter status=dead
    dead_resp = client.get("/deliveries?status=dead", headers=acc["headers"]).json()
    assert len(dead_resp) == 1
    assert dead_resp[0]["id"] == str(d3.id)

    # Filter status=succeeded
    succ_resp = client.get("/deliveries?status=succeeded", headers=acc["headers"]).json()
    assert len(succ_resp) == 1
    assert succ_resp[0]["id"] == str(d2.id)

    # All
    all_resp = client.get("/deliveries", headers=acc["headers"]).json()
    assert len(all_resp) == 3
