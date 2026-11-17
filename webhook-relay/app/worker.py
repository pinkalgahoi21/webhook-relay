"""
Delivery Worker process.

Architecture:
- Claims due deliveries in batches using `claim_deliveries` (sync DB transaction with
  SELECT ... FOR UPDATE SKIP LOCKED).
- Commits and closes the DB transaction BEFORE dispatching HTTP requests.
- Dispatches HTTP requests asynchronously with `httpx.AsyncClient`, bounded by an
  `asyncio.Semaphore(settings.worker_concurrency)` to avoid socket exhaustion.
- Records outcomes in `delivery_attempts` and updates status in short DB transactions.
- Passes a Redis client to `dispatch_single_delivery` for circuit breaker checks.
- Provides `run_worker_once` for deterministic testing.
"""

import asyncio
import logging
import signal
import math
from datetime import datetime

import httpx

from app.config import settings
from app.db import SessionLocal
from app.redis_client import get_redis
from app.security.transport import WebhookTransport
from app.services.delivery import (
    ClaimedDelivery,
    claim_deliveries,
    dispatch_single_delivery,
    record_delivery_attempt,
)
from app.services.retry import compute_breaker_deferral, compute_next_attempt_time, should_retry

logger = logging.getLogger("webhook_relay.worker")


def _record_outcome(result, next_attempt_at: datetime | None) -> None:
    with SessionLocal() as db:
        record_delivery_attempt(db, result, next_attempt_at=next_attempt_at)


async def process_batch(
    claimed: list[ClaimedDelivery],
    allow_http_for_dev: bool = False,
    use_circuit_breaker: bool = True,
) -> int:
    """
    Process a claimed batch concurrently using asyncio.Semaphore.

    Args:
        claimed:              List of claimed deliveries.
        allow_http_for_dev:   Skip HTTPS-only SSRF requirement (dev mode).
        use_circuit_breaker:  Pass Redis client to dispatch (True in production,
                              False in unit tests that don't need Redis).

    Returns the number of deliveries processed.
    """
    if not claimed:
        return 0

    semaphore = asyncio.Semaphore(settings.worker_concurrency)
    r = get_redis() if use_circuit_breaker else None

    async with httpx.AsyncClient(
        transport=WebhookTransport(settings.allow_local_receiver), trust_env=False,
    ) as client:
        async def _dispatch_and_record(delivery: ClaimedDelivery):
            async with semaphore:
                result = await dispatch_single_delivery(
                    client=client,
                    delivery=delivery,
                    allow_http_for_dev=allow_http_for_dev,
                    redis_client=r,
                )

                next_attempt: datetime | None = None
                if result.is_circuit_open:
                    next_attempt = compute_breaker_deferral()
                elif not result.is_success and should_retry(result.attempt_no):
                    next_attempt = compute_next_attempt_time(result.attempt_no, now=result.started_at)

                # Short sync DB transaction, run in a thread so it cannot stall the event
                # loop (and every other in-flight request's timeout) while the DB is slow.
                await asyncio.to_thread(_record_outcome, result, next_attempt)

        # return_exceptions: one failed DB write must not abort the batch and close the shared
        # client under the sibling tasks. Unrecorded rows are re-claimed after their lease.
        outcomes = await asyncio.gather(
            *[_dispatch_and_record(d) for d in claimed], return_exceptions=True
        )
        for delivery, outcome in zip(claimed, outcomes):
            if isinstance(outcome, BaseException):
                logger.error(
                    "Delivery %s failed to process: %r", delivery.id, outcome, exc_info=outcome
                )

    return len(claimed)


def compute_lease_seconds(
    batch_size: int,
    concurrency: int,
    timeout: float,
    base_lease: int,
    margin: int = 30,
) -> int:
    """
    A lease must outlive the slowest delivery in its batch, otherwise another worker can
    reclaim a row that is still being sent (duplicate delivery).

    Worst case: the batch runs in ceil(batch/concurrency) waves of `timeout` seconds each.
    """
    waves = math.ceil(batch_size / max(1, concurrency))
    return max(base_lease, int(waves * timeout) + margin)


def run_worker_once(
    batch_size: int = 50,
    lease_seconds: int = 60,
    now: datetime | None = None,
    allow_http_for_dev: bool = False,
    use_circuit_breaker: bool = False,
) -> int:
    """
    Execute a single claim-dispatch cycle. Used in tests and cron jobs.

    `use_circuit_breaker` defaults to False so existing tests that don't
    run Redis can call this without patching.
    """
    with SessionLocal() as db:
        claimed = claim_deliveries(
            db=db,
            batch_size=batch_size,
            lease_seconds=lease_seconds,
            now=now,
        )

    if not claimed:
        return 0

    return asyncio.run(
        process_batch(
            claimed,
            allow_http_for_dev=allow_http_for_dev,
            use_circuit_breaker=use_circuit_breaker,
        )
    )


async def worker_loop():
    """Main continuous worker daemon loop."""
    logger.info("Delivery worker started (concurrency=%d)", settings.worker_concurrency)
    stop_event = asyncio.Event()

    def _handle_signal():
        logger.info("Shutdown signal received, stopping worker...")
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _handle_signal)
        except NotImplementedError:
            # Signal handlers not implemented on Windows event loop
            pass

    allow_http = settings.app_env == "development"

    while not stop_event.is_set():
        try:
            with SessionLocal() as db:
                claimed = claim_deliveries(
                    db=db,
                    batch_size=settings.worker_batch_size,
                    lease_seconds=compute_lease_seconds(
                        settings.worker_batch_size,
                        settings.worker_concurrency,
                        settings.worker_delivery_timeout,
                        settings.worker_lease_seconds,
                    ),
                )

            if claimed:
                logger.info("Claimed %d deliveries for dispatch", len(claimed))
                await process_batch(claimed, allow_http_for_dev=allow_http, use_circuit_breaker=True)
            else:
                # No work due, sleep poll interval
                await asyncio.sleep(settings.worker_poll_interval)
        except Exception as exc:
            logger.error("Error in worker loop: %s", exc, exc_info=True)
            await asyncio.sleep(settings.worker_poll_interval)

    logger.info("Delivery worker stopped gracefully.")


def _start_metrics_server() -> None:
    """
    Expose this process's Prometheus metrics.

    deliveries_dispatched_total / delivery_duration_seconds are recorded here in the worker,
    but the API's /metrics only sees the API process's registry, so they were always zero.
    """
    port = settings.worker_metrics_port
    if not port:
        return
    try:
        from prometheus_client import start_http_server

        start_http_server(port)
        logger.info("Worker metrics served on :%d/metrics", port)
    except OSError as exc:
        logger.warning("Could not start worker metrics server on :%d (%s)", port, exc)


def main():
    """CLI entrypoint for worker daemon: python -m app.worker"""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    _start_metrics_server()
    asyncio.run(worker_loop())


if __name__ == "__main__":
    main()
