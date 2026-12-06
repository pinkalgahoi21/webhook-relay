"""Webhook Relay v2 wire protocol. Standalone Python standard-library receiver helper."""
from collections.abc import Iterable
from dataclasses import dataclass
import hmac
import re
import time

V1_SUNSET = 1801440000  # 2027-02-01 00:00:00 UTC
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_TYPE = re.compile(r"[!-~]{1,255}")
_TIMESTAMP = r"(?:0|[1-9][0-9]{0,10})"
_SIGNATURE = re.compile(rf"t=({_TIMESTAMP}),v2=([0-9a-f]{{64}})(?:,v1=[0-9a-f]{{64}})?")
_REQUIRED = {b"x-webhook-id", b"x-webhook-event-id", b"x-webhook-event", b"x-webhook-signature"}


@dataclass(frozen=True)
class VerifiedWebhook:
    delivery_id: str
    event_id: str
    event_type: str
    timestamp: int


def _mac(secret: str, stamp: str, delivery_id: str, event_id: str, event_type: str, body: bytes) -> str:
    if not secret or not isinstance(body, bytes):
        raise ValueError("Invalid signing material")
    if not (_UUID.fullmatch(delivery_id) and _UUID.fullmatch(event_id)
            and _TYPE.fullmatch(event_type) and re.fullmatch(_TIMESTAMP, stamp)):
        raise ValueError("Invalid webhook metadata")
    # LF is forbidden in each metadata field. The final field is all remaining bytes.
    prefix = f"whr.v2\n{stamp}\n{delivery_id}\n{event_id}\n{event_type}\n".encode("ascii")
    mac = hmac.new(secret.encode("utf-8"), prefix, "sha256")
    mac.update(body)
    return mac.hexdigest()


def signed_headers(secret: str, body: bytes, delivery_id: str, event_id: str, event_type: str,
                   *, timestamp: int | None = None, legacy_until: int = 0) -> dict[str, str]:
    if not 0 <= legacy_until <= V1_SUNSET:
        raise ValueError("Invalid legacy signature deadline")
    stamp = int(time.time()) if timestamp is None else timestamp
    digest = _mac(secret, str(stamp), delivery_id, event_id, event_type, body)
    signature = f"t={stamp},v2={digest}"
    if stamp < legacy_until:
        legacy = hmac.new(secret.encode("utf-8"), f"{stamp}.".encode("ascii"), "sha256")
        legacy.update(body)
        signature += ",v1=" + legacy.hexdigest()
    return {"X-Webhook-Id": delivery_id, "X-Webhook-Event-Id": event_id,
            "X-Webhook-Event": event_type, "X-Webhook-Signature": signature}


def verify_v2(secret: str, body: bytes, raw_headers: Iterable[tuple[bytes, bytes]],
              *, current_time: int | None = None) -> VerifiedWebhook | None:
    """Use ASGI scope['headers'] or equivalent raw pairs. Never fall back to v1."""
    fields = {}
    try:
        for name, value in raw_headers:
            if not isinstance(name, bytes) or not isinstance(value, bytes):
                return None
            key = name.lower()
            if key in _REQUIRED:
                if key in fields or len(value) > 255:
                    return None
                fields[key] = value.decode("ascii")
        match = _SIGNATURE.fullmatch(fields[b"x-webhook-signature"])
        if not match:
            return None
        stamp, supplied = match.groups()
        now = int(time.time()) if current_time is None else current_time
        if abs(now - int(stamp)) > 300:
            return None
        did, eid, kind = (fields[k] for k in (b"x-webhook-id", b"x-webhook-event-id", b"x-webhook-event"))
        expected = _mac(secret, stamp, did, eid, kind, body)
        if hmac.compare_digest(supplied, expected):
            return VerifiedWebhook(did, eid, kind, int(stamp))
    except (KeyError, ValueError, TypeError, AttributeError):
        pass
    return None
