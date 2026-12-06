"""Phase 6 regression tests for F14 type-aware JSON idempotency."""
import socket
import threading
import time
import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.account import Account
from app.models.delivery import Delivery
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.security.encryption import encrypt_secret
from app.services.ingestion import ingest_event, json_values_equal
from tests.conftest import TestingSessionLocal


@pytest.fixture(autouse=True)
def _mock_dns_public(monkeypatch):
    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


def _setup_tenant_with_endpoint(client: TestClient, create_account, email: str):
    acc = create_account(email)
    key_resp = client.post("/api-keys", headers=acc["headers"], json={"name": "f14-key"})
    assert key_resp.status_code == 201
    ep_resp = client.post(
        "/endpoints",
        headers=acc["headers"],
        json={"url": "https://hooks.example.com/events", "event_types": []},
    )
    assert ep_resp.status_code == 201
    return {
        "account_id": uuid.UUID(acc["id"]),
        "raw_key": key_resp.json()["key"],
        "jwt_headers": acc["headers"],
        "endpoint_id": uuid.UUID(ep_resp.json()["id"]),
    }


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        ({"flag": True}, {"flag": 1}, False),
        ({"flag": False}, {"flag": 0}, False),
        ({"flag": True}, {"flag": 1.0}, False),
        ({"nested": {"flag": True}}, {"nested": {"flag": 1}}, False),
        ({"arr": [False]}, {"arr": [0]}, False),
        ({"arr": [{"deep": [True, 2]}]}, {"arr": [{"deep": [1, 2]}]}, False),
        ({"a": 1, "b": 2}, {"b": 2, "a": 1}, True),
        ({"arr": [1, 2]}, {"arr": [2, 1]}, False),
        ({"k": None}, {}, False),
        ({"v": "1"}, {"v": 1}, False),
        ({"n": 1}, {"n": 1.0}, True),
        ({"n": 0}, {"n": 0.0}, True),
    ],
)
def test_json_values_equal_contract(first, second, expected):
    assert json_values_equal(first, second) is expected


@pytest.mark.parametrize(
    ("first_payload", "second_payload", "expect_conflict"),
    [
        ({"flag": True}, {"flag": 1}, True),
        ({"flag": False}, {"flag": 0}, True),
        ({"nested": {"b": False}}, {"nested": {"b": 0}}, True),
        ({"arr": [True, "ok"]}, {"arr": [1, "ok"]}, True),
        ({"nested": {"arr": [{"ok": True}]}}, {"nested": {"arr": [{"ok": 1}]}}, True),
        ({"k": None}, {}, True),
        ({"v": "1"}, {"v": 1}, True),
        ({"arr": [1, 2]}, {"arr": [2, 1]}, True),
        ({"a": 1, "b": {"y": False, "x": 2}}, {"b": {"x": 2, "y": False}, "a": 1}, False),
        ({"count": 1}, {"count": 1.0}, False),
        ({"nested": {"flag": True, "count": 5}}, {"nested": {"flag": True, "count": 5}}, False),
    ],
)
def test_api_idempotency_json_semantics(
    client: TestClient,
    create_account,
    db_session: Session,
    first_payload,
    second_payload,
    expect_conflict: bool,
):
    tenant = _setup_tenant_with_endpoint(client, create_account, f"f14_{uuid.uuid4()}@example.com")
    idem_key = f"f14-{uuid.uuid4()}"
    headers = {"X-API-Key": tenant["raw_key"], "Idempotency-Key": idem_key}

    r1 = client.post("/events", headers=headers, json={"type": "f14.probe", "payload": first_payload})
    assert r1.status_code == 202, r1.text
    event_id = r1.json()["id"]

    r2 = client.post("/events", headers=headers, json={"type": "f14.probe", "payload": second_payload})
    if expect_conflict:
        assert r2.status_code == 409, r2.text
    else:
        assert r2.status_code == 200, r2.text
        assert r2.json()["id"] == event_id

    event_count = db_session.scalar(
        select(func.count(Event.id)).where(
            Event.account_id == tenant["account_id"],
            Event.idempotency_key == idem_key,
        )
    )
    delivery_count = db_session.scalar(
        select(func.count(Delivery.id)).where(Delivery.account_id == tenant["account_id"])
    )
    assert event_count == 1
    assert delivery_count == 1


@pytest.mark.parametrize("second_payload,expect_conflict", [({"flag": True}, False), ({"flag": 1}, True)])
def test_concurrent_idempotency_integrity_race(second_payload, expect_conflict: bool):
    """Exercise IntegrityError recovery path for identical and bool-vs-int concurrent writes."""
    sess_a, sess_b = TestingSessionLocal(), TestingSessionLocal()
    account_id = None
    outcome: dict = {}
    key = f"f14-race-{uuid.uuid4()}"
    try:
        acc = Account(email=f"f14_race_{uuid.uuid4()}@example.com", password_hash="x")
        sess_a.add(acc)
        sess_a.flush()
        account_id = acc.id
        ep = Endpoint(
            account_id=account_id,
            url="https://hooks.example.com/race",
            secret_encrypted=encrypt_secret("whsec_race"),
            event_types=[],
            status="active",
        )
        sess_a.add(ep)
        sess_a.commit()

        evt = Event(account_id=account_id, type="f14.race", payload={"flag": True}, idempotency_key=key)
        sess_a.add(evt)
        sess_a.flush()
        sess_a.add(Delivery(account_id=account_id, event_id=evt.id, endpoint_id=ep.id, status="pending", attempt_count=0))
        sess_a.flush()

        def competitor():
            try:
                outcome["value"] = ingest_event(sess_b, account_id, "f14.race", second_payload, key)
            except Exception as exc:  # noqa: BLE001
                outcome["error"] = exc

        t = threading.Thread(target=competitor)
        t.start()
        time.sleep(0.4)
        assert t.is_alive()

        sess_a.commit()
        t.join(timeout=10)

        if expect_conflict:
            err = outcome.get("error")
            assert isinstance(err, HTTPException)
            assert err.status_code == 409
        else:
            assert "error" not in outcome
            winner, created = outcome["value"]
            assert created is False
            assert winner.id == evt.id

        events_total = sess_a.scalar(select(func.count(Event.id)).where(Event.account_id == account_id))
        deliveries_total = sess_a.scalar(select(func.count(Delivery.id)).where(Delivery.account_id == account_id))
        assert events_total == 1
        assert deliveries_total == 1
    finally:
        sess_b.close()
        try:
            sess_a.rollback()
            if account_id is not None:
                row = sess_a.get(Account, account_id)
                if row:
                    sess_a.delete(row)
                    sess_a.commit()
        finally:
            sess_a.close()
