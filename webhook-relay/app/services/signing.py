"""
Legacy v1 compatibility helpers only. New receivers must use signature_v2.verify_v2.

Signature format:
- Header: `X-Webhook-Signature: t={timestamp},v1={signature}`
- Timestamp: Unix epoch seconds (protects against replay attacks).
- Signed payload: `{timestamp}.{raw_body}`
- Signature: Hex-encoded HMAC-SHA256 using the endpoint's signing secret.

Verification:
- Verifies that `abs(now - timestamp) <= tolerance_seconds`.
- Uses `hmac.compare_digest` for constant-time comparison.
"""

import hashlib
import hmac
import time


def compute_signature(secret: str, raw_body: str, timestamp: int | None = None) -> tuple[str, int]:
    """
    Compute an HMAC-SHA256 signature for a webhook payload.

    Args:
        secret: Plaintext endpoint signing secret ('whsec_...').
        raw_body: Exact JSON string of the request body.
        timestamp: Optional epoch seconds (defaults to current time).

    Returns:
        tuple[str, int]: (signature_header_value, timestamp)
        where signature_header_value is 't={timestamp},v1={hex_digest}'.
    """
    if timestamp is None:
        timestamp = int(time.time())

    signed_payload = f"{timestamp}.{raw_body}".encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    header_value = f"t={timestamp},v1={sig}"
    return header_value, timestamp


def verify_signature(
    secret: str,
    raw_body: str,
    signature_header: str | None,
    tolerance_seconds: int = 300,
    current_time: int | None = None,
) -> bool:
    """
    Verify an incoming webhook signature.

    Args:
        secret: Plaintext endpoint signing secret.
        raw_body: Exact request body received.
        signature_header: Value of the 'X-Webhook-Signature' header.
        tolerance_seconds: Maximum allowed age of the signature (default 5 minutes).
        current_time: Optional reference epoch seconds (defaults to current time).

    Returns:
        bool: True if signature matches and is within tolerance, False otherwise.
    """
    if not signature_header or not isinstance(signature_header, str):
        return False

    current_time = current_time if current_time is not None else int(time.time())

    # Parse 't={timestamp},v1={hash}'
    parts = dict(
        item.split("=", 1)
        for item in signature_header.split(",")
        if "=" in item
    )

    t_str = parts.get("t")
    v1_sig = parts.get("v1")

    if not t_str or not v1_sig:
        return False

    try:
        msg_time = int(t_str)
    except ValueError:
        return False

    # Check timestamp tolerance (reject stale or far-future requests)
    if abs(current_time - msg_time) > tolerance_seconds:
        return False

    # Recompute signature
    expected_signed_payload = f"{msg_time}.{raw_body}".encode("utf-8")
    expected_sig = hmac.new(
        secret.encode("utf-8"),
        expected_signed_payload,
        hashlib.sha256,
    ).hexdigest()

    # Compare as bytes: str inputs containing non-ASCII characters make compare_digest raise
    # TypeError, but this function promises to return a bool for any header value.
    return hmac.compare_digest(expected_sig.encode("utf-8"), v1_sig.encode("utf-8"))
