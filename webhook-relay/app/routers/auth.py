"""
Auth router: POST /auth/signup, POST /auth/login.

Router is thin: it only handles HTTP concerns (parsing request, building
response, status codes).  All business logic lives in services or security/.

Idempotency note: signup is NOT idempotent by design.  Posting the same
email twice returns 409 (email already registered).  This is intentional —
account creation is a one-time action.
"""

import secrets
import redis
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.admission import login_quota
from app.db import get_db
from app.models.account import Account
from app.redis_client import get_redis
from app.schemas.auth import (
    AccountResponse,
    LoginRequest,
    SignupRequest,
    TokenResponse,
    RequestOtpRequest,
    RequestOtpResponse,
    VerifyOtpSignupRequest,
)
from app.security.jwt import create_access_token
from app.security.passwords import hash_password, verify_password
from app.services.email import send_otp_email
from app.services.rate_limiter import check_rate_limit, RateLimitExceeded

router = APIRouter(prefix="/auth", tags=["auth"])


def _otp_rate_limit(r, email: str, action: str, limit: int) -> None:
    try:
        check_rate_limit(r, identifier=f"otp:{action}:{email}", limit=limit,
                         window_seconds=600, fail_open=False)
    except RateLimitExceeded:
        raise HTTPException(429, "Too many verification requests. Please try again later.",
                            headers={"Retry-After": "600"})
    except redis.RedisError:
        raise HTTPException(503, "Verification service unavailable. Please try again later.")


@router.post(
    "/request-otp",
    response_model=RequestOtpResponse,
    summary="Request a 6-digit OTP verification code for new account creation",
)
def request_signup_otp(body: RequestOtpRequest, db: Session = Depends(get_db)) -> RequestOtpResponse:
    """
    Generate and deliver a 6-digit verification code before creating a new account.
    Checks if email already exists (returns 409).
    Stores OTP in Redis with 10-minute expiration.
    In development mode, returns dev_otp in the response body and prints to server console.
    """
    existing = db.query(Account).filter(Account.email == body.email).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered. Please log in directly.",
        )

    otp = f"{secrets.randbelow(900000) + 100000}"

    r = get_redis()
    _otp_rate_limit(r, body.email, "send", 3)
    try:
        r.setex(f"otp:signup:{body.email}", 600, otp)
    except redis.RedisError:
        raise HTTPException(503, "Verification service unavailable. Please try again later.")

    # Dispatch email (or fallback to console simulation if SMTP is unconfigured)
    sent = send_otp_email(body.email, otp)
    if not sent and settings.app_env.lower() not in ("development", "dev", "test"):
        raise HTTPException(503, "Unable to send verification email. Please try again later.")

    dev_otp = otp if settings.app_env.lower() in ("development", "dev", "test") else None
    return RequestOtpResponse(
        message=f"Verification code sent to {body.email}",
        email=body.email,
        dev_otp=dev_otp,
    )


@router.post(
    "/verify-otp",
    response_model=AccountResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Verify OTP and complete account creation",
)
def verify_signup_otp(body: VerifyOtpSignupRequest, db: Session = Depends(get_db)) -> Account:
    """
    Verify the 6-digit OTP code and create the account.
    Existing accounts do not need this; they authenticate directly via POST /auth/login.
    """
    r = get_redis()
    _otp_rate_limit(r, body.email, "verify", 5)
    try:
        stored_otp = r.get(f"otp:signup:{body.email}")
    except redis.RedisError:
        raise HTTPException(503, "Verification service unavailable. Please try again later.")

    if not stored_otp:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification code has expired or was not requested. Please request a new code.",
        )

    if isinstance(stored_otp, bytes):
        stored_otp = stored_otp.decode()
    if not secrets.compare_digest(stored_otp, body.otp):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid verification code. Please check and try again.",
        )

    account = Account(
        email=body.email,
        password_hash=hash_password(body.password),
    )
    db.add(account)
    try:
        db.commit()
        db.refresh(account)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    # Clean up verified OTP
    try:
        r.delete(f"otp:signup:{body.email}")
    except Exception:
        pass

    return account



@router.post(
    "/signup",
    response_model=AccountResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new account",
)
def signup(body: SignupRequest, db: Session = Depends(get_db)) -> Account:
    """
    Register a new account.

    - Hashes the password with Argon2id before storing.
    - Returns 409 if the email is already registered (UNIQUE constraint).
    - Returns the account object (without the password hash).
    """
    if settings.app_env.lower() not in ("development", "dev", "test"):
        raise HTTPException(403, "Email verification required. Use /auth/request-otp and /auth/verify-otp.")
    account = Account(
        email=body.email,
        password_hash=hash_password(body.password),
    )
    db.add(account)
    try:
        db.commit()
        db.refresh(account)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )
    return account


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Authenticate and receive a JWT",
)
def login(body: LoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    """
    Authenticate with email + password, return a signed JWT.

    Security: We always run the password hash comparison even when the
    account doesn't exist.  This prevents timing-based user enumeration:
    if we returned immediately on "email not found", an attacker could
    distinguish "wrong email" from "wrong password" by measuring response
    time (hash comparison takes ~100ms with Argon2id).

    Returns 401 for both "no such account" and "wrong password" — same
    error, same timing.
    """
    login_quota("account", body.email, settings.login_account_limit)
    account = db.query(Account).filter(Account.email == body.email).first()

    # Always verify — even against a dummy hash — to prevent timing attacks.
    stored_hash = account.password_hash if account else _DUMMY_HASH
    password_ok = verify_password(body.password, stored_hash)

    if account is None or not password_ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return TokenResponse(access_token=create_access_token(str(account.id)))


# A pre-computed Argon2id hash of a dummy string used as a decoy when
# the account is not found, ensuring constant-time behavior.
# This hash is intentionally invalid for any real password.
_DUMMY_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=4$"
    "c29tZXNhbHRzb21lc2FsdA$"
    "X5DCwOkEASA3XoRBvT7RAQAAAAAAAAAAAAAAAAAAAAA"
)
