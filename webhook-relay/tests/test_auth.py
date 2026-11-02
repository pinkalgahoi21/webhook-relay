"""
Milestone 2 — Auth endpoint tests.

All tests run against a real PostgreSQL DB (savepoint-isolated via conftest).

Tests:
1. signup_creates_account: POST /auth/signup returns 201 with account data (no hash)
2. signup_duplicate_email: same email twice → 409
3. signup_short_password: password < 8 chars → 422 (Pydantic validation)
4. login_valid: correct credentials → 200 with access_token
5. login_wrong_password: correct email, wrong password → 401
6. login_unknown_email: non-existent email → 401
7. jwt_contains_account_id: decoded JWT sub == account UUID
8. dep_no_token: get_current_account dep raises 401 when Authorization missing
9. dep_expired_token: expired JWT → 401
10. dep_bad_signature: JWT with wrong secret → 401
"""

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import jwt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.config import settings
from app.deps import get_current_account


# ── Helpers ───────────────────────────────────────────────────────────────

def _signup(client: TestClient, email: str, password: str = "password123") -> dict:
    return client.post("/auth/signup", json={"email": email, "password": password})


def _login(client: TestClient, email: str, password: str = "password123"):
    return client.post("/auth/login", json={"email": email, "password": password})


# ── Signup tests ──────────────────────────────────────────────────────────

def test_signup_creates_account(client: TestClient) -> None:
    resp = _signup(client, "alice@example.com")
    assert resp.status_code == 201
    body = resp.json()
    assert body["email"] == "alice@example.com"
    assert "password_hash" not in body
    uuid.UUID(body["id"])  # must be valid UUID, raises ValueError otherwise
    assert "created_at" in body


def test_signup_duplicate_email(client: TestClient) -> None:
    _signup(client, "bob@example.com")
    resp = _signup(client, "bob@example.com")
    assert resp.status_code == 409


def test_signup_short_password(client: TestClient) -> None:
    resp = _signup(client, "charlie@example.com", password="short")
    assert resp.status_code == 422  # Pydantic validation error


def test_signup_invalid_email(client: TestClient) -> None:
    resp = _signup(client, "not-an-email", password="password123")
    assert resp.status_code == 422


# ── Login tests ───────────────────────────────────────────────────────────

def test_login_valid_credentials(client: TestClient) -> None:
    _signup(client, "dave@example.com")
    resp = _login(client, "dave@example.com")
    assert resp.status_code == 200
    body = resp.json()
    assert "access_token" in body
    assert body["token_type"] == "bearer"
    assert len(body["access_token"]) > 20  # not an empty token


def test_login_wrong_password(client: TestClient) -> None:
    _signup(client, "eve@example.com")
    resp = _login(client, "eve@example.com", password="wrongpassword")
    assert resp.status_code == 401


def test_login_unknown_email(client: TestClient) -> None:
    # Must not return 200 or distinguish from wrong password
    resp = _login(client, "nobody@example.com")
    assert resp.status_code == 401


# ── JWT content tests ─────────────────────────────────────────────────────

def test_jwt_contains_account_id(client: TestClient) -> None:
    """The 'sub' claim in the JWT must equal the account's UUID."""
    resp = _signup(client, "frank@example.com")
    account_id = resp.json()["id"]

    token = _login(client, "frank@example.com").json()["access_token"]
    payload = jwt.decode(
        token,
        settings.jwt_secret,
        algorithms=[settings.jwt_algorithm],
    )
    assert payload["sub"] == account_id
    assert "exp" in payload
    assert "iat" in payload


# ── Dependency unit tests (no HTTP layer needed) ───────────────────────────

def test_dep_no_authorization_header() -> None:
    """get_current_account raises 401 when Authorization header is absent."""
    with pytest.raises(HTTPException) as exc_info:
        get_current_account(authorization=None, db=MagicMock())
    assert exc_info.value.status_code == 401


def test_dep_malformed_authorization_header() -> None:
    """Bearer prefix missing → 401."""
    with pytest.raises(HTTPException) as exc_info:
        get_current_account(authorization="Basic abc123", db=MagicMock())
    assert exc_info.value.status_code == 401


def test_dep_expired_token() -> None:
    """Expired JWT → 401."""
    expired_token = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "iat": datetime.now(tz=timezone.utc) - timedelta(hours=2),
            "exp": datetime.now(tz=timezone.utc) - timedelta(hours=1),
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    with pytest.raises(HTTPException) as exc_info:
        get_current_account(
            authorization=f"Bearer {expired_token}", db=MagicMock()
        )
    assert exc_info.value.status_code == 401


def test_dep_wrong_secret() -> None:
    """JWT signed with a different secret → 401."""
    bad_token = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "exp": datetime.now(tz=timezone.utc) + timedelta(hours=1),
        },
        "completely-wrong-secret",
        algorithm="HS256",
    )
    with pytest.raises(HTTPException) as exc_info:
        get_current_account(
            authorization=f"Bearer {bad_token}", db=MagicMock()
        )
    assert exc_info.value.status_code == 401
