"""
Events router:
- POST /events: Ingest a new event using API Key + Idempotency-Key header.
  Returns HTTP 202 Accepted on new ingestion, HTTP 200 OK on idempotent re-submission.
  Rate-limited per API key using Redis fixed-window counter.
- GET /events: List ingested events for the tenant (JWT authenticated).
- GET /events/{id}: Retrieve detailed event info including delivery count (JWT authenticated).

Tenant isolation:
- All queries strictly filter by `account_id == current_account.id`.
- Unauthorized / foreign IDs return HTTP 404.
"""

import json
import time
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_api_key_and_account, get_current_account
from app.config import settings
from app.metrics import EVENTS_INGESTED_TOTAL, event_type_label
from app.models.account import Account
from app.models.api_key import ApiKey
from app.models.event import Event
from app.redis_client import get_redis
from app.schemas.event import EventDetailResponse, EventIngestRequest, EventResponse
from app.services.ingestion import ingest_event
from app.services.rate_limiter import RateLimitExceeded, check_rate_limit

router = APIRouter(prefix="/events", tags=["events"])


@router.post(
    "",
    response_model=EventResponse,
    summary="Ingest an event for asynchronous delivery",
    responses={
        202: {"description": "Event accepted and scheduled for delivery"},
        200: {"description": "Duplicate event replayed via idempotency key"},
        409: {"description": "Idempotency key reuse with different payload/type"},
        429: {"description": "Rate limit exceeded for this API key"},
    },
)
def ingest_event_endpoint(
    body: EventIngestRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    key_and_account: tuple[ApiKey, Account] = Depends(get_api_key_and_account),
    db: Session = Depends(get_db),
) -> Response:
    """
    Ingest a new event.

    - Authenticated via API key (`X-API-Key: whr_...` or `Authorization: Bearer whr_...`).
      The API key is strictly verified against DB before rate limiting runs.
    - Requires an `Idempotency-Key` header.
    - Rate-limited: HTTP 429 when the per-key fixed-window budget is exhausted.
    - Idempotent: Sending the same key with the same payload returns the existing
      event with HTTP 200. Sending the same key with a different payload returns HTTP 409.
    - The event and all fan-out delivery records are persisted in a single transaction.
    """
    api_key, current_account = key_and_account

    # ── Rate limiting ──────────────────────────────────────────────────────
    # Use the verified ApiKey ID as the Redis bucket identifier.
    # The API key was already authenticated in DB by the dependency.
    # If Redis is unavailable, check_rate_limit fails open to ensure zero loss.
    r = get_redis()
    try:
        check_rate_limit(r, identifier=str(api_key.id))
    except RateLimitExceeded as exc:
        EVENTS_INGESTED_TOTAL.labels(event_type=event_type_label(body.type), status="rate_limited").inc()
        # Seconds until the current fixed window ends (not the full window length).
        retry_after = exc.window - (int(time.time()) % exc.window)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit exceeded: {exc.count}/{exc.limit} requests in {exc.window}s window",
            headers={"Retry-After": str(retry_after)},
        )

    # ── Idempotency key validation ─────────────────────────────────────────
    key = idempotency_key.strip()
    if not key:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Idempotency-Key header cannot be empty",
        )

    if len(key) > 255:  # events.idempotency_key is VARCHAR(255)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Idempotency-Key must be at most 255 characters",
        )

    payload_bytes = len(json.dumps(body.payload, separators=(",", ":")).encode("utf-8"))
    if payload_bytes > settings.max_event_payload_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"Event payload too large ({payload_bytes} bytes; limit {settings.max_event_payload_bytes})",
        )

    event, is_created = ingest_event(
        db=db,
        account_id=current_account.id,
        event_type=body.type,
        payload=body.payload,
        idempotency_key=key,
    )

    metric_status = "accepted" if is_created else "duplicate"
    EVENTS_INGESTED_TOTAL.labels(event_type=event_type_label(body.type), status=metric_status).inc()

    content = EventResponse.model_validate(event).model_dump(mode="json")
    status_code = status.HTTP_202_ACCEPTED if is_created else status.HTTP_200_OK
    return JSONResponse(status_code=status_code, content=content)


@router.get(
    "",
    response_model=list[EventResponse],
    summary="List ingested events",
)
def list_events(
    type: str | None = Query(default=None, description="Filter by event type"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_account: Account = Depends(get_current_account),
    db: Session = Depends(get_db),
) -> list[Event]:
    """
    List events owned by the authenticated account.
    """
    query = db.query(Event).filter(Event.account_id == current_account.id)
    if type:
        query = query.filter(Event.type == type)

    return query.order_by(Event.created_at.desc()).offset(offset).limit(limit).all()


@router.get(
    "/{id}",
    response_model=EventDetailResponse,
    summary="Get event details",
)
def get_event(
    id: uuid.UUID,
    current_account: Account = Depends(get_current_account),
    db: Session = Depends(get_db),
) -> EventDetailResponse:
    """
    Retrieve event metadata and delivery summary.

    Returns 404 if not found or owned by another tenant.
    """
    event = (
        db.query(Event)
        .filter(
            Event.id == id,
            Event.account_id == current_account.id,
        )
        .first()
    )
    if event is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event not found",
        )

    return EventDetailResponse(
        id=event.id,
        type=event.type,
        payload=event.payload,
        idempotency_key=event.idempotency_key,
        created_at=event.created_at,
        delivery_count=len(event.deliveries),
    )
