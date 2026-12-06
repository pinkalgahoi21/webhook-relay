"""Phase 6 direct PostgreSQL constraint tests and valid-transition verification for F07."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.delivery import Delivery, DeliveryAttempt
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.security.encryption import encrypt_secret


def _seed_tenant_pair(db: Session, create_account, prefix: str):
    acc = create_account(f"{prefix}_{uuid.uuid4()}@example.com")
    acc_id = uuid.UUID(acc["id"])
    ep = Endpoint(
        account_id=acc_id,
        url="https://hooks.example.com/f07",
        secret_encrypted=encrypt_secret("whsec_f07"),
        event_types=[],
        status="active",
    )
    ev = Event(
        account_id=acc_id,
        type="f07.test",
        payload={"ok": True},
        idempotency_key=f"f07-{uuid.uuid4()}",
    )
    db.add_all([ep, ev])
    db.flush()
    db.commit()
    return acc_id, ep.id, ev.id


def test_postgres_rejects_invalid_delivery_and_endpoint_writes(db_session: Session, create_account):
    acc_a, ep_a, ev_a = _seed_tenant_pair(db_session, create_account, "f07a")
    _acc_b, ep_b, _ev_b = _seed_tenant_pair(db_session, create_account, "f07b")

    d1 = Delivery(account_id=acc_a, event_id=ev_a, endpoint_id=ep_a, status="pending", attempt_count=0)
    db_session.add(d1)
    db_session.commit()

    # 1. Duplicate (event_id, endpoint_id) pair
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text(
                    "INSERT INTO deliveries (account_id, event_id, endpoint_id, status, attempt_count) "
                    "VALUES (:acc, :ev, :ep, 'pending', 0)"
                ),
                {"acc": acc_a, "ev": ev_a, "ep": ep_a},
            )

    # 2. Invalid deliveries.status
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text("UPDATE deliveries SET status = 'bogus_state' WHERE id = :id"),
                {"id": d1.id},
            )

    # 3. Invalid endpoints.status
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text("UPDATE endpoints SET status = 'broken' WHERE id = :id"),
                {"id": ep_a},
            )

    # 4. Negative attempt_count & consecutive_failures
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text("UPDATE deliveries SET attempt_count = -1 WHERE id = :id"),
                {"id": d1.id},
            )
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text("UPDATE endpoints SET consecutive_failures = -2 WHERE id = :id"),
                {"id": ep_a},
            )

    # 5. Cross-tenant (event from Tenant A, endpoint from Tenant B) with either account_id
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text(
                    "INSERT INTO deliveries (account_id, event_id, endpoint_id, status, attempt_count) "
                    "VALUES (:acc, :ev, :ep, 'pending', 0)"
                ),
                {"acc": acc_a, "ev": ev_a, "ep": ep_b},
            )

    # 6. Invalid claim_token / lease_until combinations
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text(
                    "UPDATE deliveries SET status = 'in_flight', lease_until = NULL WHERE id = :id"
                ),
                {"id": d1.id},
            )
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text(
                    "UPDATE deliveries SET status = 'pending', claim_token = gen_random_uuid() WHERE id = :id"
                ),
                {"id": d1.id},
            )
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text(
                    "UPDATE deliveries SET status = 'succeeded', lease_until = now() WHERE id = :id"
                ),
                {"id": d1.id},
            )

    # 7. Invalid delivery_attempts bounds
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text("INSERT INTO delivery_attempts (delivery_id, attempt_no) VALUES (:id, 0)"),
                {"id": d1.id},
            )
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text("INSERT INTO delivery_attempts (delivery_id, attempt_no, duration_ms) VALUES (:id, 1, -5)"),
                {"id": d1.id},
            )
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text("INSERT INTO delivery_attempts (delivery_id, attempt_no, response_status) VALUES (:id, 1, 999)"),
                {"id": d1.id},
            )


def test_postgres_permits_legacy_nullable_claim_token_and_replay_attempt_history(
    db_session: Session,
    create_account,
):
    acc_id, ep_id, ev_id = _seed_tenant_pair(db_session, create_account, "f07valid")

    # Pre-f11d90a85b73 legacy in_flight row (NULL claim_token, non-NULL expired lease_until)
    expired = datetime.now(timezone.utc) - timedelta(minutes=5)
    delivery = Delivery(
        account_id=acc_id,
        event_id=ev_id,
        endpoint_id=ep_id,
        status="in_flight",
        attempt_count=1,
        claim_token=None,
        lease_until=expired,
    )
    db_session.add(delivery)
    db_session.flush()

    # Transition to dead then repeated attempt_no audit history across replay remains allowed
    delivery.status = "dead"
    delivery.lease_until = None
    delivery.claim_token = None
    db_session.add_all(
        [
            DeliveryAttempt(delivery_id=delivery.id, attempt_no=1, duration_ms=10, response_status=500),
            DeliveryAttempt(delivery_id=delivery.id, attempt_no=1, duration_ms=12, response_status=204),
        ]
    )
    db_session.commit()
