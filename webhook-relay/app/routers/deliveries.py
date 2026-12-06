"""
Deliveries router:
- GET /deliveries: List deliveries with optional status filter (JWT authenticated)
- GET /deliveries/{id}/attempts: List all execution attempts for a delivery
- POST /deliveries/{id}/replay: Replay a dead delivery by resetting it to pending

Tenant isolation:
- All deliveries are strictly scoped to events owned by the authenticated account.
- Nonexistent or foreign IDs return HTTP 404.
"""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from sqlalchemy import func

from app.db import get_db
from app.deps import get_current_account
from app.models.account import Account
from app.models.delivery import Delivery, DeliveryAttempt
from app.models.event import Event
from app.schemas.delivery import DeliveryAttemptResponse, DeliveryResponse

router = APIRouter(prefix="/deliveries", tags=["deliveries"])


@router.get("/summary", response_model=dict[str, int])
def delivery_summary(
    current_account: Account = Depends(get_current_account),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    counts = dict.fromkeys(("pending", "in_flight", "succeeded", "dead"), 0)
    rows = (db.query(Delivery.status, func.count(Delivery.id))
            .join(Delivery.event).filter(Event.account_id == current_account.id)
            .group_by(Delivery.status).all())
    counts.update(dict(rows))
    return counts


@router.get(
    "",
    response_model=list[DeliveryResponse],
    summary="List delivery tasks",
)
def list_deliveries(
    status_filter: str | None = Query(default=None, alias="status", description="Filter by status: pending, in_flight, succeeded, dead"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    event_id: uuid.UUID | None = Query(default=None),
    current_account: Account = Depends(get_current_account),
    db: Session = Depends(get_db),
) -> list[Delivery]:
    """
    List webhook deliveries owned by the authenticated tenant.
    """
    query = (
        db.query(Delivery)
        .join(Delivery.event)
        .filter(Event.account_id == current_account.id)
    )

    if status_filter:
        query = query.filter(Delivery.status == status_filter)
    if event_id is not None:
        query = query.filter(Delivery.event_id == event_id)

    return (
        query.order_by(Delivery.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )


@router.get(
    "/{id}/attempts",
    response_model=list[DeliveryAttemptResponse],
    summary="List delivery execution attempts",
)
def get_delivery_attempts(
    id: uuid.UUID,
    current_account: Account = Depends(get_current_account),
    db: Session = Depends(get_db),
) -> list[DeliveryAttempt]:
    """
    Retrieve all attempt records for a specific delivery.

    Returns 404 if the delivery does not exist or belongs to another tenant.
    """
    delivery = (
        db.query(Delivery)
        .join(Delivery.event)
        .filter(
            Delivery.id == id,
            Event.account_id == current_account.id,
        )
        .first()
    )

    if delivery is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Delivery not found",
        )

    attempts = (
        db.query(DeliveryAttempt)
        .filter(DeliveryAttempt.delivery_id == id)
        # started_at first: replay resets attempt_count, so attempt_no alone repeats (1,1,2,2..)
        .order_by(DeliveryAttempt.started_at.asc(), DeliveryAttempt.attempt_no.asc())
        .all()
    )
    return attempts


@router.post(
    "/{id}/replay",
    response_model=DeliveryResponse,
    summary="Replay a dead delivery",
)
def replay_delivery(
    id: uuid.UUID,
    current_account: Account = Depends(get_current_account),
    db: Session = Depends(get_db),
) -> Delivery:
    """
    Manually replay an exhausted / dead delivery.

    - Delivery must be in 'dead' status (returns 400 otherwise).
    - Resets status to 'pending', resets attempt_count to 0, and sets next_attempt_at to now.
    """
    delivery = (
        db.query(Delivery)
        .join(Delivery.event)
        .filter(
            Delivery.id == id,
            Event.account_id == current_account.id,
        )
        .with_for_update(of=Delivery)
        .populate_existing()
        .first()
    )

    if delivery is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Delivery not found",
        )

    if delivery.status != "dead":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Only dead deliveries can be replayed; current status is '{delivery.status}'",
        )

    now = datetime.now(timezone.utc)
    delivery.status = "pending"
    delivery.claim_token = None
    delivery.attempt_count = 0
    delivery.next_attempt_at = now
    delivery.lease_until = None
    delivery.last_error = None
    delivery.updated_at = now

    db.commit()
    db.refresh(delivery)
    return delivery
