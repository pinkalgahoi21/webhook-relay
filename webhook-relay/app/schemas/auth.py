"""
Pydantic v2 request/response schemas for auth endpoints.

Separation of concerns:
- SignupRequest / LoginRequest: what the client sends (validated input).
- TokenResponse: what we return (the JWT + metadata).
- AccountResponse: safe account representation (no password_hash!).

Pydantic v2 note: `model_config = ConfigDict(from_attributes=True)` replaces
the old `class Config: orm_mode = True`.  It lets Pydantic read attributes
from SQLAlchemy ORM objects (not just dicts).
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, field_validator


def _normalize_email(v: str) -> str:
    # email-validator keeps the local part's case, so "Alice@x.com" and "alice@x.com" used to
    # register as two accounts. Store and look up lowercase.
    return v.strip().lower()


class SignupRequest(BaseModel):
    email: EmailStr
    password: str

    @field_validator("email")
    @classmethod
    def normalize_email(cls, v: str) -> str:
        return _normalize_email(v)

    @field_validator("password")
    @classmethod
    def password_min_length(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        return v


class LoginRequest(BaseModel):
    email: EmailStr
    password: str

    @field_validator("email")
    @classmethod
    def normalize_email(cls, v: str) -> str:
        return _normalize_email(v)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class AccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    created_at: datetime


class RequestOtpRequest(BaseModel):
    email: EmailStr
    password: str

    @field_validator("email")
    @classmethod
    def normalize_email(cls, v: str) -> str:
        return _normalize_email(v)

    @field_validator("password")
    @classmethod
    def password_min_length(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        return v


class RequestOtpResponse(BaseModel):
    message: str
    email: str
    dev_otp: str | None = None


class VerifyOtpSignupRequest(BaseModel):
    email: EmailStr
    password: str
    otp: str

    @field_validator("email")
    @classmethod
    def normalize_email(cls, v: str) -> str:
        return _normalize_email(v)

    @field_validator("password")
    @classmethod
    def password_min_length(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        return v

    @field_validator("otp")
    @classmethod
    def validate_otp(cls, v: str) -> str:
        v = v.strip()
        if len(v) != 6 or not v.isdigit():
            raise ValueError("OTP must be a 6-digit numeric code")
        return v

