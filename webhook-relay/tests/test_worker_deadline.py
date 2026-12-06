"""End-to-end worker deadline and cancellation regressions."""
import asyncio
import socket
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest

from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app import worker, worker_io
from app.models import Account, Delivery
from app.routers.deliveries import replay_delivery
from app.config import settings
from tests.test_claim_fencing import isolated_queue, work, claim, expire, response
from tests.conftest import test_engine
from app.services import delivery
from tests.test_hardening import _claimed


@pytest.mark.asyncio
async def test_preflight_timeout_never_posts(monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    sends = []

    def validate(*args, **kwargs):
        entered.set()
        release.wait(timeout=2)

    monkeypatch.setattr(delivery, "validate_url_ssrf", validate)
    monkeypatch.setattr(settings, "worker_delivery_timeout", 0.08)
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda req: sends.append(req) or httpx.Response(204)
    )) as client:
        task = asyncio.create_task(delivery.dispatch_single_delivery(client, _claimed()))
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            done, _ = await asyncio.wait({task}, timeout=0.5)
        finally:
            release.set()
            result = await task
    assert done, "validation held the attempt beyond its processing budget"
    assert not sends
    assert not result.is_success

@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["connect", "headers", "body"])
async def test_http_stage_deadline_closes_transport(stage, monkeypatch):
    entered = asyncio.Event()
    cancelled = asyncio.Event()

    async def stall():
        entered.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    class Stream(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            if stage == "body":
                await stall()
            yield b"ok"

        async def aclose(self):
            self.closed = True

    stream = Stream()

    async def receive(request):
        if stage == "headers":
            await stall()
        return httpx.Response(503, stream=stream)

    async def connect(*args, **kwargs):
        await stall()

    from app.security.transport import WebhookTransport, AutoBackend
    monkeypatch.setattr(AutoBackend, "connect_tcp", connect)
    transport = WebhookTransport() if stage == "connect" else httpx.MockTransport(receive)
    monkeypatch.setattr(settings, "worker_delivery_timeout", 0.5)
    async with httpx.AsyncClient(transport=transport) as client:
        result = await delivery.dispatch_single_delivery(client, _claimed("https://8.8.8.8/mock"))
    assert entered.is_set() and cancelled.is_set()
    assert result.error.startswith("Timeout")
    if stage == "body":
        assert stream.closed


@pytest.mark.asyncio
async def test_after_validation_recheck_before_post(monkeypatch):
    from unittest.mock import Mock
    validate = Mock()
    monkeypatch.setattr(delivery, "validate_url_ssrf", validate)
    # A live budget smaller than the minimum send window must never reach the transport.
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda req: pytest.fail("HTTP started with insufficient time")
    )) as client:
        result = await delivery.dispatch_single_delivery(
            client, _claimed(), deadline=time.monotonic() + 0.05,
        )
    assert validate.called and not result.is_success


@pytest.mark.asyncio
async def test_expired_queued_claim_skips_http_and_persistence(monkeypatch):
    async def unexpected(*args):
        pytest.fail("expired claim started child work")
    monkeypatch.setattr(worker_io, "send", unexpected)
    monkeypatch.setattr(worker_io, "persist", unexpected)
    item = replace(_claimed(), lease_deadline=time.monotonic() - 1)
    with pytest.raises(TimeoutError):
        await worker._process_one(item, False, False)


def wait_for_database_slot(deadline, marker):
    # Exhaust a one-slot local SQLAlchemy pool, then block on checkout.
    engine = create_engine(settings.database_url, pool_size=1, max_overflow=0, pool_timeout=60)
    with engine.connect() as held:
        marker.write_text(str(held.scalar(text("SELECT pg_backend_pid()"))))
        with engine.connect():
            raise AssertionError("unexpected checkout")


def warm_child(deadline):
    return True


def test_pool_checkout_timeout_reaps_child_and_closes_connection(tmp_path):
    asyncio.run(check_pool_timeout(tmp_path))


async def check_pool_timeout(tmp_path):
    assert await worker_io.bounded_call(time.monotonic() + 15, warm_child)
    marker = tmp_path / "backend_pid"
    with pytest.raises(TimeoutError):
        await worker_io.bounded_call(time.monotonic() + 2, wait_for_database_slot, marker)
    pid = int(marker.read_text())
    async with asyncio.timeout(5):
        while True:
            with test_engine.connect() as db:
                if not db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE pid=:pid"), {"pid": pid}):
                    break
            await asyncio.sleep(0.03)


def test_row_lock_contention_is_bounded(work, isolated_queue):
    _, ident = work
    with Session(isolated_queue) as owner, Session(isolated_queue) as blocked:
        item = claim(owner, ident)
        result = response(item, 200)
        owner.get(Delivery, ident, with_for_update=True)
        worker_io.limit_transaction(blocked, time.monotonic() + 0.3)
        with pytest.raises(DBAPIError) as failed:
            delivery.record_delivery_attempt(blocked, result)
        assert failed.value.orig.sqlstate in {"55P03", "57014"}
        blocked.rollback()
        owner.rollback()
        assert blocked.get(Delivery, ident).status == "in_flight"


@pytest.mark.parametrize("expire_during_http", [False, True])
def test_real_worker_cycle_local_receiver(work, isolated_queue, monkeypatch, expire_during_http):
    asyncio.run(check_worker_cycle(work, isolated_queue, monkeypatch, expire_during_http))


async def check_worker_cycle(work, isolated_queue, monkeypatch, expire_during_http):
    account_id, ident = work
    schema = isolated_queue.get_execution_options()["schema_translate_map"][None]
    url = test_engine.url.update_query_dict({"options": "-csearch_path=" + schema})
    monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))
    monkeypatch.setenv("ALLOW_LOCAL_RECEIVER", "true")
    monkeypatch.setenv("APP_ENV", "test")
    closed = asyncio.Event()
    received = []

    async def receiver(reader, writer):
        try:
            headers = await reader.readuntil(b"\r\n\r\n")
            received.append(headers)
            if expire_during_http:
                with Session(isolated_queue) as other:
                    with pytest.raises(HTTPException) as rejected:
                        replay_delivery(ident, other.get(Account, account_id), other)
                    assert rejected.value.status_code == 400
                    expire(other, ident)
                    claim(other, ident)
            writer.write(b"HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()
            closed.set()

    server = await asyncio.start_server(receiver, "127.0.0.1", 0)
    async with server:
        port = server.sockets[0].getsockname()[1]
        with Session(isolated_queue) as db:
            db.get(Delivery, ident).endpoint.url = f"http://127.0.0.1:{port}/fixture"
            db.commit()
        assert await worker._cycle(1, 30, None, True, False) == 1
        await asyncio.wait_for(closed.wait(), timeout=2)
    assert len(received) == 1
    with Session(isolated_queue) as db:
        row = db.get(Delivery, ident)
        assert row.status == ("in_flight" if expire_during_http else "succeeded")
        assert [a.response_status for a in row.attempts] == [204]

def dispatch_blocked_in_resolver(deadline, marker):
    from unittest.mock import patch

    def resolver(*args, **kwargs):
        # This resource stays held unless the blocking native-call stand-in actually stops.
        with socket.socket() as held:
            held.bind(("127.0.0.1", 0))
            held.listen()
            marker.write_text(str(held.getsockname()[1]))
            threading.Event().wait()

    with patch("socket.getaddrinfo", resolver):
        return worker_io.send(deadline, _claimed(), False, False)


def test_stuck_dns_child_releases_resources_on_deadline(tmp_path):
    async def scenario():
        await worker_io.bounded_call(time.monotonic() + 15, warm_child)
        marker = tmp_path / "resolver_port"
        with pytest.raises(TimeoutError):
            await worker_io.bounded_call(time.monotonic() + 2, dispatch_blocked_in_resolver, marker)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", int(marker.read_text())))
    asyncio.run(scenario())


@pytest.mark.asyncio
async def test_dispatch_timeout_persists_retry_using_reserved_budget(monkeypatch):
    item = replace(_claimed(), lease_deadline=time.monotonic() + 30)
    calls = []

    async def call(deadline, op, *args):
        calls.append((deadline, op, args))
        if op is worker_io.send:
            raise TimeoutError

    monkeypatch.setattr(worker_io, "bounded_call", call)
    await worker._process_one(item, False, False)
    (send_until, send_op, _), (save_until, save_op, args) = calls
    result, retry_at = args
    assert send_op is worker_io.send and save_op is worker_io.persist
    assert send_until <= item.lease_deadline - settings.worker_persist_timeout
    assert save_until <= item.lease_deadline
    assert result.claim_token == item.claim_token and not result.is_success
    assert retry_at >= result.started_at

@pytest.mark.asyncio
async def test_final_send_gate_after_connect_and_tls(monkeypatch):
    # Advance only the delivery module's monotonic clock, at the transport header-write boundary.
    now = 10.0
    monkeypatch.setattr(delivery, "time", SimpleNamespace(
        monotonic=lambda: now, perf_counter=time.perf_counter,
    ))
    monkeypatch.setattr(delivery, "validate_url_ssrf", lambda *args, **kwargs: None)
    reached_gate = False

    async def connection_ready(request):
        nonlocal now, reached_gate
        now = 12.0
        reached_gate = True
        await request.extensions["trace"]("http11.send_request_headers.started", {})
        pytest.fail("request headers admitted after deadline")

    async with httpx.AsyncClient(transport=httpx.MockTransport(connection_ready)) as client:
        result = await delivery.dispatch_single_delivery(client, _claimed(), deadline=12.0)
    assert reached_gate and not result.is_success


def test_caller_cancellation_terminates_blocked_child(tmp_path):
    async def scenario():
        marker = tmp_path / "port"
        task = asyncio.create_task(worker_io.bounded_call(
            time.monotonic() + 20, dispatch_blocked_in_resolver, marker,
        ))
        try:
            async with asyncio.timeout(10):
                while not marker.exists() or not marker.read_text():
                    await asyncio.sleep(0.03)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        # The OS can briefly retain the port after TerminateProcess on Windows.
        # Require release well before the independent 20-second child watchdog.
        async with asyncio.timeout(2):
            while True:
                try:
                    with socket.socket() as probe:
                        probe.bind(("127.0.0.1", int(marker.read_text())))
                    break
                except OSError:
                    await asyncio.sleep(0.02)
    asyncio.run(scenario())
