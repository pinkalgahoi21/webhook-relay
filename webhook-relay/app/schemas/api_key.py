"""
Pydantic schemas for API key management.

- ApiKeyCreateRequest: Input to POST /api-keys.
- ApiKeyCreateResponse: Output of POST /api-keys (includes plain key shown ONCE).
- ApiKeyResponse: Output of GET /api-keys (safe prefix only, no key or hash).
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ApiKeyCreateRequest(BaseModel):
    name: str = Field(
        min_length=1,
        max_length=100,
        description="Human-readable label for the API key",
        examples=["production-backend", "ci-testing"],
    )


class ApiKeyCreateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    prefix: str
    key: str = Field(description="Full plaintext API key. Shown ONCE; store securely.")
    created_at: datetime


class ApiKeyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    prefix: str
    created_at: datetime
    revoked_at: datetime | None = None
