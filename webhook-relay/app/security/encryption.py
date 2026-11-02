"""
Fernet symmetric encryption for sensitive data at rest (endpoint signing secrets).

Fernet uses:
- AES-128 in CBC mode with PKCS7 padding.
- HMAC using SHA256 for authentication.
- Key derivation / secret: 32 URL-safe base64-encoded bytes from SETTINGS.FERNET_KEY.

Secrets stored in the DB (like webhook signing keys) are encrypted before write
and decrypted only when needed by the delivery worker.
"""

import base64
import logging
import secrets

from cryptography.fernet import Fernet

from app.config import settings

logger = logging.getLogger("webhook_relay.encryption")

_fernet: Fernet | None = None


def get_fernet() -> Fernet:
    """Return a cached Fernet instance configured with settings.fernet_key."""
    global _fernet
    if _fernet is None:
        key = settings.fernet_key
        # If user left default placeholder or short key in dev, ensure valid 32-byte urlsafe key
        try:
            _fernet = Fernet(key.encode())
        except Exception:
            # Fallback to deterministic 32-byte key derived from secret if not valid base64.
            # This key is guessable, so it is for local development only (production settings
            # are validated at startup and refuse an invalid FERNET_KEY).
            logger.warning(
                "FERNET_KEY is not a valid Fernet key; using a weak derived key. "
                "Development only - generate a real key with Fernet.generate_key()."
            )
            padded = base64.urlsafe_b64encode(key.encode().ljust(32, b"0")[:32])
            _fernet = Fernet(padded)
    return _fernet


def encrypt_secret(plain_secret: str) -> str:
    """Encrypt a plaintext secret to a URL-safe base64 string."""
    f = get_fernet()
    return f.encrypt(plain_secret.encode("utf-8")).decode("utf-8")


def decrypt_secret(cipher_text: str) -> str:
    """Decrypt a ciphertext string back to plaintext."""
    f = get_fernet()
    return f.decrypt(cipher_text.encode("utf-8")).decode("utf-8")


def generate_endpoint_secret() -> str:
    """
    Generate a cryptographic webhook signing secret.
    Format: 'whsec_' + 32-byte urlsafe token.
    """
    return f"whsec_{secrets.token_urlsafe(32)}"
