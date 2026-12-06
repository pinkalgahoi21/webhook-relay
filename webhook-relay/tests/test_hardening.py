"""
Hardening tests added after the code review:
- SSRF: non-global ranges (CGNAT, ULA, embedded IPv4) are rejected
- Response body is capped and a slow-drip receiver hits a total deadline
- Fencing: a stale worker cannot overwrite a reclaimed delivery
- Claim query is ordered (oldest due first)
- Concurrent duplicate ingestion returns the winner instead of a 500
- Config / worker helper functions
"""

import asyncio
import ipaddress
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.config import Settings, settings
from app.models.account import Account
from app.models.delivery import Delivery, DeliveryAttempt
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.security.encryption import encrypt_secret
from app.security.ssrf import SSRFError, is_ip_disallowed, validate_url_ssrf
from app.services.delivery import (
    ClaimedDelivery,
    DeliveryResult,
    claim_deliveries,
    dispatch_single_delivery,
    record_delivery_attempt,
)
from app.services.ingestion import ingest_event
from app.services.retry import compute_breaker_deferral
from app.worker import compute_lease_seconds
from tests.conftest import TestingSessionLocal


# ── SSRF ranges ────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "ip",
    [
        "100.64.0.1",          # CGNAT, missed by the old is_private chain
        "10.1.2.3", "127.0.0.1", "169.254.169.254", "192.168.0.5",
        "0.0.0.0", "224.0.0.1", "240.0.0.1",
        "::1", "fc00::1", "fe80::1",
        "::ffff:127.0.0.1", "::ffff:10.0.0.1",
        "2002:7f00:1::1",      # 6to4 embedding 127.0.0.1
    ],
)
def test_non_public_ips_are_disallowed(ip):
    assert is_ip_disallowed(ipaddress.ip_address(ip))


@pytest.mark.parametrize("ip", ["93.184.216.34", "8.8.8.8", "2606:2800:220:1:248:1893:25c8:1946"])
def test_public_ips_are_allowed(ip):
    assert not is_ip_disallowed(ipaddress.ip_address(ip))


def test_hostname_resolving_to_cgnat_is_rejected(monkeypatch):
    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("100.64.0.1", 443))],
    )
    with pytest.raises(SSRFError):
        validate_url_ssrf("https://cgnat.example.com/hook")


# ── Response cap and total deadline ────────────────────────────────────────

@pytest.fixture()
def public_dns(monkeypatch):
    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )


def _claimed(url: str = "https://hook.example.com/w") -> ClaimedDelivery:
    return ClaimedDelivery(
        claim_token=uuid.uuid4(),
        id=uuid.uuid4(), event_id=uuid.uuid4(), endpoint_id=uuid.uuid4(), url=url,
        secret_encrypted=encrypt_secret("whsec_test"), event_type="t.e",
        payload={"a": 1}, attempt_count=1,
    )


@pytest.mark.asyncio
async def test_huge_response_body_is_not_fully_read(public_dns):
    sent = {"bytes": 0}

    async def body():
        for _ in range(5000):  # would be 5 MB if fully read
            sent["bytes"] += 1024
            yield b"x" * 1024

    transport = httpx.MockTransport(lambda request: httpx.Response(500, content=body()))
    async with httpx.AsyncClient(transport=transport) as client:
        result = await dispatch_single_delivery(client, _claimed())

    assert result.is_success is False
    assert result.response_status == 500
    assert len(result.error) < 300
    assert sent["bytes"] < 64 * 1024, f"read {sent['bytes']} bytes of a 5 MB body"


@pytest.mark.asyncio
async def test_slow_drip_response_hits_total_deadline(public_dns, monkeypatch):
    monkeypatch.setattr(settings, "worker_delivery_timeout", 0.5)

    async def drip():
        while True:
            await asyncio.sleep(0.2)  # faster than any per-operation timeout
            yield b"x"

    transport = httpx.MockTransport(lambda request: httpx.Response(503, content=drip()))
    t0 = time.perf_counter()
    async with httpx.AsyncClient(transport=transport) as client:
        result = await dispatch_single_delivery(client, _claimed())

    assert result.is_success is False
    assert result.error.startswith("Timeout")
    assert time.perf_counter() - t0 < 3.0


# ── DB helpers ─────────────────────────────────────────────────────────────

def _make_delivery(db: Session, account_id: uuid.UUID, **fields) -> Delivery:
    ep = Endpoint(
        account_id=account_id, url="https://h.example.com/w",
        secret_encrypted=encrypt_secret("whsec_1"), event_types=[], status="active",
    )
    db.add(ep)
    db.flush()
    ev = Event(account_id=account_id, type="t.e", payload={}, idempotency_key=f"k-{uuid.uuid4()}")
    db.add(ev)
    db.flush()
    d = Delivery(account_id=account_id, event_id=ev.id, endpoint_id=ep.id, **fields)
    db.add(d)
    db.commit()
    return d


def _result(delivery: Delivery, attempt_no: int, ok: bool) -> DeliveryResult:
    return DeliveryResult(
        claim_token=delivery.claim_token,
        delivery_id=delivery.id, attempt_no=attempt_no,
        started_at=datetime.now(timezone.utc), duration_ms=5,
        response_status=200 if ok else 500, error=None if ok else "HTTP 500", is_success=ok,
    )


def test_stale_worker_cannot_overwrite_reclaimed_delivery(db_session: Session, create_account):
    acc = create_account("fencing@example.com")
    d = _make_delivery(
        db_session, uuid.UUID(acc["id"]),
        status="in_flight", attempt_count=2, claim_token=uuid.uuid4(),
        lease_until=datetime.now(timezone.utc) + timedelta(seconds=60),
    )

    # Worker A (attempt 1) was slow; worker B reclaimed the row (attempt 2). A reports late.
    record_delivery_attempt(db_session, _result(d, attempt_no=1, ok=True))

    db_session.refresh(d)
    assert d.status == "in_flight", "stale result must not change the new owner's state"
    assert d.attempt_count == 2
    assert d.lease_until is not None

    # The current owner (attempt 2) can still finish the delivery normally.
    record_delivery_attempt(db_session, _result(d, attempt_no=2, ok=True))
    db_session.refresh(d)
    assert d.status == "succeeded"
    audited = db_session.query(DeliveryAttempt).filter(DeliveryAttempt.delivery_id == d.id).count()
    assert audited == 2  # the stale attempt is still audited, because the request really happened


def test_claim_returns_oldest_due_delivery_first(db_session: Session, create_account):
    acc_id = uuid.UUID(create_account("ordering@example.com")["id"])
    newest = _make_delivery(db_session, acc_id, status="pending",
                            next_attempt_at=datetime(2000, 1, 3, tzinfo=timezone.utc))
    oldest = _make_delivery(db_session, acc_id, status="pending",
                            next_attempt_at=datetime(2000, 1, 1, tzinfo=timezone.utc))
    middle = _make_delivery(db_session, acc_id, status="pending",
                            next_attempt_at=datetime(2000, 1, 2, tzinfo=timezone.utc))

    claimed = claim_deliveries(db_session, batch_size=1, lease_seconds=60)

    assert [c.id for c in claimed] == [oldest.id]
    assert newest.id != oldest.id != middle.id


# ── Concurrent duplicate ingestion ─────────────────────────────────────────

def test_concurrent_duplicate_ingestion_returns_winner_not_error():
    """
    Transaction A has inserted the event but not committed. A concurrent request with the same
    Idempotency-Key blocks on the unique index, then hits IntegrityError once A commits.
    It must resolve to the winner (is_created=False), not crash.
    """
    sess_a, sess_b = TestingSessionLocal(), TestingSessionLocal()
    account_id = None
    outcome: dict = {}
    try:
        acc = Account(email=f"race_{uuid.uuid4()}@example.com", password_hash="x")
        sess_a.add(acc)
        sess_a.commit()
        account_id = acc.id

        key, payload = f"race-{uuid.uuid4()}", {"n": 1}
        sess_a.add(Event(account_id=account_id, type="race.test", payload=payload, idempotency_key=key))
        sess_a.flush()  # holds the unique-index entry, uncommitted

        def worker() -> None:
            try:
                outcome["value"] = ingest_event(sess_b, account_id, "race.test", payload, key)
            except Exception as exc:  # noqa: BLE001
                outcome["error"] = exc

        t = threading.Thread(target=worker)
        t.start()
        time.sleep(0.5)
        assert t.is_alive(), "second request should be blocked behind the uncommitted insert"

        sess_a.commit()
        t.join(timeout=10)

        assert "error" not in outcome, f"duplicate raised {outcome.get('error')!r}"
        event, created = outcome["value"]
        assert created is False
        assert event.idempotency_key == key
    finally:
        sess_b.close()
        try:
            sess_a.rollback()
            if account_id:
                row = sess_a.get(Account, account_id)
                if row:
                    sess_a.delete(row)
                    sess_a.commit()
        finally:
            sess_a.close()


# ── Config and helpers ─────────────────────────────────────────────────────

def test_production_rejects_invalid_fernet_key():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None, database_url="postgresql+psycopg://u:p@h/db",
            app_env="production", jwt_secret="j" * 40, fernet_key="not-a-valid-fernet-key",
        )


def test_production_accepts_valid_fernet_key():
    s = Settings(
        _env_file=None, database_url="postgresql+psycopg://u:p@h/db",
        app_env="production", jwt_secret="j" * 40, fernet_key=Fernet.generate_key().decode(),
    )
    assert s.app_env == "production"


def test_lease_covers_worst_case_batch():
    # 50 deliveries, 10 at a time, 10 s timeout each -> 5 waves = 50 s, plus margin
    assert compute_lease_seconds(50, 10, 10.0, base_lease=60) == 80
    # never shorter than the configured base lease
    assert compute_lease_seconds(5, 10, 1.0, base_lease=60) == 60


def test_breaker_deferral_adds_bounded_jitter():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    low = compute_breaker_deferral(now=now, open_seconds=60, rng=lambda a, b: a)
    high = compute_breaker_deferral(now=now, open_seconds=60, rng=lambda a, b: b)
    assert low == now + timedelta(seconds=60)
    assert high == now + timedelta(seconds=75)