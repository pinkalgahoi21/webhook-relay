"""
API key management router:
- POST /api-keys: Create a new API key (returns plaintext key once)
- GET /api-keys: List active API keys for the authenticated account
- DELETE /api-keys/{id}: Revoke an API key

Tenant isolation:
- All queries strictly filter by `account_id == current_account.id`.
- If an account attempts to access or delete another account's key,
  the server returns 404 (not 403) so resource IDs cannot be probed.
"""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_account
from app.models.account import Account
from app.models.api_key import ApiKey
from app.schemas.api_key import ApiKeyCreateRequest, ApiKeyCreateResponse, ApiKeyResponse
from app.security.api_keys import generate_api_key

router = APIRouter(prefix="/api-keys", tags=["api-keys"])


@router.post(
    "",
    response_model=ApiKeyCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new API key",
)
def create_api_key(
    body: ApiKeyCreateRequest,
    current_account: Account = Depends(get_current_account),
    db: Session = Depends(get_db),
) -> ApiKeyCreateResponse:
    """
    Generate and store a new API key for event ingestion.

    Security:
    - The raw API key (`whr_live_...`) is returned in this response ONLY.
    - Only the SHA-256 hash and a 14-char prefix are stored in PostgreSQL.
    """
    raw_key, prefix, key_hash = generate_api_key()

    api_key = ApiKey(
        account_id=current_account.id,
        name=body.name,
        prefix=prefix,
        key_hash=key_hash,
    )
    db.add(api_key)
    db.commit()
    db.refresh(api_key)

    return ApiKeyCreateResponse(
        id=api_key.id,
        name=api_key.name,
        prefix=api_key.prefix,
        key=raw_key,
        created_at=api_key.created_at,
    )


@router.get(
    "",
    response_model=list[ApiKeyResponse],
    summary="List active API keys",
)
def list_api_keys(
    current_account: Account = Depends(get_current_account),
    db: Session = Depends(get_db),
) -> list[ApiKey]:
    """
    List all active (non-revoked) API keys belonging to the authenticated account.
    """
    keys = (
        db.query(ApiKey)
        .filter(
            ApiKey.account_id == current_account.id,
            ApiKey.revoked_at.is_(None),
        )
        .order_by(ApiKey.created_at.desc())
        .all()
    )
    return keys


@router.delete(
    "/{id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke an API key",
)
def revoke_api_key(
    id: uuid.UUID,
    current_account: Account = Depends(get_current_account),
    db: Session = Depends(get_db),
) -> None:
    """
    Revoke an API key by setting `revoked_at = utcnow()`.

    Returns 404 if the key does not exist or belongs to another account.
    """
    api_key = (
        db.query(ApiKey)
        .filter(
            ApiKey.id == id,
            ApiKey.account_id == current_account.id,
        )
        .first()
    )

    if api_key is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="API key not found",
        )

    if api_key.revoked_at is None:
        api_key.revoked_at = datetime.now(timezone.utc)
        db.commit()
