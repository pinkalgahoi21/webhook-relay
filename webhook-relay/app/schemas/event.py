"""
Pydantic schemas for event ingestion and querying.

- EventIngestRequest: Body for POST /events (accompanied by Idempotency-Key header).
- EventResponse: Standard event representation.
- EventDetailResponse: Includes associated delivery summary.
"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EventIngestRequest(BaseModel):
    type: str = Field(
        min_length=1,
        max_length=255,
        # The type is sent to receivers in the X-Webhook-Event header, so it must be printable
        # ASCII without spaces. Control or non-ASCII characters make every delivery fail in the
        # HTTP client (and trip the endpoint's circuit breaker).
        pattern=r"^[\x21-\x7E]+$",
        description="Event name/type dot-separated string (printable ASCII, no spaces)",
        examples=["payment.succeeded", "order.cancelled"],
    )
    payload: dict[str, Any] = Field(
        description="Arbitrary JSON payload of the event",
        examples=[{"order_id": "ord_123", "amount_cents": 4900, "currency": "usd"}],
    )


class EventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: str
    payload: dict[str, Any]
    idempotency_key: str
    created_at: datetime


class EventDetailResponse(EventResponse):
    delivery_count: int = 0
