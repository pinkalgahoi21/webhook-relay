"""
HTTP Webhook Delivery & Claiming Engine.

Core mechanics:
1. `claim_deliveries`:
   - Uses `SELECT ... FOR UPDATE SKIP LOCKED` to safely claim pending or timed-out
     deliveries without worker contention.
   - Increments `attempt_count` at claim time so a crashed worker attempt still counts.
   - Sets `lease_until` to detect dead/crashed workers.
   - Commits and releases the DB connection BEFORE network I/O begins.

2. `dispatch_single_delivery`:
   - Checks the per-endpoint circuit breaker in Redis BEFORE making any HTTP call.
   - If the breaker is OPEN, the delivery fails immediately (no network I/O).
   - Re-validates SSRF on the destination URL immediately prior to send.
   - Decrypts the endpoint signing secret in-memory.
   - Signs the JSON payload with HMAC-SHA256.
   - Dispatches via `httpx.AsyncClient` with bounded timeouts and response caps.
   - Records the outcome back into the circuit breaker (success resets, failure increments).

3. `record_delivery_attempt`:
   - Appends a permanent audit record to `delivery_attempts`.
   - Transitions `deliveries.status` to 'succeeded', 'pending' (for retry), or 'dead'.

Circuit breaker integration:
   The breaker is checked and updated inside `dispatch_single_delivery` so that:
   - Open circuits are rejected before any network work (fast fail).
   - Successful 2xx responses reset the failure counter (closed state).
   - Non-2xx or connection errors increment the counter; at `failure_threshold`
     consecutive failures the circuit opens for `open_seconds`.
   - Half-open probes: after the open window expires, one probe is allowed through;
     success closes the circuit, failure reopens it.
"""
import contextlib
import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import redis
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.metrics import DELIVERIES_DISPATCHED_TOTAL, DELIVERY_DURATION_SECONDS
from app.models.delivery import Delivery, DeliveryAttempt
from app.models.endpoint import Endpoint
from app.security.encryption import decrypt_secret
from app.security.ssrf import SSRFError, validate_url_ssrf
from app.services.circuit_breaker import allow_request, record_failure, record_success
from app.services.signature_v2 import signed_headers

logger = logging.getLogger("webhook_relay.delivery")

# We only ever need a short preview of a failing response; never read more than this.
_MAX_READ_BYTES = 4096


@dataclass
class ClaimedDelivery:
    id: uuid.UUID
    event_id: uuid.UUID
    endpoint_id: uuid.UUID
    url: str
    secret_encrypted: str
    event_type: str
    payload: dict[str, Any]
    attempt_count: int
    claim_token: uuid.UUID
    lease_deadline: float | None = None  # local monotonic time, never persisted


@dataclass
class DeliveryResult:
    delivery_id: uuid.UUID
    attempt_no: int
    claim_token: uuid.UUID
    started_at: datetime
    duration_ms: int
    response_status: int | None
    error: str | None
    is_success: bool
    is_circuit_open: bool = False


def claim_deliveries(
    db: Session,
    batch_size: int = 50,
    lease_seconds: int = 60,
    now: datetime | None = None,
) -> list[ClaimedDelivery]:
    """
    Claim a batch of due deliveries using SELECT ... FOR UPDATE SKIP LOCKED.

    Claims:
    1. Due pending deliveries: status='pending' AND next_attempt_at <= now
    2. Abandoned in-flight deliveries: status='in_flight' AND lease_until < now

    Increments attempt_count and sets lease_until.
    Commits immediately to release locks before network I/O.
    """
    sampled_at = time.monotonic()
    db_now = db.scalar(select(func.clock_timestamp()))
    now = now or db_now
    lease_until = now + timedelta(seconds=lease_seconds)

    stmt = (
        select(Delivery)
        .options(
            selectinload(Delivery.endpoint),
            selectinload(Delivery.event),
        )
        .where(
            or_(
                and_(Delivery.status == "pending", Delivery.next_attempt_at <= now),
                and_(Delivery.status == "in_flight", Delivery.lease_until <= now),
            ),
            # A disabled endpoint must stop receiving traffic, including already-queued
            # retries. Rows stay pending and resume if the endpoint is re-enabled.
            Delivery.endpoint.has(Endpoint.status == "active"),
        )
        .order_by(Delivery.next_attempt_at)
        .execution_options(populate_existing=True)
        .with_for_update(skip_locked=True)
        .limit(batch_size)
    )

    rows = db.execute(stmt).unique().scalars().all()
    if not rows:
        return []

    claimed: list[ClaimedDelivery] = []
    for d in rows:
        d.status = "in_flight"
        d.claim_token = uuid.uuid4()
        d.attempt_count += 1
        d.lease_until = lease_until
        d.updated_at = now

        claimed.append(
            ClaimedDelivery(
                id=d.id,
                event_id=d.event_id,
                endpoint_id=d.endpoint_id,
                url=d.endpoint.url,
                secret_encrypted=d.endpoint.secret_encrypted,
                event_type=d.event.type,
                payload=d.event.payload,
                attempt_count=d.attempt_count,
                claim_token=d.claim_token,
                lease_deadline=sampled_at + (lease_until - db_now).total_seconds(),
            )
        )

    db.commit()
    return claimed


async def _post_with_caps(
    client: httpx.AsyncClient,
    url: str,
    content: bytes,
    headers: dict[str, str],
    deadline: float | None = None,
) -> tuple[int, str]:
    """
    POST and read at most a few KB of the response body.

    Success needs only headers. Error previews read raw identity bytes up to the cap.
    """
    limit = min(settings.worker_max_response_bytes, _MAX_READ_BYTES)
    async def guard_transmission(event, info):
        # HTTP Core emits this after DNS/TCP/TLS and before writing request headers.
        if event.endswith(".send_request_headers.started") and deadline is not None:
            check_send_budget(deadline)

    async with client.stream(
        "POST",
        url,
        content=content,
        headers={**headers, "Accept-Encoding": "identity"},
        extensions={"trace": guard_transmission},
        timeout=settings.worker_delivery_timeout,
    ) as response:
        status = response.status_code
        if 200 <= status < 300:
            return status, ""
        if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
            return status, "[encoded response preview omitted]"
        if response.is_stream_consumed:
            # In-memory transports can return a Response constructed with content=.
            # Real streaming responses take the raw path below.
            return status, response.content[:limit].decode("utf-8", errors="replace")
        buf = bytearray()
        try:
            async with contextlib.aclosing(response.aiter_raw()) as chunks:
                async for chunk in chunks:
                    buf.extend(memoryview(chunk)[:limit - len(buf)])
                    if len(buf) == limit:
                        break
        except httpx.HTTPError:
            pass  # Keep the known failure status if the optional preview breaks.
        return status, buf.decode("utf-8", errors="replace")


def observe_result(result: DeliveryResult) -> None:
    DELIVERY_DURATION_SECONDS.observe(result.duration_ms / 1000)
    if result.is_circuit_open:
        label = "circuit_open"
    elif result.is_success:
        label = "success"
    elif (result.error or "").startswith("SSRF blocked"):
        label = "ssrf_blocked"
    else:
        label = "failure"
    DELIVERIES_DISPATCHED_TOTAL.labels(status=label).inc()


def check_send_budget(deadline: float) -> None:
    minimum = min(0.25, settings.worker_delivery_timeout / 10)
    if deadline - time.monotonic() < minimum:
        raise TimeoutError("Insufficient remaining time for HTTP transmission")


async def dispatch_single_delivery(
    client: httpx.AsyncClient,
    delivery: ClaimedDelivery,
    allow_http_for_dev: bool = False,
    redis_client: redis.Redis | None = None,
    deadline: float | None = None,
) -> DeliveryResult:
    """
    Dispatch a single webhook via HTTP POST.

    - Checks per-endpoint circuit breaker (Redis). Rejects immediately if OPEN.
    - Re-validates destination URL against SSRF rules.
    - Decrypts signing secret and computes HMAC-SHA256 signature.
    - Sends request with X-Webhook headers.
    - Records circuit breaker outcome (success resets, failure increments).
    - Determines success (HTTP 2xx).

    Args:
        client:           Shared httpx.AsyncClient.
        delivery:         Claimed delivery metadata.
        allow_http_for_dev: Skip HTTPS requirement (for tests / local dev).
        redis_client:     Redis client for circuit breaker. If None, breaker is skipped
                          (useful for tests that don't need Redis).
    """
    deadline = min(deadline if deadline is not None else float("inf"),
                   time.monotonic() + settings.worker_delivery_timeout)
    started_at = datetime.now(timezone.utc)
    t0 = time.perf_counter()

    def _make_result(
        response_status: int | None,
        error_msg: str | None,
        is_success: bool,
        is_circuit_open: bool = False,
    ) -> DeliveryResult:
        duration_ms = int((time.perf_counter() - t0) * 1000)
        result = DeliveryResult(
            delivery_id=delivery.id,
            claim_token=delivery.claim_token,
            attempt_no=delivery.attempt_count,
            started_at=started_at,
            duration_ms=duration_ms,
            response_status=response_status,
            error=error_msg[:512] if error_msg else None,
            is_success=is_success,
            is_circuit_open=is_circuit_open,
        )

        observe_result(result)
        return result

    # 0. Circuit breaker guard (only if Redis client is provided)
    if redis_client is not None:
        cb_state = allow_request(redis_client, delivery.endpoint_id)
        if cb_state == "open":
            return _make_result(
                response_status=None,
                error_msg="Circuit breaker OPEN — delivery skipped",
                is_success=False,
                is_circuit_open=True,
            )
        # cb_state is 'closed' or 'probe' — proceed with the request

    # 1. SSRF check immediately before send
    # DNS resolution is a blocking call, so run it in a thread to keep the event loop free.
    try:
        async with asyncio.timeout(deadline - time.monotonic()):
            await asyncio.to_thread(
                validate_url_ssrf, delivery.url, allow_http_for_dev=allow_http_for_dev,
                allow_local_receiver=settings.allow_local_receiver,
            )
    except TimeoutError:
        return _make_result(None, "Timeout during destination validation", False)
    except SSRFError as exc:
        return _make_result(None, f"SSRF blocked: {exc}", False)

    # 2. Decrypt secret and compute HMAC
    try:
        plain_secret = decrypt_secret(delivery.secret_encrypted)
    except Exception as exc:
        return _make_result(None, f"Decryption error: {exc}", False)

    body = json.dumps(delivery.payload, separators=(",", ":")).encode("utf-8")
    try:
        headers = signed_headers(
            plain_secret, body, str(delivery.id), str(delivery.event_id), delivery.event_type,
            legacy_until=settings.webhook_v1_until,
        )
    except ValueError:
        return _make_result(None, "Invalid webhook signing metadata", False)
    headers.update({"Content-Type": "application/json", "User-Agent": "Webhook-Relay/1.0"})

    # 3. HTTP dispatch
    response_status: int | None = None
    error_msg: str | None = None
    is_success = False

    try:
        # httpx timeouts are per-operation, so a receiver that drips one byte at a time
        # could hold the connection forever. wait_for enforces a TOTAL deadline.
        check_send_budget(deadline)
        response_status, preview = await asyncio.wait_for(
            _post_with_caps(client, delivery.url, body, headers, deadline),
            timeout=deadline - time.monotonic(),
        )
        if 200 <= response_status < 300:
            is_success = True
        else:
            error_msg = f"HTTP {response_status}: {preview[:200]}"
    except (asyncio.TimeoutError, httpx.TimeoutException):
        error_msg = f"Timeout after {settings.worker_delivery_timeout}s"
    except httpx.RequestError as exc:
        error_msg = f"Network error: {exc}"
    except Exception as exc:
        error_msg = f"Unexpected error: {exc}"

    # 4. Update circuit breaker
    if redis_client is not None:
        if is_success:
            record_success(redis_client, delivery.endpoint_id)
        else:
            record_failure(redis_client, delivery.endpoint_id)

    return _make_result(response_status, error_msg, is_success)


def _attempt_row(result: DeliveryResult) -> DeliveryAttempt:
    return DeliveryAttempt(
        delivery_id=result.delivery_id,
        attempt_no=result.attempt_no,
        started_at=result.started_at,
        duration_ms=result.duration_ms,
        response_status=result.response_status,
        error=result.error,
    )


def record_delivery_attempt(
    db: Session,
    result: DeliveryResult,
    next_attempt_at: datetime | None = None,
) -> None:
    """
    Record attempt in delivery_attempts audit table and update delivery state.
    Breaker-skipped deliveries are deferred: attempt_count is reverted to
    avoid burning retry attempts on downstream outages, and no HTTP attempt
    is recorded in delivery_attempts.
    """
    # Lock first, then read database wall time: waiting for the lock can outlive a lease.
    # Retry numbers repeat after replay and cannot identify a claim.
    delivery = db.get(Delivery, result.delivery_id, with_for_update=True, populate_existing=True)
    if delivery is None:
        return

    if (
        delivery.status != "in_flight"
        or delivery.claim_token is None
        or delivery.claim_token != result.claim_token
        or delivery.attempt_count != result.attempt_no
        or delivery.lease_until is None
        or delivery.lease_until <= db.scalar(select(func.clock_timestamp()))
    ):
        logger.warning(
            "Stale result for delivery %s (attempt %s, row at attempt %s, status %s); state not updated.",
            result.delivery_id, result.attempt_no, delivery.attempt_count, delivery.status,
        )
        if not result.is_circuit_open:
            db.add(_attempt_row(result))
        db.commit()
        return

    delivery.claim_token = None
    if result.is_circuit_open:
        # Revert the attempt_count increment performed at claim time
        delivery.attempt_count = max(0, delivery.attempt_count - 1)
        delivery.status = "pending"
        delivery.next_attempt_at = next_attempt_at or (datetime.now(timezone.utc) + timedelta(seconds=10))
        delivery.lease_until = None
        delivery.last_error = result.error
        delivery.updated_at = datetime.now(timezone.utc)
        db.commit()
        return

    db.add(_attempt_row(result))

    if result.is_success:
        delivery.status = "succeeded"
        delivery.lease_until = None
        delivery.last_error = None
    else:
        if next_attempt_at is not None:
            delivery.status = "pending"
            delivery.next_attempt_at = next_attempt_at
            delivery.lease_until = None
            delivery.last_error = result.error
        else:
            delivery.status = "dead"
            delivery.lease_until = None
            delivery.last_error = result.error
    delivery.updated_at = datetime.now(timezone.utc)

    db.commit()