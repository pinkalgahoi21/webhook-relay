"""Admission and response-preview contract tests using synthetic inputs."""
import asyncio
import pickle
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient

from fastapi import FastAPI
from sqlalchemy.orm import Session
from types import SimpleNamespace
from app.db import get_db
from app.main import app
from app.services.delivery import _post_with_caps


def test_large_login_body_rejected_before_json():
    with TestClient(app) as client:
        result = client.post("/auth/login", content=b"x" * 32768,
                             headers={"Content-Type": "application/json"})
    assert result.status_code == 413


class DiagnosticStream(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks
        self.reads = 0
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            self.reads += 1
            yield chunk

    async def aclose(self):
        self.closed = True


async def preview(status, stream, headers=None):
    async def receiver(request):
        return httpx.Response(status, stream=stream, headers=headers)
    async with httpx.AsyncClient(transport=httpx.MockTransport(receiver)) as client:
        return await _post_with_caps(client, "https://fixture.invalid", b"{}", {})


@pytest.mark.asyncio
async def test_success_does_not_consume_diagnostic_body():
    stream = DiagnosticStream([b"unused"])
    assert await preview(204, stream) == (204, "")
    assert stream.closed and stream.reads == 0

from starlette.requests import Request
from starlette.responses import Response
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
from app.admission import AdmissionMiddleware
from app.config import settings
from app.routers import auth
from app.security import passwords
from app.services.delivery import dispatch_single_delivery
from tests.test_hardening import _claimed


def scope(headers=(), path="/events", peer="192.0.2.41"):
    return {"type": "http", "method": "POST", "path": path, "root_path": "",
            "headers": [(k.encode(), v.encode()) for k, v in headers],
            "client": (peer, 1234), "query_string": b"", "scheme": "http"}


async def invoke(application, request_scope, chunks):
    messages = []
    iterator = iter(chunks)
    async def receive():
        return next(iterator)
    async def send(message):
        messages.append(message)
    await application(request_scope, receive, send)
    return messages[0]["status"]


def chunk(data, more=False):
    return {"type": "http.request", "body": data, "more_body": more}


@pytest.mark.asyncio
@pytest.mark.parametrize(("headers", "parts", "status"), [
    ([], [chunk(b"123", True), chunk(b"45")], 200),
    ([("transfer-encoding", "chunked")], [chunk(b"123", True), chunk(b"456", True)], 413),
    ([], [chunk(b"123456", True)], 413),
    ([("content-length", "6")], [], 413),
    ([("content-length", "+2")], [], 400),
    ([("content-length", "2"), ("content-length", "2")], [], 400),
    ([("content-length", "3"), ("transfer-encoding", "chunked")], [], 400),
    ([("content-length", "3")], [chunk(b"12")], 400),
    ([("content-length", "2")], [chunk(b"123")], 400),
    ([("content-encoding", "gzip")], [], 415),
])
async def test_actual_stream_admission(monkeypatch, headers, parts, status):
    monkeypatch.setattr(settings, "request_body_bytes", 5)
    parsed = []
    async def handler(asgi_scope, receive, send):
        parsed.append(await Request(asgi_scope, receive).json())
        await Response()(asgi_scope, receive, send)
    assert await invoke(AdmissionMiddleware(handler), scope(headers), parts) == status
    assert parsed == ([12345] if status == 200 else [])


@pytest.mark.asyncio
async def test_busy_auth_and_cancelled_upload_release_capacity(monkeypatch):
    monkeypatch.setattr(settings, "auth_concurrency", 1)
    entered = asyncio.Event()
    async def blocked():
        entered.set()
        await asyncio.Future()
    async def handler(s, r, send):
        await Response()(s, r, send)
    middleware = AdmissionMiddleware(handler)
    auth_scope = scope(path="/auth/verify-otp")
    active = asyncio.create_task(middleware(auth_scope, blocked, None))
    await asyncio.wait_for(entered.wait(), 1)
    assert await invoke(middleware, auth_scope, []) == 503
    active.cancel()
    with pytest.raises(asyncio.CancelledError):
        await active
    assert await invoke(middleware, auth_scope, [chunk(b"{}")]) == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(("peer", "expected"), [("192.0.2.41", "192.0.2.41"), ("192.0.2.10", "198.51.100.22")])
async def test_proxy_identity_only_from_trusted_peer(monkeypatch, peer, expected):
    calls = []
    monkeypatch.setattr("app.admission.login_quota", lambda kind, key, limit: calls.append(key))
    async def handler(s, r, send):
        await Response()(s, r, send)
    server = ProxyHeadersMiddleware(AdmissionMiddleware(handler), trusted_hosts=["192.0.2.10"])
    headers = [("x-forwarded-for", "198.51.100.22")]
    assert await invoke(server, scope(headers, path="/auth/login", peer=peer), [chunk(b"{}")]) == 200
    assert calls == [expected]


def test_login_quota_precedes_parse_and_password_work(client, monkeypatch):
    monkeypatch.setattr(settings, "login_ip_limit", 2)
    monkeypatch.setattr(settings, "login_account_limit", 1)
    calls = []
    monkeypatch.setattr(auth, "verify_password", lambda *args: calls.append(1) or False)
    credentials = {"email": "unknown@example.com", "password": "wrong"}
    assert client.post("/auth/login", json=credentials).status_code == 401
    assert client.post("/auth/login", json=credentials).status_code == 429
    monkeypatch.setattr(Request, "json", lambda *a: pytest.fail("JSON parser reached"))
    assert client.post("/auth/login", json=credentials).status_code == 429
    assert calls == [1]


def test_hash_capacity_is_held_by_computing_thread(monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    class Hasher:
        def verify(self, *args):
            entered.set()
            assert release.wait(timeout=3)
            return True
    monkeypatch.setattr(passwords, "_ph", Hasher())
    monkeypatch.setattr(passwords, "_hash_slots", threading.BoundedSemaphore(1))
    with ThreadPoolExecutor(max_workers=1) as pool:
        active = pool.submit(passwords.verify_password, "fixture", "fixture")
        try:
            assert entered.wait(timeout=1)
            with pytest.raises(auth.HTTPException) as full:
                passwords.verify_password("fixture", "fixture")
            assert full.value.status_code == 503
        finally:
            release.set()
        assert active.result()
    assert passwords.verify_password("fixture", "fixture")


@pytest.mark.asyncio
@pytest.mark.parametrize(("data", "headers", "expected"), [
    ([b"x"*4096], {}, "x"*4096),
    ([b"x"*4095, b"yz", b"never"], {"transfer-encoding": "chunked"}, "x"*4095+"y"),
    ([b"a"*8192, b"never"], {"content-length": "1"}, "a"*4096),
    ([b"a"*4095+b"\xc3", b"\xa9"], {}, "a"*4095+"\ufffd"),
    ([b"bad\xff"], {}, "bad\ufffd"),
    ([b"bad encoding"], {"content-encoding": "gzip"}, "[encoded response preview omitted]"),
    ([b"unused"], {"content-encoding": "custom"}, "[encoded response preview omitted]"),
])
async def test_raw_response_boundaries(data, headers, expected):
    stream = DiagnosticStream(data)
    assert await preview(503, stream, headers) == (503, expected)
    assert stream.closed
    if "content-encoding" in headers:
        assert stream.reads == 0
    if b"never" in data:
        assert stream.reads < len(data)


@pytest.mark.asyncio
async def test_compressed_success_and_parallel_failure_previews():
    import gzip
    fixture = gzip.compress(b"a" * 32768)
    streams = [DiagnosticStream([fixture]) for _ in range(4)]
    results = await asyncio.gather(*(preview(code, stream, {"content-encoding":"gzip"})
                                    for code, stream in zip([200, 500, 500, 500], streams)))
    assert results[0] == (200, "")
    assert all(s.closed and not s.reads for s in streams)


@pytest.mark.asyncio
async def test_identity_request_and_bounded_ipc_result(monkeypatch):
    monkeypatch.setattr("app.services.delivery.validate_url_ssrf", lambda *a, **kw: None)
    async def receiver(request):
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(502, stream=DiagnosticStream([b"x" * 65536]))
    async with httpx.AsyncClient(transport=httpx.MockTransport(receiver)) as outbound:
        result = await dispatch_single_delivery(outbound, _claimed())
    assert result.response_status == 502 and result.error == "HTTP 502: " + "x"*200
    assert len(pickle.dumps(result)) < 2048


def test_concurrent_login_fails_fast_and_next_request_can_authenticate(fake_redis, monkeypatch):
    from tests.conftest import test_engine
    monkeypatch.setattr(settings, "auth_concurrency", 1)
    service = FastAPI()
    service.add_middleware(AdmissionMiddleware)
    service.include_router(auth.router)
    def database():
        with Session(test_engine) as db:
            yield db
    service.dependency_overrides[get_db] = database
    entered, release = threading.Event(), threading.Event()
    def verify(*args):
        entered.set()
        assert release.wait(timeout=5)
        return False
    monkeypatch.setattr(auth, "verify_password", verify)
    credentials = {"email": "synthetic@example.com", "password": "fixture"}
    with TestClient(service) as login, ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(login.post, "/auth/login", json=credentials)
        try:
            assert entered.wait(timeout=2)
            assert login.post("/auth/login", json=credentials).status_code == 503
        finally:
            release.set()
        assert first.result(timeout=2).status_code == 401
        assert login.post("/auth/login", json=credentials).status_code == 401


def test_temporary_rate_window_recovers(client, monkeypatch):
    from app.services import rate_limiter
    now = 60
    monkeypatch.setattr(rate_limiter, "time", SimpleNamespace(time=lambda: now))
    monkeypatch.setattr(settings, "login_account_limit", 1)
    credentials = {"email": "nobody@example.com", "password": "fixture"}
    assert client.post("/auth/login", json=credentials).status_code == 401
    assert client.post("/auth/login", json=credentials).status_code == 429
    now += settings.login_window_seconds
    assert client.post("/auth/login", json=credentials).status_code == 401


@pytest.mark.asyncio
async def test_upload_timeout_and_malformed_json(client, monkeypatch):
    monkeypatch.setattr(settings, "request_body_timeout", 0.05)
    replies = []
    async def send(message):
        replies.append(message)
    async def receive():
        await asyncio.Future()
    await AdmissionMiddleware(None)(scope(), receive, send)
    assert replies[0]["status"] == 408
    assert client.post("/auth/login", content=b"{", headers={"content-type":"application/json"}).status_code == 422


def test_redis_failure_rejects_login_before_argon(client, fake_redis, monkeypatch):
    import redis
    def unavailable(*args):
        raise redis.ConnectionError("fixture unavailable")
    monkeypatch.setattr(fake_redis, "eval", unavailable)
    monkeypatch.setattr(auth, "verify_password", lambda *args: pytest.fail("Argon2 reached"))
    assert client.post("/auth/login", json={"email":"nobody@example.com","password":"fixture"}).status_code == 503
