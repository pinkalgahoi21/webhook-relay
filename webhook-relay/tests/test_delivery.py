"""
Milestone 5 — Webhook Delivery Worker, HMAC Signing & Attempt Audit Tests.

Required tests:
1. signature_verification_with_timestamp: HMAC signature verifies with valid secret,
   fails on body modification, fails on wrong secret, fails on expired timestamp.
2. concurrent_workers_skip_locked: Two concurrent DB transactions claiming deliveries
   simultaneously NEVER claim the same delivery (SELECT ... FOR UPDATE SKIP LOCKED).
3. crashed_worker_lease_expiry: In-flight delivery whose lease expired is claimed by worker
   and attempt_count is incremented.
4. worker_dispatches_with_hmac_and_headers: Delivery sends X-Webhook-* headers and valid HMAC.
5. attempt_audit_logging: Delivery attempts table records status, duration, and error.
"""

import json
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy.orm import Session

from app.models.delivery import Delivery, DeliveryAttempt
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.security.encryption import encrypt_secret
from app.services.delivery import (
    ClaimedDelivery,
    claim_deliveries,
    dispatch_single_delivery,
    record_delivery_attempt,
)
from app.services.signing import compute_signature, verify_signature
from tests.conftest import TestingSessionLocal, test_engine


# ── 1. HMAC Signature Tests ───────────────────────────────────────────────

def test_signature_verification_success():
    secret = "whsec_supersecretkey12345"
    payload = json.dumps({"event": "order.completed", "amount": 100})

    sig_header, timestamp = compute_signature(secret, payload)

    # Valid verification
    assert verify_signature(secret, payload, sig_header, tolerance_seconds=300)


def test_signature_verification_rejects_modified_payload():
    secret = "whsec_supersecretkey12345"
    original_payload = json.dumps({"amount": 100})
    tampered_payload = json.dumps({"amount": 1000})

    sig_header, _ = compute_signature(secret, original_payload)

    # Tampered body fails verification
    assert not verify_signature(secret, tampered_payload, sig_header)


def test_signature_verification_rejects_wrong_secret():
    secret = "whsec_supersecretkey12345"
    wrong_secret = "whsec_attackersecret67890"
    payload = json.dumps({"amount": 100})

    sig_header, _ = compute_signature(secret, payload)

    # Wrong secret fails verification
    assert not verify_signature(wrong_secret, payload, sig_header)


def test_signature_verification_rejects_expired_timestamp():
    secret = "whsec_supersecretkey12345"
    payload = json.dumps({"amount": 100})

    # Message sent 10 minutes (600s) ago
    old_timestamp = int(time.time()) - 600
    sig_header, _ = compute_signature(secret, payload, timestamp=old_timestamp)

    # Replay protection with default 300s tolerance
    assert not verify_signature(secret, payload, sig_header, tolerance_seconds=300)


# ── 2. Concurrent Worker & SKIP LOCKED Tests ──────────────────────────────

def test_two_concurrent_workers_never_claim_same_delivery():
    """
    CRITICAL TEST: Verify that two concurrent transactions claiming deliveries
    simultaneously with `FOR UPDATE SKIP LOCKED` receive disjoint sets of deliveries.
    """
    from app.models.account import Account

    conn1 = test_engine.connect()
    conn2 = test_engine.connect()
    sess1 = TestingSessionLocal(bind=conn1)
    sess2 = TestingSessionLocal(bind=conn2)

    created_account_id = None
    try:
        acc = Account(email=f"race_{uuid.uuid4()}@example.com", password_hash="dummy")
        sess1.add(acc)
        sess1.flush()
        created_account_id = acc.id

        ep = Endpoint(
            account_id=acc.id,
            url="https://concurrent.example.com/webhook",
            secret_encrypted=encrypt_secret("whsec_123"),
            event_types=[],
            status="active",
        )
        sess1.add(ep)
        sess1.flush()

        events = [
            Event(
                account_id=acc.id,
                type="test.event",
                payload={"msg": "race", "seq": idx},
                idempotency_key=f"race-key-{idx}-{uuid.uuid4()}",
            )
            for idx in range(4)
        ]
        sess1.add_all(events)
        sess1.flush()

        deliveries = [
            Delivery(account_id=acc.id, event_id=evt.id, endpoint_id=ep.id, status="pending", attempt_count=0)
            for evt in events
        ]
        sess1.add_all(deliveries)
        sess1.commit()

        # Worker 1 claims up to 2 items
        claimed_w1 = claim_deliveries(sess1, batch_size=2, lease_seconds=60)
        # Worker 2 claims up to 2 items concurrently
        claimed_w2 = claim_deliveries(sess2, batch_size=2, lease_seconds=60)

        assert len(claimed_w1) == 2
        assert len(claimed_w2) == 2

        ids_w1 = {d.id for d in claimed_w1}
        ids_w2 = {d.id for d in claimed_w2}

        # Sets must be completely disjoint (no overlap!)
        assert ids_w1.isdisjoint(ids_w2)
    finally:
        if created_account_id:
            try:
                acc_to_del = sess1.get(Account, created_account_id)
                if acc_to_del:
                    sess1.delete(acc_to_del)
                    sess1.commit()
            except Exception:
                pass
        sess1.close()
        sess2.close()
        conn1.close()
        conn2.close()


# ── 3. Crashed Worker Lease Expiry Test ────────────────────────────────────

def test_crashed_worker_lease_expiry(db_session: Session, create_account):
    """
    If a worker crashed while holding a delivery, its lease will expire (lease_until < now).
    A subsequent worker claim must recover the delivery and increment attempt_count.
    """
    acc = create_account("lease_user@example.com")
    acc_id = uuid.UUID(acc["id"])

    ep = Endpoint(
        account_id=acc_id,
        url="https://lease.example.com/webhook",
        secret_encrypted=encrypt_secret("whsec_123"),
        event_types=[],
        status="active",
    )
    db_session.add(ep)
    db_session.flush()

    evt = Event(
        account_id=acc_id,
        type="test.event",
        payload={"msg": "crashed"},
        idempotency_key="lease-key-01",
    )
    db_session.add(evt)
    db_session.flush()

    # Simulate a crashed delivery: in_flight with lease expired 10 minutes ago
    ten_minutes_ago = datetime.now(timezone.utc) - timedelta(minutes=10)
    crashed_delivery = Delivery(
        account_id=acc_id,
        event_id=evt.id,
        endpoint_id=ep.id,
        status="in_flight",
        claim_token=uuid.uuid4(),
        attempt_count=1,
        lease_until=ten_minutes_ago,
    )
    db_session.add(crashed_delivery)
    db_session.commit()

    # Worker runs now
    claimed = claim_deliveries(db_session, batch_size=100, lease_seconds=60)
    claimed_map = {d.id: d for d in claimed}
    assert crashed_delivery.id in claimed_map
    recovered = claimed_map[crashed_delivery.id]

    assert recovered.id == crashed_delivery.id
    # Attempt count was incremented from 1 -> 2
    assert recovered.attempt_count == 2


# ── 4. Outbound Dispatch & Mock Receiver Integration ──────────────────────

@pytest.mark.anyio
async def test_dispatch_single_delivery_success(httpx_mock):
    """
    Verify outbound HTTP POST sends correct headers, HMAC signature, and records attempt.
    """
    dest_url = "https://api.thirdparty.com/webhook"
    secret = "whsec_testingsigningsecret123"
    encrypted_secret = encrypt_secret(secret)

    delivery = ClaimedDelivery(
        claim_token=uuid.uuid4(),
        id=uuid.uuid4(),
        event_id=uuid.uuid4(),
        endpoint_id=uuid.uuid4(),
        url=dest_url,
        secret_encrypted=encrypted_secret,
        event_type="order.shipped",
        payload={"order_id": "ord_999"},
        attempt_count=1,
    )

    # Mock thirdparty server
    httpx_mock.add_response(url=dest_url, status_code=200, json={"status": "ok"})

    async with httpx.AsyncClient() as client:
        result = await dispatch_single_delivery(client, delivery, allow_http_for_dev=True)

    assert result.is_success
    assert result.response_status == 200
    assert result.duration_ms >= 0
    assert result.error is None

    # Inspect request sent by client
    sent_request = httpx_mock.get_request()
    assert sent_request is not None
    assert sent_request.headers["X-Webhook-Id"] == str(delivery.id)
    assert sent_request.headers["X-Webhook-Event"] == "order.shipped"
    assert "X-Webhook-Signature" in sent_request.headers

    # Verify signature
    from app.services.signature_v2 import verify_v2
    verified = verify_v2(secret, sent_request.content, sent_request.headers.raw)
    assert verified and verified.event_id == str(delivery.event_id)


# ── 5. Delivery Attempt Audit Logging ──────────────────────────────────────

def test_record_delivery_attempt_updates_state(db_session: Session, create_account):
    acc = create_account("audit_user@example.com")
    acc_id = uuid.UUID(acc["id"])

    ep = Endpoint(
        account_id=acc_id,
        url="https://audit.example.com/webhook",
        secret_encrypted=encrypt_secret("whsec_123"),
        event_types=[],
        status="active",
    )
    db_session.add(ep)
    db_session.flush()

    evt = Event(
        account_id=acc_id,
        type="test.audit",
        payload={"val": 42},
        idempotency_key="audit-key-01",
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
        attempt_count=1,
    )
    db_session.add(delivery)
    db_session.commit()

    # 1. Record a failed attempt
    from app.services.delivery import DeliveryResult
    failed_result = DeliveryResult(
        claim_token=delivery.claim_token,
        delivery_id=delivery.id,
        attempt_no=1,
        started_at=datetime.now(timezone.utc),
        duration_ms=45,
        response_status=500,
        error="HTTP 500: Internal Server Error",
        is_success=False,
    )
    retry_time = datetime.now(timezone.utc) + timedelta(seconds=30)
    record_delivery_attempt(db_session, failed_result, next_attempt_at=retry_time)

    # Check delivery status -> pending for retry
    db_session.refresh(delivery)
    assert delivery.status == "pending"
    assert delivery.last_error == "HTTP 500: Internal Server Error"

    # Check attempt audit log
    attempts = db_session.query(DeliveryAttempt).filter(DeliveryAttempt.delivery_id == delivery.id).all()
    assert len(attempts) == 1
    assert attempts[0].attempt_no == 1
    assert attempts[0].response_status == 500
    assert attempts[0].duration_ms == 45

    # 2. Simulate the worker re-claiming the delivery for attempt 2, then record success
    delivery.status = "in_flight"
    delivery.claim_token = uuid.uuid4()
    delivery.attempt_count = 2
    delivery.lease_until = datetime.now(timezone.utc) + timedelta(minutes=1)
    db_session.commit()
    success_result = DeliveryResult(
        claim_token=delivery.claim_token,
        delivery_id=delivery.id,
        attempt_no=2,
        started_at=datetime.now(timezone.utc),
        duration_ms=25,
        response_status=200,
        error=None,
        is_success=True,
    )
    record_delivery_attempt(db_session, success_result)

    db_session.refresh(delivery)
    attempts_after = db_session.query(DeliveryAttempt).filter(DeliveryAttempt.delivery_id == delivery.id).all()
    assert len(attempts_after) == 2


def test_circuit_breaker_open_delivery_skipped_no_attempt_increment(db_session: Session):
    """
    When a delivery is skipped because the endpoint's circuit breaker is OPEN:
    - attempt_count is NOT incremented (reverted from claim-time increment)
    - delivery status is reset to 'pending'
    - no row is added to delivery_attempts (no HTTP request was dispatched)
    """
    from app.models.account import Account
    from app.services.delivery import DeliveryResult

    acc = Account(email="cb_skip_test@example.com", password_hash="x")
    db_session.add(acc)
    db_session.flush()

    ep = Endpoint(
        account_id=acc.id,
        url="https://api.example.com/webhook",
        secret_encrypted="enc",
    )
    ev = Event(account_id=acc.id, type="order.created", payload={}, idempotency_key="idemp_cb_skip")
    db_session.add_all([ep, ev])
    db_session.flush()

    delivery = Delivery(account_id=acc.id, event_id=ev.id, endpoint_id=ep.id, status="pending", attempt_count=0)
    db_session.add(delivery)
    db_session.commit()

    # Simulate claim: claim_deliveries increments attempt_count to 1 and marks in_flight
    delivery.status = "in_flight"
    delivery.claim_token = uuid.uuid4()
    delivery.attempt_count = 1
    delivery.lease_until = datetime.now(timezone.utc) + timedelta(seconds=60)
    db_session.commit()

    # Dispatch returns circuit open result
    cb_result = DeliveryResult(
        claim_token=delivery.claim_token,
        delivery_id=delivery.id,
        attempt_no=1,
        started_at=datetime.now(timezone.utc),
        duration_ms=0,
        response_status=None,
        error="Circuit breaker OPEN — delivery skipped",
        is_success=False,
        is_circuit_open=True,
    )

    next_time = datetime.now(timezone.utc) + timedelta(seconds=60)
    record_delivery_attempt(db_session, cb_result, next_attempt_at=next_time)

    # Invariants check
    db_session.refresh(delivery)
    assert delivery.attempt_count == 0, "attempt_count must not be consumed by a breaker skip"
    assert delivery.status == "pending"
    assert delivery.lease_until is None

    # No attempt record should be inserted for a deferred skip
    attempts = db_session.query(DeliveryAttempt).filter(DeliveryAttempt.delivery_id == delivery.id).all()
    assert len(attempts) == 0, "No delivery attempt should be logged when circuit breaker drops the request"