"""
API key generation and hashing.

Design:
- Raw API keys have the format: 'whr_live_' + a urlsafe token from 32 random bytes (43 characters).
- Raw keys are shown to the user EXACTLY ONCE upon creation.
- The database stores only:
    - prefix: first 14 characters ('whr_live_' + 5 chars) for safe UI identification.
    - key_hash: SHA-256 hex digest of the raw key.
- Verification uses constant-time comparison to prevent timing attacks.
"""

import hashlib
import secrets

API_KEY_PREFIX = "whr_live_"


def generate_api_key() -> tuple[str, str, str]:
    """
    Generate a new API key.

    Returns:
        tuple of (raw_key, prefix, key_hash)
        - raw_key: Returned to caller once (e.g. whr_live_abc123...)
        - prefix: Short prefix for display (e.g. whr_live_abc1)
        - key_hash: SHA-256 hex digest stored in DB
    """
    token = secrets.token_urlsafe(32)
    raw_key = f"{API_KEY_PREFIX}{token}"
    prefix = raw_key[:14]  # 'whr_live_' + first 5 chars
    key_hash = hash_api_key(raw_key)
    return raw_key, prefix, key_hash


def hash_api_key(raw_key: str) -> str:
    """Compute the SHA-256 hex digest of a raw API key."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def verify_api_key(raw_key: str, stored_hash: str) -> bool:
    """Verify a raw API key against a stored SHA-256 hash in constant time."""
    computed_hash = hash_api_key(raw_key)
    return secrets.compare_digest(computed_hash, stored_hash)