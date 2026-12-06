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
import time
from datetime import datetime, timezone

from app.config import settings
from app import worker_io
from app.metrics import WORKER_LAST_CYCLE
from app.services.delivery import ClaimedDelivery, DeliveryResult, observe_result
from app.services.retry import compute_breaker_deferral, compute_next_attempt_time, should_retry

logger = logging.getLogger("webhook_relay.worker")


async def _process_one(item, allow_http, use_breaker):
    if item.lease_deadline is None:
        raise ValueError("Cannot dispatch without a claim deadline")
    started = time.monotonic()
    started_at = datetime.now(timezone.utc)
    reserve = settings.worker_persist_timeout
    send_until = min(started + settings.worker_delivery_timeout, item.lease_deadline - reserve)
    try:
        result = await worker_io.bounded_call(send_until, worker_io.send, item, allow_http, use_breaker)
    except TimeoutError:
        result = DeliveryResult(
            delivery_id=item.id, attempt_no=item.attempt_count, claim_token=item.claim_token,
            started_at=started_at, duration_ms=int((time.monotonic() - started) * 1000),
            response_status=None, error="Timeout during worker dispatch", is_success=False,
        )
    # Child processes have private metric registries; publish to the daemon's registry.
    observe_result(result)
    next_attempt = None
    if result.is_circuit_open:
        next_attempt = compute_breaker_deferral()
    elif not result.is_success and should_retry(result.attempt_no):
        next_attempt = compute_next_attempt_time(result.attempt_no, now=result.started_at)

    persist_until = min(item.lease_deadline, time.monotonic() + reserve)
    await worker_io.bounded_call(persist_until, worker_io.persist, result, next_attempt)


async def process_batch(
    claimed: list[ClaimedDelivery],
    allow_http_for_dev: bool = False,
    use_circuit_breaker: bool = True,
) -> int:
    slots = asyncio.Semaphore(settings.worker_concurrency)

    async def process(item):
        if item.lease_deadline is None:
            raise ValueError("Missing claim deadline")
        async with asyncio.timeout(max(0, item.lease_deadline - time.monotonic())):
            async with slots:
                await _process_one(item, allow_http_for_dev, use_circuit_breaker)

    outcomes = await asyncio.gather(*(process(item) for item in claimed), return_exceptions=True)
    for item, outcome in zip(claimed, outcomes):
        if isinstance(outcome, BaseException):
            logger.warning("Delivery %s outcome unavailable (%s); lease recovery applies.",
                           item.id, type(outcome).__name__)
    return len(claimed)


async def _cycle(batch_size, lease_seconds, now, allow_http, use_breaker):
    claimed = await worker_io.bounded_call(
        time.monotonic() + settings.worker_persist_timeout, worker_io.acquire,
        batch_size, lease_seconds, now,
    )
    return await process_batch(claimed, allow_http, use_breaker)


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
    return max(base_lease, math.ceil(waves * timeout) + margin)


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
    return asyncio.run(_cycle(batch_size, lease_seconds, now, allow_http_for_dev, use_circuit_breaker))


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
            lease = compute_lease_seconds(
                settings.worker_batch_size, settings.worker_concurrency,
                settings.worker_delivery_timeout + settings.worker_persist_timeout,
                settings.worker_lease_seconds,
            )
            claimed = await _cycle(settings.worker_batch_size, lease, None, allow_http, True)
            WORKER_LAST_CYCLE.set_to_current_time()
            if not claimed:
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
