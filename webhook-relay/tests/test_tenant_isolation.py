"""
Milestone 3 — Tenant isolation tests.

Core invariant:
Tenant A must NEVER see or modify Tenant B's resources.
Crucially, accessing another tenant's resource must return HTTP 404 Not Found
(NOT 403 Forbidden). Returning 403 would confirm the resource exists and allow
resource ID enumeration / probing.

Tested surfaces:
- Endpoints: GET /endpoints/{id}, PATCH /endpoints/{id}, DELETE /endpoints/{id}, GET /endpoints
- API keys: DELETE /api-keys/{id}, GET /api-keys
"""

import socket
import uuid
import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def mock_dns_public(monkeypatch):
    """Default DNS mock for endpoint tests so tests don't fail without internet."""
    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


def test_endpoint_tenant_isolation_get(client: TestClient, create_account):
    tenant_a = create_account("tenant_a_get@example.com")
    tenant_b = create_account("tenant_b_get@example.com")

    # Tenant A creates an endpoint
    r = client.post(
        "/endpoints",
        headers=tenant_a["headers"],
        json={"url": "https://tenant-a.com/webhook", "event_types": []},
    )
    assert r.status_code == 201
    endpoint_a_id = r.json()["id"]

    # Tenant B tries to GET Tenant A's endpoint -> 404
    resp_b = client.get(f"/endpoints/{endpoint_a_id}", headers=tenant_b["headers"])
    assert resp_b.status_code == 404
    assert resp_b.json()["detail"] == "Endpoint not found"

    # Random non-existent UUID also returns 404 (indistinguishable)
    random_id = uuid.uuid4()
    resp_random = client.get(f"/endpoints/{random_id}", headers=tenant_b["headers"])
    assert resp_random.status_code == 404


def test_endpoint_tenant_isolation_list(client: TestClient, create_account):
    tenant_a = create_account("tenant_a_list@example.com")
    tenant_b = create_account("tenant_b_list@example.com")

    # Tenant A creates 2 endpoints
    client.post(
        "/endpoints",
        headers=tenant_a["headers"],
        json={"url": "https://a1.com/webhook"},
    )
    client.post(
        "/endpoints",
        headers=tenant_a["headers"],
        json={"url": "https://a2.com/webhook"},
    )

    # Tenant B creates 1 endpoint
    r_b = client.post(
        "/endpoints",
        headers=tenant_b["headers"],
        json={"url": "https://b1.com/webhook"},
    )
    ep_b_id = r_b.json()["id"]

    # Tenant B lists endpoints: must ONLY see ep_b_id
    list_b = client.get("/endpoints", headers=tenant_b["headers"]).json()
    assert len(list_b) == 1
    assert list_b[0]["id"] == ep_b_id


def test_endpoint_tenant_isolation_patch(client: TestClient, create_account):
    tenant_a = create_account("tenant_a_patch@example.com")
    tenant_b = create_account("tenant_b_patch@example.com")

    # Tenant A creates an endpoint
    r = client.post(
        "/endpoints",
        headers=tenant_a["headers"],
        json={"url": "https://original-url.com/webhook"},
    )
    endpoint_a_id = r.json()["id"]

    # Tenant B tries to PATCH Tenant A's endpoint -> 404
    patch_resp = client.patch(
        f"/endpoints/{endpoint_a_id}",
        headers=tenant_b["headers"],
        json={"url": "https://hijacked-url.com/webhook"},
    )
    assert patch_resp.status_code == 404

    # Verify original endpoint was NOT modified
    verify_resp = client.get(f"/endpoints/{endpoint_a_id}", headers=tenant_a["headers"])
    assert verify_resp.json()["url"] == "https://original-url.com/webhook"


def test_endpoint_tenant_isolation_delete(client: TestClient, create_account):
    tenant_a = create_account("tenant_a_del@example.com")
    tenant_b = create_account("tenant_b_del@example.com")

    # Tenant A creates an endpoint
    r = client.post(
        "/endpoints",
        headers=tenant_a["headers"],
        json={"url": "https://safe-endpoint.com/webhook"},
    )
    endpoint_a_id = r.json()["id"]

    # Tenant B tries to DELETE Tenant A's endpoint -> 404
    del_resp = client.delete(f"/endpoints/{endpoint_a_id}", headers=tenant_b["headers"])
    assert del_resp.status_code == 404

    # Verify Tenant A's endpoint still exists
    verify_resp = client.get(f"/endpoints/{endpoint_a_id}", headers=tenant_a["headers"])
    assert verify_resp.status_code == 200


def test_api_key_tenant_isolation(client: TestClient, create_account):
    tenant_a = create_account("tenant_a_key@example.com")
    tenant_b = create_account("tenant_b_key@example.com")

    # Tenant A creates an API key
    r = client.post("/api-keys", headers=tenant_a["headers"], json={"name": "key-a"})
    key_a_id = r.json()["id"]

    # Tenant B lists keys: must be empty
    list_b = client.get("/api-keys", headers=tenant_b["headers"]).json()
    assert len(list_b) == 0

    # Tenant B attempts to revoke Tenant A's API key -> 404
    del_resp = client.delete(f"/api-keys/{key_a_id}", headers=tenant_b["headers"])
    assert del_resp.status_code == 404

    # Tenant A lists keys: key still active
    list_a = client.get("/api-keys", headers=tenant_a["headers"]).json()
    assert len(list_a) == 1
    assert list_a[0]["id"] == key_a_id
