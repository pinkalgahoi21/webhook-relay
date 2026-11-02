"""
Milestone 3 — Webhook endpoint CRUD & security tests.

Tests:
1. create_endpoint: POST /endpoints returns 201 with plaintext secret (shown once)
2. secret_is_encrypted_at_rest: DB row stores Fernet ciphertext, not plaintext secret
3. create_endpoint_ssrf_rejected: non-HTTPS or private IP returns 422
4. get_endpoint: GET /endpoints/{id} returns endpoint metadata (no secret)
5. list_endpoints: GET /endpoints returns all endpoints owned by account
6. patch_endpoint: PATCH /endpoints/{id} updates url, status, and event_types
7. patch_endpoint_ssrf_rejected: PATCH with private IP returns 422
8. delete_endpoint: DELETE /endpoints/{id} removes endpoint (subsequent GET is 404)
"""

import socket
import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.endpoint import Endpoint
from app.security.encryption import decrypt_secret


@pytest.fixture(autouse=True)
def mock_dns_public(monkeypatch):
    """Default DNS mock for endpoint tests so tests don't fail without internet."""
    def fake_getaddrinfo(host, port, *args, **kwargs):
        # Default public IP for testing
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


def test_create_endpoint_success(client: TestClient, create_account, db_session: Session):
    acc = create_account("alice_ep@example.com")
    resp = client.post(
        "/endpoints",
        headers=acc["headers"],
        json={
            "url": "https://api.example.com/webhook",
            "event_types": ["payment.succeeded", "payment.failed"],
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["url"] == "https://api.example.com/webhook"
    assert body["event_types"] == ["payment.succeeded", "payment.failed"]
    assert body["status"] == "active"
    assert body["secret"].startswith("whsec_")
    uuid.UUID(body["id"])

    # Verify encryption at rest in PostgreSQL
    db_ep = db_session.query(Endpoint).filter(Endpoint.id == body["id"]).first()
    assert db_ep is not None
    assert db_ep.secret_encrypted != body["secret"]
    assert decrypt_secret(db_ep.secret_encrypted) == body["secret"]


def test_create_endpoint_ssrf_rejected(client: TestClient, create_account):
    acc = create_account("bob_ep@example.com")

    # Non-HTTPS
    resp = client.post(
        "/endpoints",
        headers=acc["headers"],
        json={"url": "http://api.example.com/webhook"},
    )
    assert resp.status_code == 422
    assert "Only HTTPS" in resp.json()["detail"]

    # Localhost
    resp = client.post(
        "/endpoints",
        headers=acc["headers"],
        json={"url": "https://localhost/webhook"},
    )
    assert resp.status_code == 422
    assert "Disallowed hostname" in resp.json()["detail"]

    # Private IP
    resp = client.post(
        "/endpoints",
        headers=acc["headers"],
        json={"url": "https://192.168.1.1/webhook"},
    )
    assert resp.status_code == 422
    assert "disallowed IP" in resp.json()["detail"]


def test_get_and_list_endpoints(client: TestClient, create_account):
    acc = create_account("charlie_ep@example.com")
    # Create two endpoints
    r1 = client.post(
        "/endpoints",
        headers=acc["headers"],
        json={"url": "https://service-a.com/hooks", "event_types": ["user.signup"]},
    )
    r2 = client.post(
        "/endpoints",
        headers=acc["headers"],
        json={"url": "https://service-b.com/hooks", "event_types": []},
    )
    ep1_id = r1.json()["id"]
    ep2_id = r2.json()["id"]

    # List
    list_resp = client.get("/endpoints", headers=acc["headers"])
    assert list_resp.status_code == 200
    eps = list_resp.json()
    assert len(eps) == 2
    ids = [e["id"] for e in eps]
    assert ep1_id in ids
    assert ep2_id in ids

    # Ensure secret is NEVER exposed in GET
    for e in eps:
        assert "secret" not in e

    # Get single
    get_resp = client.get(f"/endpoints/{ep1_id}", headers=acc["headers"])
    assert get_resp.status_code == 200
    assert get_resp.json()["url"] == "https://service-a.com/hooks"
    assert "secret" not in get_resp.json()


def test_patch_endpoint(client: TestClient, create_account):
    acc = create_account("dave_ep@example.com")
    create_resp = client.post(
        "/endpoints",
        headers=acc["headers"],
        json={"url": "https://old.example.com/webhook", "event_types": ["order.created"]},
    )
    ep_id = create_resp.json()["id"]

    patch_resp = client.patch(
        f"/endpoints/{ep_id}",
        headers=acc["headers"],
        json={
            "url": "https://new.example.com/webhook",
            "event_types": ["order.created", "order.cancelled"],
            "status": "disabled",
        },
    )
    assert patch_resp.status_code == 200
    body = patch_resp.json()
    assert body["url"] == "https://new.example.com/webhook"
    assert body["event_types"] == ["order.created", "order.cancelled"]
    assert body["status"] == "disabled"


def test_patch_endpoint_ssrf_validation(client: TestClient, create_account):
    """
    Verify that PATCH /endpoints/{id} enforces the exact same SSRF rules as POST:
    - Rejects cloud metadata service (http://169.254.169.254 and https://169.254.169.254)
    - Rejects private RFC-1918 IPs (10.0.0.1, 192.168.1.1)
    - Rejects loopback addresses (127.0.0.1, localhost)
    - Rejects plain HTTP non-TLS schemes
    """
    acc = create_account("eve_ep@example.com")
    create_resp = client.post(
        "/endpoints",
        headers=acc["headers"],
        json={"url": "https://valid.example.com/webhook"},
    )
    assert create_resp.status_code == 201
    ep_id = create_resp.json()["id"]

    disallowed_urls = [
        ("http://169.254.169.254", "HTTPS"),                          # Cloud metadata + non-HTTPS
        ("https://169.254.169.254/latest/meta-data", "disallowed IP"), # Cloud metadata IP
        ("http://192.168.1.1/webhook", "HTTPS"),                      # RFC-1918 private IP + non-HTTPS
        ("https://192.168.1.1/webhook", "disallowed IP"),             # RFC-1918 private IP
        ("https://10.0.0.1/internal-admin", "disallowed IP"),          # RFC-1918 private IP
        ("https://127.0.0.1:8080/hook", "disallowed IP"),              # Loopback IP
        ("https://localhost:8080/hook", "Disallowed hostname"),        # Localhost hostname
    ]

    for bad_url, expected_keyword in disallowed_urls:
        patch_resp = client.patch(
            f"/endpoints/{ep_id}",
            headers=acc["headers"],
            json={"url": bad_url},
        )
        assert patch_resp.status_code == 422, f"Expected 422 for {bad_url}, got {patch_resp.status_code}"
        assert expected_keyword in patch_resp.json()["detail"], (
            f"Expected {expected_keyword!r} in detail for {bad_url}: {patch_resp.json()['detail']}"
        )

    # Confirm the endpoint URL was NOT modified and remains the original valid URL
    get_resp = client.get(f"/endpoints/{ep_id}", headers=acc["headers"])
    assert get_resp.status_code == 200
    assert get_resp.json()["url"] == "https://valid.example.com/webhook"


def test_delete_endpoint(client: TestClient, create_account):
    acc = create_account("frank_ep@example.com")
    create_resp = client.post(
        "/endpoints",
        headers=acc["headers"],
        json={"url": "https://to-delete.example.com/webhook"},
    )
    ep_id = create_resp.json()["id"]

    del_resp = client.delete(f"/endpoints/{ep_id}", headers=acc["headers"])
    assert del_resp.status_code == 204

    # Subsequent GET returns 404
    get_resp = client.get(f"/endpoints/{ep_id}", headers=acc["headers"])
    assert get_resp.status_code == 404
