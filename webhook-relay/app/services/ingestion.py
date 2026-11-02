"""
Event ingestion service:
- Validates and enforces idempotency per tenant via UNIQUE(account_id, idempotency_key).
- Handles fan-out to matching active endpoints.
- Writes the event row and ALL delivery rows in ONE atomic database transaction.

Idempotency rules:
- Same key + identical payload & type: returns existing event (is_created=False).
- Same key + differing payload or type: raises HTTP 409 Conflict.
- Race conditions: caught via IntegrityError on unique constraint and safely resolved.
"""

import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.delivery import Delivery
from app.models.endpoint import Endpoint
from app.models.event import Event


def ingest_event(
    db: Session,
    account_id: uuid.UUID,
    event_type: str,
    payload: dict[str, Any],
    idempotency_key: str,
) -> tuple[Event, bool]:
    """
    Ingest a new event and fan-out delivery records atomically.

    Returns:
        tuple[Event, bool]: (event, is_newly_created)

    Raises:
        HTTPException(409): If the idempotency key was previously used with different data.
    """
    # 1. Fast path: check if idempotency key was already consumed
    existing = (
        db.query(Event)
        .filter(
            Event.account_id == account_id,
            Event.idempotency_key == idempotency_key,
        )
        .first()
    )

    if existing is not None:
        if existing.type != event_type or existing.payload != payload:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency key reuse with differing payload or event type",
            )
        return existing, False

    # 2. Find all active endpoints for this account
    endpoints = (
        db.query(Endpoint)
        .filter(
            Endpoint.account_id == account_id,
            Endpoint.status == "active",
        )
        .all()
    )

    # Filter endpoints subscribed to this event type (empty list = wildcard subscription)
    matched_endpoints = [
        ep for ep in endpoints
        if not ep.event_types or event_type in ep.event_types
    ]

    # 3. Create the event and its delivery rows in ONE transaction
    # The unique-constraint violation of a concurrent duplicate surfaces at flush()
    # (the second INSERT blocks until the first transaction commits), so flush,
    # add_all and commit must ALL sit inside the try block.
    try:
        event = Event(
            account_id=account_id,
            type=event_type,
            payload=payload,
            idempotency_key=idempotency_key,
        )
        db.add(event)
        db.flush()  # Generates event.id without committing outer transaction

        if matched_endpoints:
            db.add_all(
                [
                    Delivery(
                        event_id=event.id,
                        endpoint_id=ep.id,
                        status="pending",
                        attempt_count=0,
                    )
                    for ep in matched_endpoints
                ]
            )

        db.commit()
        db.refresh(event)
        return event, True
    except IntegrityError:
        db.rollback()
        # Concurrent request with same idempotency key committed while we were processing
        winner = (
            db.query(Event)
            .filter(
                Event.account_id == account_id,
                Event.idempotency_key == idempotency_key,
            )
            .first()
        )
        if winner is not None:
            if winner.type != event_type or winner.payload != payload:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Idempotency key reuse with differing payload or event type",
                )
            return winner, False
        raise