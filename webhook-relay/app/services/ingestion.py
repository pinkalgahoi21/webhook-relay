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

import math
import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.delivery import Delivery
from app.models.endpoint import Endpoint
from app.models.event import Event


def json_values_equal(left: Any, right: Any) -> bool:
    """
    Compare two decoded JSON values with strict type separation between
    booleans and numbers.

    Contract:
    - Booleans only match booleans (`True != 1`, `False != 0`, recursively).
    - Numbers (`int` / `float`, excluding `bool`) follow RFC 8259 and PostgreSQL
      JSONB numeric equality (`1 == 1.0`, `0 == 0.0`).
    - Strings, null (`None`), arrays (order-significant), and objects
      (key-order-independent; missing key != explicit null) must match their
      corresponding JSON kinds recursively.
    """
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left is right

    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        if isinstance(left, float) and not math.isfinite(left):
            return False
        if isinstance(right, float) and not math.isfinite(right):
            return False
        return left == right

    if type(left) is not type(right):
        return False

    if isinstance(left, dict):
        if left.keys() != right.keys():
            return False
        return all(json_values_equal(left[k], right[k]) for k in left)

    if isinstance(left, list):
        if len(left) != len(right):
            return False
        return all(json_values_equal(a, b) for a, b in zip(left, right))

    return left == right


def _ensure_idempotent_match(existing: Event, event_type: str, payload: dict[str, Any]) -> None:
    if existing.type != event_type or not json_values_equal(existing.payload, payload):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency key reuse with differing payload or event type",
        )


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
        _ensure_idempotent_match(existing, event_type, payload)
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
                        account_id=account_id,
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
            _ensure_idempotent_match(winner, event_type, payload)
            return winner, False
        raise