"""
Pydantic schemas for Delivery querying, replay, and attempt audit logs.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class DeliveryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    event_id: uuid.UUID
    endpoint_id: uuid.UUID
    status: str
    attempt_count: int
    next_attempt_at: datetime
    last_error: str | None = None
    created_at: datetime
    updated_at: datetime


class DeliveryAttemptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    delivery_id: uuid.UUID
    attempt_no: int
    started_at: datetime
    duration_ms: int | None = None
    response_status: int | None = None
    error: str | None = None
