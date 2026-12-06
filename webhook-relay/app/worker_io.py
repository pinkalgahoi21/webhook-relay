"""Killable I/O boundaries for the delivery worker; pooled children have no shared DB sockets."""
import asyncio
import os
import threading
import time

import anyio
from anyio import BrokenWorkerProcess, to_process
import httpx
from sqlalchemy import text

from app.config import settings
from app.db import SessionLocal
from app.redis_client import get_redis
from app.security.transport import WebhookTransport
from app.services.delivery import claim_deliveries, dispatch_single_delivery, record_delivery_attempt


def _guarded_call(deadline, operation, args):
    # Also bound children if their supervisor is killed while a native call is blocked.
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Worker deadline expired before execution")
    watchdog = threading.Timer(remaining, os._exit, args=(124,))
    watchdog.daemon = True
    watchdog.start()
    try:
        return operation(deadline, *args)
    finally:
        watchdog.cancel()
        watchdog.join()


async def bounded_call(deadline, operation, *args):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Worker deadline expired before admission")
    # Cancellation kills the child and closes its pipes; it cannot resume the operation later.
    try:
        with anyio.fail_after(remaining):
            return await to_process.run_sync(_guarded_call, deadline, operation, args, cancellable=True)
    except BrokenWorkerProcess as exc:
        if time.monotonic() >= deadline:
            raise TimeoutError("Worker operation exceeded its deadline") from exc
        raise


def limit_transaction(db, deadline):
    # Apply after checkout, before obtaining any application locks. An outer deadline also
    # covers pool wait, connect/pre-ping, network stalls, commit and session cleanup.
    milliseconds = int((deadline - time.monotonic()) * 1000)
    if milliseconds < 1:
        raise TimeoutError("No database budget remaining")
    db.execute(text("""
        SELECT set_config('statement_timeout', :ms, true),
               set_config('lock_timeout', :ms, true),
               set_config('idle_in_transaction_session_timeout', :ms, true)
    """), {"ms": str(milliseconds)})


def acquire(deadline, batch_size, lease_seconds, now):
    with SessionLocal() as db:
        limit_transaction(db, deadline)
        return claim_deliveries(db, batch_size, lease_seconds, now)


def persist(deadline, result, next_attempt):
    with SessionLocal() as db:
        limit_transaction(db, deadline)
        record_delivery_attempt(db, result, next_attempt)


def send(deadline, delivery, allow_http, use_breaker):
    async def dispatch():
        async with httpx.AsyncClient(
            transport=WebhookTransport(settings.allow_local_receiver), trust_env=False,
        ) as client:
            return await dispatch_single_delivery(
                client, delivery, allow_http, get_redis() if use_breaker else None, deadline,
            )
    return asyncio.run(dispatch())
