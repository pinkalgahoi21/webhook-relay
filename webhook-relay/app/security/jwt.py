"""
JWT creation and verification using PyJWT.

JWT structure reminder:
  header.payload.signature
  - header: {"alg": "HS256", "typ": "JWT"}
  - payload: {"sub": "<account_id>", "iat": <issued_at>, "exp": <expiry>}
  - signature: HMAC-SHA256(base64url(header) + "." + base64url(payload), secret)

Why HS256 (symmetric)?
  In the MVP there is one service that both issues and verifies tokens.
  HS256 is simpler — no key pair to manage.  RS256 (asymmetric) would be
  needed if another service needed to verify tokens without sharing the secret.

Security notes:
  - We never put the account email or any sensitive data in the payload.
    JWT payloads are base64-encoded, NOT encrypted.  Anyone can decode them.
  - We always check `exp` (PyJWT does this by default).
  - The secret comes from Settings, never hardcoded.
"""

from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

from app.config import settings


def create_access_token(account_id: str) -> str:
    """
    Create a signed JWT containing the account_id as the subject claim.

    Args:
        account_id: The UUID of the authenticated account (as a string).

    Returns:
        Encoded JWT string.
    """
    now = datetime.now(tz=timezone.utc)
    payload: dict[str, Any] = {
        "sub": account_id,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(
        payload,
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


def decode_access_token(token: str) -> str:
    """
    Decode and verify a JWT, returning the account_id (subject claim).

    Raises:
        jwt.ExpiredSignatureError: if the token has expired.
        jwt.InvalidTokenError: for any other validation failure
            (bad signature, malformed token, missing claims, etc.).

    The caller (FastAPI dependency) is responsible for converting these
    exceptions into HTTP 401 responses.
    """
    # PyJWT only validates `exp` when the claim is present, so a signed token that simply
    # omits it would never expire. Require both claims explicitly.
    payload = jwt.decode(
        token,
        settings.jwt_secret,
        algorithms=[settings.jwt_algorithm],
        options={"require": ["exp", "sub"]},
    )
    sub: str | None = payload.get("sub")
    if sub is None:
        raise jwt.InvalidTokenError("Token missing 'sub' claim")
    return sub
