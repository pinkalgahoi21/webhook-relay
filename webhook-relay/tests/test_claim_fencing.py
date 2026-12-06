"""PostgreSQL claim/replay tests. Only subscriber HTTP is simulated."""
import asyncio
import multiprocessing
import os
import uuid
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from app.db import Base

from app.models import Account, Delivery, DeliveryAttempt, Endpoint, Event
from app.routers.deliveries import replay_delivery
from app.security.encryption import encrypt_secret
from app.services.delivery import claim_deliveries, dispatch_single_delivery, record_delivery_attempt
from tests.conftest import test_engine


@pytest.fixture(scope="module")
def isolated_queue():
    schema = "claim_fencing_" + uuid.uuid4().hex
    scoped = test_engine.execution_options(schema_translate_map={None: schema})
    with scoped.begin() as conn:
        conn.execute(CreateSchema(schema))
        Base.metadata.create_all(conn)
    try:
        yield scoped
    finally:
        with scoped.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))


@pytest.fixture
def work(isolated_queue):
    with Session(isolated_queue) as db:
        account = Account(email=f"{uuid.uuid4()}@example.test", password_hash="fixture")
        db.add(account)
        db.flush()
        endpoint = Endpoint(account_id=account.id, url="https://8.8.8.8/mock",
                            secret_encrypted=encrypt_secret("fixture"))
        event = Event(account_id=account.id, type="test", payload={}, idempotency_key="one")
        db.add_all([endpoint, event])
        db.flush()
        delivery = Delivery(account_id=account.id, event_id=event.id, endpoint_id=endpoint.id,
                            next_attempt_at=datetime(2000, 1, 1, tzinfo=timezone.utc))
        db.add(delivery)
        db.commit()
        try:
            yield account.id, delivery.id
        finally:
            db.delete(account)
            db.commit()


def claim(db, delivery_id):
    item, = claim_deliveries(db, batch_size=1)
    assert item.id == delivery_id
    return item


def response(item, status):
    async def send():
        async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda req: httpx.Response(status, content=b"fixture")
        )) as client:
            return await dispatch_single_delivery(client, item)
    return asyncio.run(send())


def expire(db, delivery_id):
    db.get(Delivery, delivery_id).lease_until = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()


def test_automatic_retry_preserves_verified_wire_ids(work, isolated_queue):
    from app.services.signature_v2 import verify_v2

    _, delivery_id = work
    messages = []

    def receive(request):
        message = verify_v2("fixture", request.content, request.headers.raw)
        assert message is not None
        messages.append(message)
        return httpx.Response(503 if len(messages) == 1 else 204)

    async def run():
        with Session(isolated_queue) as db:
            async with httpx.AsyncClient(transport=httpx.MockTransport(receive)) as client:
                first = claim(db, delivery_id)
                result = await dispatch_single_delivery(client, first)
                assert result.response_status == 503
                record_delivery_attempt(db, result, datetime(2000, 1, 1, tzinfo=timezone.utc))
                retry = claim(db, delivery_id)
                assert retry.attempt_count == first.attempt_count + 1
                assert retry.claim_token != first.claim_token
                result = await dispatch_single_delivery(client, retry)
                assert result.is_success
                record_delivery_attempt(db, result)
                assert [m.delivery_id for m in messages] == [str(delivery_id)] * 2
                assert [m.event_id for m in messages] == [str(first.event_id)] * 2

    asyncio.run(run())


@pytest.mark.parametrize(("http_status", "retry"), [(200, False), (500, False), (503, True)])
def test_obsolete_result_after_replay(work, isolated_queue, http_status, retry):
    account_id, delivery_id = work
    with Session(isolated_queue) as db:
        first = claim(db, delivery_id)
        late = response(first, http_status)
        expire(db, delivery_id)
        replacement = claim(db, delivery_id)
        record_delivery_attempt(db, response(replacement, 500))  # terminal failure
        replay_delivery(delivery_id, db.get(Account, account_id), db)
        current = claim(db, delivery_id)
        assert current.attempt_count == first.attempt_count == 1
        assert current.id == first.id == replacement.id
        assert current.event_id == first.event_id == replacement.event_id
        assert current.claim_token != first.claim_token
        record_delivery_attempt(db, late, datetime.now(timezone.utc) if retry else None)
        assert db.get(Delivery, delivery_id).status == "in_flight"
        record_delivery_attempt(db, response(current, 204))
        assert db.get(Delivery, delivery_id).status == "succeeded"
        attempts = db.scalars(select(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery_id)).all()
        assert sorted(a.response_status for a in attempts) == sorted([500, http_status, 204])


def test_expiry_without_reclaim_rejects_late_completion(work, isolated_queue):
    _, delivery_id = work
    with Session(isolated_queue) as db:
        item = claim(db, delivery_id)
        expire(db, delivery_id)
        record_delivery_attempt(db, response(item, 200))
        assert db.get(Delivery, delivery_id).status == "in_flight"
        replacement = claim(db, delivery_id)
        record_delivery_attempt(db, response(replacement, 200))
        assert db.get(Delivery, delivery_id).status == "succeeded"


def test_concurrent_claim_after_owner_session_ends(work, isolated_queue):
    _, delivery_id = work
    with Session(isolated_queue) as db:
        claim(db, delivery_id)
        expire(db, delivery_id)
    gate = Barrier(2)
    def recover():
        with Session(isolated_queue) as db:
            gate.wait(timeout=5)
            return [c for c in claim_deliveries(db, batch_size=1) if c.id == delivery_id]
    with ThreadPoolExecutor(2) as workers:
        futures = [workers.submit(recover) for _ in range(2)]
        owners = [item for f in futures for item in f.result(timeout=10)]
    assert len(owners) == 1
    assert owners[0].attempt_count == 2


def test_concurrent_replay_and_late_completion(work, isolated_queue):
    account_id, delivery_id = work
    with Session(isolated_queue) as db:
        first = claim(db, delivery_id)
        expire(db, delivery_id)
        record_delivery_attempt(db, response(claim(db, delivery_id), 500))
    late = response(first, 200)
    gate = Barrier(2)
    def replay():
        with Session(isolated_queue) as db:
            account = db.get(Account, account_id)
            gate.wait(timeout=5)
            replay_delivery(delivery_id, account, db)
            return claim(db, delivery_id)
    def finish():
        with Session(isolated_queue) as db:
            gate.wait(timeout=5)
            record_delivery_attempt(db, late)
    with ThreadPoolExecutor(2) as workers:
        owner = workers.submit(replay)
        obsolete = workers.submit(finish)
        current = owner.result(timeout=10)
        obsolete.result(timeout=10)
    with Session(isolated_queue) as db:
        assert db.get(Delivery, delivery_id).status == "in_flight"
        record_delivery_attempt(db, response(current, 200))
        assert db.get(Delivery, delivery_id).status == "succeeded"

def exit_after_claim(schema, delivery_id):
    scoped = test_engine.execution_options(schema_translate_map={None: schema})
    with Session(scoped) as db:
        claim(db, delivery_id)
        os._exit(17)  # Simulate termination before HTTP and before session cleanup.


def test_recover_committed_claim_after_process_termination(work, isolated_queue):
    _, delivery_id = work
    schema = isolated_queue.get_execution_options()["schema_translate_map"][None]
    child = multiprocessing.get_context("spawn").Process(
        target=exit_after_claim, args=(schema, delivery_id)
    )
    child.start()
    try:
        child.join(timeout=20)
        assert child.exitcode == 17
    finally:
        if child.is_alive():
            child.terminate()
            child.join(timeout=5)
    with Session(isolated_queue) as db:
        abandoned = db.get(Delivery, delivery_id).claim_token
        expire(db, delivery_id)
        owner = claim(db, delivery_id)
        assert owner.claim_token != abandoned
        record_delivery_attempt(db, response(owner, 200))
        assert db.get(Delivery, delivery_id).status == "succeeded"


def test_obsolete_breaker_deferral_does_not_spend_new_owner_budget(work, isolated_queue):
    _, delivery_id = work
    with Session(isolated_queue) as db:
        first = claim(db, delivery_id)
        obsolete = replace(response(first, 503), is_circuit_open=True)
        expire(db, delivery_id)
        owner = claim(db, delivery_id)
        record_delivery_attempt(db, obsolete)
        row = db.get(Delivery, delivery_id)
        assert (row.status, row.claim_token, row.attempt_count) == ("in_flight", owner.claim_token, 2)
        assert row.attempts == []
