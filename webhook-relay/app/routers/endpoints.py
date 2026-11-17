"""
Webhook endpoints router:
- POST /endpoints: Register a new webhook endpoint with SSRF validation
- GET /endpoints: List endpoints for the authenticated account
- GET /endpoints/{id}: Retrieve endpoint details
- PATCH /endpoints/{id}: Update endpoint URL, subscribed event types, or status
- DELETE /endpoints/{id}: Delete endpoint

Tenant isolation:
- All queries strictly enforce `account_id == current_account.id`.
- Foreign or nonexistent endpoint IDs return 404 (never 403).

Security:
- SSRF validation is enforced on creation and URL update.
- Webhook signing secret is encrypted with Fernet at rest.
- Plaintext signing secret is shown ONCE in POST response.
"""

import uuid
from datetime import datetime, timezone, timedelta
import redis

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.redis_client import get_redis
from app.deps import get_current_account
from app.models.account import Account
from app.models.endpoint import Endpoint
from app.schemas.endpoint import (
    EndpointCreateRequest,
    EndpointCreateResponse,
    EndpointResponse,
    EndpointUpdateRequest,
)
from app.security.encryption import encrypt_secret, generate_endpoint_secret
from app.security.ssrf import SSRFError, validate_url_ssrf

router = APIRouter(prefix="/endpoints", tags=["endpoints"])


def _with_breaker_state(endpoints: list[Endpoint]) -> list[EndpointResponse]:
    """Breaker state belongs to Redis; the database fields are not updated by workers."""
    responses = [EndpointResponse.model_validate(endpoint) for endpoint in endpoints]
    if not responses:
        return responses
    try:
        pipe = get_redis().pipeline(transaction=False)
        for endpoint in endpoints:
            pipe.get(f"cb:fail:{endpoint.id}")
            pipe.ttl(f"cb:open:{endpoint.id}")
        values = pipe.execute()
        for index, response in enumerate(responses):
            response.consecutive_failures = int(values[index * 2] or 0)
            ttl = values[index * 2 + 1]
            response.paused_until = datetime.now(timezone.utc) + timedelta(seconds=ttl) if ttl > 0 else None
    except redis.RedisError:
        pass  # Endpoint management remains available during a Redis outage.
    return responses


@router.post(
    "",
    response_model=EndpointCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new webhook endpoint",
)
def create_endpoint(
    body: EndpointCreateRequest,
    current_account: Account = Depends(get_current_account),
    db: Session = Depends(get_db),
) -> EndpointCreateResponse:
    """
    Register a webhook destination URL.

    - Validates the URL against SSRF rules (HTTPS only, resolves to public IP).
    - Generates a cryptographically random HMAC signing secret (`whsec_...`).
    - Encrypts the secret with Fernet before persisting.
    - Returns the plaintext secret once in the response body.
    """
    try:
        validate_url_ssrf(body.url, allow_local_receiver=settings.allow_local_receiver)
    except SSRFError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        )

    raw_secret = generate_endpoint_secret()
    secret_encrypted = encrypt_secret(raw_secret)

    endpoint = Endpoint(
        account_id=current_account.id,
        url=body.url,
        secret_encrypted=secret_encrypted,
        event_types=body.event_types,
        status="active",
    )
    db.add(endpoint)
    db.commit()
    db.refresh(endpoint)

    return EndpointCreateResponse(
        id=endpoint.id,
        url=endpoint.url,
        secret=raw_secret,
        event_types=endpoint.event_types,
        status=endpoint.status,
        created_at=endpoint.created_at,
        updated_at=endpoint.updated_at,
    )


@router.get(
    "",
    response_model=list[EndpointResponse],
    summary="List all registered endpoints",
)
def list_endpoints(
    current_account: Account = Depends(get_current_account),
    db: Session = Depends(get_db),
) -> list[EndpointResponse]:
    """
    List all webhook endpoints owned by the authenticated account.
    """
    endpoints = (
        db.query(Endpoint)
        .filter(Endpoint.account_id == current_account.id)
        .order_by(Endpoint.created_at.desc())
        .all()
    )
    return _with_breaker_state(endpoints)


@router.get(
    "/{id}",
    response_model=EndpointResponse,
    summary="Get endpoint details",
)
def get_endpoint(
    id: uuid.UUID,
    current_account: Account = Depends(get_current_account),
    db: Session = Depends(get_db),
) -> EndpointResponse:
    """
    Retrieve details for a single endpoint.

    Returns 404 if the endpoint does not exist or belongs to another tenant.
    """
    endpoint = (
        db.query(Endpoint)
        .filter(
            Endpoint.id == id,
            Endpoint.account_id == current_account.id,
        )
        .first()
    )
    if endpoint is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Endpoint not found",
        )
    return _with_breaker_state([endpoint])[0]


@router.patch(
    "/{id}",
    response_model=EndpointResponse,
    summary="Update endpoint configuration",
)
def update_endpoint(
    id: uuid.UUID,
    body: EndpointUpdateRequest,
    current_account: Account = Depends(get_current_account),
    db: Session = Depends(get_db),
) -> Endpoint:
    """
    Update endpoint destination URL, event subscriptions, or active status.

    If the URL is modified, SSRF validation is enforced on the new destination.
    Returns 404 if the endpoint does not exist or belongs to another tenant.
    """
    endpoint = (
        db.query(Endpoint)
        .filter(
            Endpoint.id == id,
            Endpoint.account_id == current_account.id,
        )
        .first()
    )
    if endpoint is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Endpoint not found",
        )

    if body.url is not None:
        try:
            validate_url_ssrf(body.url, allow_local_receiver=settings.allow_local_receiver)
        except SSRFError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            )
        endpoint.url = body.url

    if body.event_types is not None:
        endpoint.event_types = body.event_types

    if body.status is not None:
        endpoint.status = body.status

    endpoint.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(endpoint)
    return endpoint


@router.delete(
    "/{id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an endpoint",
)
def delete_endpoint(
    id: uuid.UUID,
    current_account: Account = Depends(get_current_account),
    db: Session = Depends(get_db),
) -> None:
    """
    Permanently delete an endpoint and its subscriptions.

    Returns 404 if the endpoint does not exist or belongs to another tenant.
    """
    endpoint = (
        db.query(Endpoint)
        .filter(
            Endpoint.id == id,
            Endpoint.account_id == current_account.id,
        )
        .first()
    )
    if endpoint is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Endpoint not found",
        )

    db.delete(endpoint)
    db.commit()



