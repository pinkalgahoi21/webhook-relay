"""
FastAPI shared dependencies.

get_current_account:
  - Reads the Authorization: Bearer <token> header (JWT).
  - Verifies the JWT signature and expiry.
  - Looks up the Account in the DB.
  - Returns the Account ORM object, or raises HTTP 401.

get_api_key_account:
  - Reads Authorization: Bearer <key> or X-API-Key: <key>.
  - Computes SHA-256 hash of the raw API key.
  - Looks up active ApiKey in PostgreSQL (revoked_at is None).
  - Returns the associated Account, or raises HTTP 401.

get_api_key_and_account:
  - Like get_api_key_account but returns (ApiKey, Account) so callers can use
    api_key.id (never the raw key) as the rate-limit bucket identifier.

Why raise 401 (not 403)?
  401 means "not authenticated" (no valid credential).
  403 means "authenticated but not authorized" (valid credential, wrong permission).
  A missing/invalid credential means we don't know who you are -> 401.
"""

import uuid

import jwt
from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.models.account import Account
from app.models.api_key import ApiKey
from app.security.api_keys import hash_api_key
from app.security.jwt import decode_access_token

_CREDENTIALS_EXCEPTION = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Could not validate credentials",
    headers={"WWW-Authenticate": "Bearer"},
)

_API_KEY_EXCEPTION = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Invalid or revoked API key",
    headers={"WWW-Authenticate": "Bearer"},
)


def get_current_account(
    authorization: str | None = Header(default=None, alias="Authorization"),
    db: Session = Depends(get_db),
) -> Account:
    """
    FastAPI dependency: parse the Bearer JWT token, verify it, and return
    the authenticated Account.

    Raises HTTP 401 if:
    - Authorization header is missing or not "Bearer <token>"
    - Token is expired or has an invalid signature
    - The account_id in the token does not exist in the DB
    """
    if authorization is None or not authorization.startswith("Bearer "):
        raise _CREDENTIALS_EXCEPTION

    token = authorization.removeprefix("Bearer ")

    try:
        account_id_str = decode_access_token(token)
        account_id = uuid.UUID(account_id_str)
    except (jwt.InvalidTokenError, ValueError):
        raise _CREDENTIALS_EXCEPTION

    account = db.get(Account, account_id)
    if account is None:
        raise _CREDENTIALS_EXCEPTION

    return account


def _resolve_raw_api_key(
    authorization: str | None,
    x_api_key: str | None,
) -> str | None:
    """Extract the raw API key string from whichever header was provided."""
    if isinstance(x_api_key, str) and x_api_key.strip():
        return x_api_key.strip()
    if isinstance(authorization, str) and authorization.startswith("Bearer whr_"):
        return authorization.removeprefix("Bearer ").strip()
    return None


def _lookup_api_key_record(raw_key: str, db: Session) -> tuple[ApiKey, Account]:
    """Hash the raw key, look it up in DB, and return (api_key, account)."""
    key_hash = hash_api_key(raw_key)
    api_key = (
        db.query(ApiKey)
        .filter(
            ApiKey.key_hash == key_hash,
            ApiKey.revoked_at.is_(None),
        )
        .first()
    )
    if api_key is None or api_key.account is None:
        raise _API_KEY_EXCEPTION
    return api_key, api_key.account


def _lookup_api_key(raw_key: str, db: Session) -> Account:
    """Hash the raw key, look it up in DB, and return the associated account."""
    _, account = _lookup_api_key_record(raw_key, db)
    return account


def get_api_key_account(
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    db: Session = Depends(get_db),
) -> Account:
    """
    FastAPI dependency: authenticate machine-to-machine requests via API key.
    Accepts API key via 'X-API-Key: whr_live_...' or 'Authorization: Bearer whr_live_...'.

    Raises HTTP 401 if key is missing, invalid, or revoked.
    """
    raw_key = _resolve_raw_api_key(authorization, x_api_key)
    if not raw_key:
        raise _API_KEY_EXCEPTION
    return _lookup_api_key(raw_key, db)


def get_api_key_and_account(
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    db: Session = Depends(get_db),
) -> tuple[ApiKey, Account]:
    """
    FastAPI dependency: authenticate machine-to-machine requests via API key.
    Validates key against DB BEFORE returning, so invalid keys raise 401
    prior to any rate-limiting or endpoint logic.

    Returns:
        (api_key, account)
    """
    raw_key = _resolve_raw_api_key(authorization, x_api_key)
    if not raw_key:
        raise _API_KEY_EXCEPTION
    return _lookup_api_key_record(raw_key, db)