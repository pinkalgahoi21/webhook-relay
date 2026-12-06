"""
Password hashing with Argon2id via argon2-cffi.

Why Argon2id over bcrypt?
- Argon2id is the winner of the Password Hashing Competition (2015) and is
  recommended by OWASP.  It is memory-hard (resists GPU/ASIC attacks) and
  has configurable time/memory parameters.
- bcrypt is still fine for new projects, but its 72-byte password limit is
  a footgun and it cannot be upgraded to higher work factors without
  re-hashing all passwords.
- PBKDF2 is not memory-hard and is much weaker against GPU attacks.

The PasswordHasher defaults are: time_cost=3, memory_cost=65536 (64MB),
parallelism=4.  These are the OWASP-recommended minimums for Argon2id.
"""

from contextlib import contextmanager
from threading import BoundedSemaphore

from fastapi import HTTPException
from app.config import settings
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError

_ph = PasswordHasher()  # module-level singleton; cheap to reuse


_hash_slots = BoundedSemaphore(settings.auth_concurrency)


@contextmanager
def _password_slot():
    # A cancelled HTTP waiter cannot release another thread's running Argon2 job.
    if not _hash_slots.acquire(blocking=False):
        raise HTTPException(503, "Authentication temporarily busy.", headers={"Retry-After": "1"})
    try:
        yield
    finally:
        _hash_slots.release()


def hash_password(plain: str) -> str:
    """
    Hash a plaintext password with Argon2id.
    Returns the encoded hash string (includes algorithm, params and salt).
    """
    with _password_slot():
        return _ph.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """
    Verify a plaintext password against a stored Argon2id hash.

    Returns True if the password matches, False otherwise.
    Never raises on a wrong password — only on a malformed hash.

    Note: argon2-cffi checks internally whether the hash parameters are
    up-to-date and raises `NeedsRehash` if you should upgrade the stored
    hash.  We don't implement rehash-on-login in the MVP (out of scope).
    """
    try:
        with _password_slot():
            return _ph.verify(hashed, plain)
    except VerifyMismatchError:
        return False
    except (VerificationError, InvalidHashError):
        # Malformed hash — treat as failed verification, do NOT leak details
        return False
