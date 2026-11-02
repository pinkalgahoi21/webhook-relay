"""
Pydantic schemas for webhook endpoint registration and management.

- EndpointCreateRequest: Input to POST /endpoints.
- EndpointUpdateRequest: Input to PATCH /endpoints/{id}.
- EndpointCreateResponse: Output of POST /endpoints (includes plain signing secret shown ONCE).
- EndpointResponse: Output of GET/PATCH /endpoints (no secret exposed).
"""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

# endpoints.url is VARCHAR(2048); events.type is VARCHAR(255). Validate here so oversized
# input becomes a 422 instead of a database error (HTTP 500).
EventTypeName = Annotated[str, Field(min_length=1, max_length=255)]


class EndpointCreateRequest(BaseModel):
    url: str = Field(
        ...,
        max_length=2048,
        description="HTTPS destination URL for webhook delivery",
        examples=["https://api.example.com/webhooks"],
    )
    event_types: list[EventTypeName] = Field(
        default_factory=list,
        max_length=100,
        description="List of event types this endpoint subscribes to. Empty list means all events.",
        examples=[["order.created", "order.refunded"]],
    )


class EndpointUpdateRequest(BaseModel):
    url: str | None = Field(
        default=None,
        max_length=2048,
        description="Updated HTTPS destination URL",
    )
    event_types: list[EventTypeName] | None = Field(
        default=None,
        max_length=100,
        description="Updated list of event types",
    )
    status: str | None = Field(
        default=None,
        pattern="^(active|disabled)$",
        description="Endpoint status: 'active' or 'disabled'",
    )


class EndpointCreateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    url: str
    secret: str = Field(description="Plaintext signing secret (whsec_...). Shown ONCE; store securely.")
    event_types: list[str]
    status: str
    created_at: datetime
    updated_at: datetime


class EndpointResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    url: str
    event_types: list[str]
    status: str
    consecutive_failures: int
    paused_until: datetime | None = None
    created_at: datetime
    updated_at: datetime
