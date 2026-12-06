"""
Milestone 4 — Event ingestion, idempotency & fan-out tests.

Tests:
1. ingest_event_success: Ingest event with API key + Idempotency-Key returns 202 Accepted.
2. fan_out_to_matching_endpoints: Delivery rows created in the SAME transaction for
   active endpoints subscribed to the event type or with wildcard subscription.
3. idempotency_same_payload: Re-sending same Idempotency-Key with identical payload
   returns 200 OK with the original event, and does NOT duplicate deliveries.
4. idempotency_conflict_different_payload: Re-sending same Idempotency-Key with different
   payload returns 409 Conflict.
5. idempotency_conflict_different_type: Re-sending same Idempotency-Key with different
   event type returns 409 Conflict.
6. idempotency_key_validation: Missing or whitespace Idempotency-Key returns 422.
7. api_key_authentication: Ingestion rejects missing or invalid API keys with 401.
8. list_events_filtering: GET /events (JWT authenticated) lists and filters by type.
9. get_event_detail: GET /events/{id} returns metadata and delivery count.
10. tenant_isolation: Account B cannot see Account A's events (returns 404).
"""

import socket
import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.delivery import Delivery


@pytest.fixture(autouse=True)
def mock_dns_public(monkeypatch):
    """Default DNS mock for endpoint tests so tests don't fail without internet."""
    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


@pytest.fixture()
def setup_tenant(client: TestClient, create_account):
    """Helper to create account, get JWT headers, and generate an API key."""
    def _setup(email: str):
        acc = create_account(email)
        # Create an API key for ingestion
        key_resp = client.post("/api-keys", headers=acc["headers"], json={"name": "ingestion-key"})
        assert key_resp.status_code == 201
        raw_key = key_resp.json()["key"]
        api_headers = {
            "Authorization": f"Bearer {raw_key}",
            "X-API-Key": raw_key,
        }
        return {
            "id": acc["id"],
            "email": acc["email"],
            "jwt_headers": acc["headers"],
            "api_headers": api_headers,
            "raw_key": raw_key,
        }
    return _setup


def test_ingest_event_success(client: TestClient, setup_tenant):
    tenant = setup_tenant("ingest_user@example.com")
    resp = client.post(
        "/events",
        headers={
            "X-API-Key": tenant["raw_key"],
            "Idempotency-Key": "order-req-001",
        },
        json={
            "type": "order.completed",
            "payload": {"order_id": "ord_101", "total": 99.50},
        },
    )
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["type"] == "order.completed"
    assert body["payload"] == {"order_id": "ord_101", "total": 99.50}
    assert body["idempotency_key"] == "order-req-001"
    uuid.UUID(body["id"])


def test_fan_out_to_matching_endpoints(client: TestClient, setup_tenant, db_session: Session):
    tenant = setup_tenant("fanout_user@example.com")

    # Endpoint 1: Subscribed to all events (wildcard / empty list)
    ep1 = client.post(
        "/endpoints",
        headers=tenant["jwt_headers"],
        json={"url": "https://ep1.example.com/hooks", "event_types": []},
    ).json()

    # Endpoint 2: Subscribed specifically to 'payment.succeeded'
    ep2 = client.post(
        "/endpoints",
        headers=tenant["jwt_headers"],
        json={"url": "https://ep2.example.com/hooks", "event_types": ["payment.succeeded"]},
    ).json()

    # Endpoint 3: Subscribed specifically to 'invoice.created' (should NOT receive payment.succeeded)
    ep3 = client.post(
        "/endpoints",
        headers=tenant["jwt_headers"],
        json={"url": "https://ep3.example.com/hooks", "event_types": ["invoice.created"]},
    ).json()

    # Endpoint 4: Subscribed to 'payment.succeeded', but disabled (should NOT receive deliveries)
    ep4 = client.post(
        "/endpoints",
        headers=tenant["jwt_headers"],
        json={"url": "https://ep4.example.com/hooks", "event_types": ["payment.succeeded"]},
    ).json()
    client.patch(
        f"/endpoints/{ep4['id']}",
        headers=tenant["jwt_headers"],
        json={"status": "disabled"},
    )

    # Ingest event 'payment.succeeded'
    resp = client.post(
        "/events",
        headers={
            "X-API-Key": tenant["raw_key"],
            "Idempotency-Key": "pay-evt-1",
        },
        json={
            "type": "payment.succeeded",
            "payload": {"tx_id": "tx_abc", "amount": 5000},
        },
    )
    assert resp.status_code == 202
    event_id = resp.json()["id"]

    # Verify delivery rows in DB: exactly ep1 and ep2 should have deliveries
    deliveries = db_session.query(Delivery).filter(Delivery.event_id == event_id).all()
    assert len(deliveries) == 2

    destination_endpoint_ids = [str(d.endpoint_id) for d in deliveries]
    assert ep1["id"] in destination_endpoint_ids
    assert ep2["id"] in destination_endpoint_ids
    assert ep3["id"] not in destination_endpoint_ids
    assert ep4["id"] not in destination_endpoint_ids

    assert len({d.id for d in deliveries}) == len(deliveries)
    assert len({d.event_id for d in deliveries}) == 1
    for d in deliveries:
        assert d.status == "pending"
        assert d.attempt_count == 0


def test_idempotency_same_payload_returns_200(client: TestClient, setup_tenant, db_session: Session):
    tenant = setup_tenant("idempotent_user@example.com")

    # Register an endpoint so fan-out happens
    client.post(
        "/endpoints",
        headers=tenant["jwt_headers"],
        json={"url": "https://ep.example.com/hooks", "event_types": []},
    )

    payload = {"customer_id": "cust_123", "action": "upgrade"}
    headers = {
        "X-API-Key": tenant["raw_key"],
        "Idempotency-Key": "idemp-key-unique-001",
    }

    # 1. First request: 202 Accepted
    resp1 = client.post("/events", headers=headers, json={"type": "user.action", "payload": payload})
    assert resp1.status_code == 202
    event_id = resp1.json()["id"]

    # Deliveries created
    deliveries_first = db_session.query(Delivery).filter(Delivery.event_id == event_id).all()
    assert len(deliveries_first) == 1

    # 2. Second request with same key and payload: 200 OK (idempotent reply)
    resp2 = client.post("/events", headers=headers, json={"type": "user.action", "payload": payload})
    assert resp2.status_code == 200
    assert resp2.json()["id"] == event_id
    assert resp2.json()["idempotency_key"] == "idemp-key-unique-001"

    # Deliveries must NOT have duplicated
    deliveries_second = db_session.query(Delivery).filter(Delivery.event_id == event_id).all()
    assert len(deliveries_second) == 1


def test_idempotency_conflict_different_payload(client: TestClient, setup_tenant):
    tenant = setup_tenant("conflict_user@example.com")

    headers = {
        "X-API-Key": tenant["raw_key"],
        "Idempotency-Key": "reused-key-diff-payload",
    }

    # 1. First request
    r1 = client.post(
        "/events",
        headers=headers,
        json={"type": "order.placed", "payload": {"item": "book", "qty": 1}},
    )
    assert r1.status_code == 202

    # 2. Second request with SAME key but DIFFERENT payload -> 409 Conflict
    r2 = client.post(
        "/events",
        headers=headers,
        json={"type": "order.placed", "payload": {"item": "laptop", "qty": 2}},
    )
    assert r2.status_code == 409
    assert "differing payload" in r2.json()["detail"]


def test_idempotency_conflict_different_type(client: TestClient, setup_tenant):
    tenant = setup_tenant("conflict_type_user@example.com")

    headers = {
        "X-API-Key": tenant["raw_key"],
        "Idempotency-Key": "reused-key-diff-type",
    }

    # 1. First request
    r1 = client.post(
        "/events",
        headers=headers,
        json={"type": "order.placed", "payload": {"order_id": "123"}},
    )
    assert r1.status_code == 202

    # 2. Second request with SAME key but DIFFERENT type -> 409 Conflict
    r2 = client.post(
        "/events",
        headers=headers,
        json={"type": "order.cancelled", "payload": {"order_id": "123"}},
    )
    assert r2.status_code == 409
    assert "differing payload or event type" in r2.json()["detail"]


def test_idempotency_header_validation(client: TestClient, setup_tenant):
    tenant = setup_tenant("header_user@example.com")

    # Missing header -> 422
    r_missing = client.post(
        "/events",
        headers={"X-API-Key": tenant["raw_key"]},
        json={"type": "test.event", "payload": {}},
    )
    assert r_missing.status_code == 422

    # Empty whitespace header -> 422
    r_empty = client.post(
        "/events",
        headers={"X-API-Key": tenant["raw_key"], "Idempotency-Key": "   "},
        json={"type": "test.event", "payload": {}},
    )
    assert r_empty.status_code == 422


def test_ingestion_api_key_required(client: TestClient):
    # No credentials
    r = client.post(
        "/events",
        headers={"Idempotency-Key": "key-123"},
        json={"type": "test.event", "payload": {}},
    )
    assert r.status_code == 401

    # Bad API key
    r_bad = client.post(
        "/events",
        headers={"X-API-Key": "whr_live_badkey", "Idempotency-Key": "key-123"},
        json={"type": "test.event", "payload": {}},
    )
    assert r_bad.status_code == 401


def test_list_events_and_filtering(client: TestClient, setup_tenant):
    tenant = setup_tenant("list_events_user@example.com")

    # Ingest 2 events of type A and 1 of type B
    client.post(
        "/events",
        headers={"X-API-Key": tenant["raw_key"], "Idempotency-Key": "k1"},
        json={"type": "user.login", "payload": {}},
    )
    client.post(
        "/events",
        headers={"X-API-Key": tenant["raw_key"], "Idempotency-Key": "k2"},
        json={"type": "user.login", "payload": {}},
    )
    client.post(
        "/events",
        headers={"X-API-Key": tenant["raw_key"], "Idempotency-Key": "k3"},
        json={"type": "user.logout", "payload": {}},
    )

    # List all (JWT auth)
    all_events = client.get("/events", headers=tenant["jwt_headers"]).json()
    assert len(all_events) == 3

    # Filter by type=user.login
    filtered = client.get("/events?type=user.login", headers=tenant["jwt_headers"]).json()
    assert len(filtered) == 2
    for e in filtered:
        assert e["type"] == "user.login"


def test_get_event_detail(client: TestClient, setup_tenant):
    tenant = setup_tenant("detail_user@example.com")

    # Create 1 endpoint
    client.post(
        "/endpoints",
        headers=tenant["jwt_headers"],
        json={"url": "https://detail.example.com/hooks", "event_types": []},
    )

    ingest_resp = client.post(
        "/events",
        headers={"X-API-Key": tenant["raw_key"], "Idempotency-Key": "det-1"},
        json={"type": "doc.signed", "payload": {"doc_id": 99}},
    ).json()
    event_id = ingest_resp["id"]

    # GET /events/{id}
    detail_resp = client.get(f"/events/{event_id}", headers=tenant["jwt_headers"])
    assert detail_resp.status_code == 200
    body = detail_resp.json()
    assert body["id"] == event_id
    assert body["delivery_count"] == 1


def test_event_tenant_isolation(client: TestClient, setup_tenant):
    tenant_a = setup_tenant("tenant_a_evt@example.com")
    tenant_b = setup_tenant("tenant_b_evt@example.com")

    # Tenant A ingests event
    r = client.post(
        "/events",
        headers={"X-API-Key": tenant_a["raw_key"], "Idempotency-Key": "iso-1"},
        json={"type": "tenant.a.event", "payload": {}},
    ).json()
    event_a_id = r["id"]

    # Tenant B tries to get Tenant A's event -> 404
    resp_b = client.get(f"/events/{event_a_id}", headers=tenant_b["jwt_headers"])
    assert resp_b.status_code == 404
    assert resp_b.json()["detail"] == "Event not found"

    # Tenant B lists events -> does NOT see Tenant A's event
    list_b = client.get("/events", headers=tenant_b["jwt_headers"]).json()
    assert len(list_b) == 0
