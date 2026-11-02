"""
Milestone 3 — API key management tests.

Tests:
1. create_api_key: POST /api-keys returns 201 with plaintext key (shown once), prefix, id
2. create_api_key_stores_only_hash: raw key is never stored in DB; SHA-256 hash is stored
3. list_api_keys: GET /api-keys returns active keys with prefix, no secret exposed
4. revoke_api_key: DELETE /api-keys/{id} revokes key
5. api_key_auth_dep: get_api_key_account resolves account for valid key, returns 401 for revoked/invalid
6. unauthenticated_access: 401 without JWT
"""

import hashlib
import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.deps import get_api_key_account
from app.models.api_key import ApiKey
from app.security.api_keys import API_KEY_PREFIX


def test_create_api_key(client: TestClient, create_account, db_session: Session):
    acc = create_account("alice_keys@example.com")
    resp = client.post(
        "/api-keys",
        headers=acc["headers"],
        json={"name": "test-key-1"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["name"] == "test-key-1"
    assert body["key"].startswith(API_KEY_PREFIX)
    assert body["prefix"] == body["key"][:14]
    uuid.UUID(body["id"])

    # Verify database contents: plaintext key NOT in DB, hash is present
    db_key = db_session.query(ApiKey).filter(ApiKey.id == body["id"]).first()
    assert db_key is not None
    assert db_key.key_hash == hashlib.sha256(body["key"].encode("utf-8")).hexdigest()
    assert db_key.key_hash != body["key"]
    assert db_key.prefix == body["prefix"]
    assert db_key.revoked_at is None


def test_list_api_keys(client: TestClient, create_account):
    acc = create_account("bob_keys@example.com")
    # Create two keys
    client.post("/api-keys", headers=acc["headers"], json={"name": "key-one"})
    client.post("/api-keys", headers=acc["headers"], json={"name": "key-two"})

    resp = client.get("/api-keys", headers=acc["headers"])
    assert resp.status_code == 200
    keys = resp.json()
    assert len(keys) == 2
    names = [k["name"] for k in keys]
    assert "key-one" in names
    assert "key-two" in names

    # Ensure raw secret and key_hash are NEVER exposed in list response
    for k in keys:
        assert "key" not in k
        assert "key_hash" not in k
        assert "prefix" in k


def test_revoke_api_key(client: TestClient, create_account, db_session: Session):
    acc = create_account("charlie_keys@example.com")
    create_resp = client.post("/api-keys", headers=acc["headers"], json={"name": "to-delete"})
    key_id = create_resp.json()["id"]

    # Revoke
    del_resp = client.delete(f"/api-keys/{key_id}", headers=acc["headers"])
    assert del_resp.status_code == 204

    # GET /api-keys should no longer return it
    list_resp = client.get("/api-keys", headers=acc["headers"])
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 0

    # In DB, revoked_at is populated
    db_key = db_session.query(ApiKey).filter(ApiKey.id == key_id).first()
    assert db_key is not None
    assert db_key.revoked_at is not None


def test_api_key_auth_dependency(client: TestClient, create_account, db_session: Session):
    acc = create_account("dave_keys@example.com")
    create_resp = client.post("/api-keys", headers=acc["headers"], json={"name": "ingestion-key"})
    raw_key = create_resp.json()["key"]
    key_id = create_resp.json()["id"]

    # Valid key resolves account
    resolved_acc = get_api_key_account(x_api_key=raw_key, db=db_session)
    assert str(resolved_acc.id) == acc["id"]

    # Valid key via Authorization header
    resolved_acc_bearer = get_api_key_account(authorization=f"Bearer {raw_key}", db=db_session)
    assert str(resolved_acc_bearer.id) == acc["id"]

    # Invalid key raises 401
    with pytest.raises(Exception) as excinfo:
        get_api_key_account(x_api_key="whr_live_invalidkey1234567890", db=db_session)
    assert excinfo.value.status_code == 401

    # Revoked key raises 401
    client.delete(f"/api-keys/{key_id}", headers=acc["headers"])
    with pytest.raises(Exception) as excinfo:
        get_api_key_account(x_api_key=raw_key, db=db_session)
    assert excinfo.value.status_code == 401


def test_api_key_unauthenticated(client: TestClient):
    resp = client.get("/api-keys")
    assert resp.status_code == 401

    resp = client.post("/api-keys", json={"name": "anon"})
    assert resp.status_code == 401
