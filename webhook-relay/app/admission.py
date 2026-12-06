"""Bound request admission before FastAPI reads JSON or resolves route dependencies."""
import asyncio
import hashlib
from threading import BoundedSemaphore

import anyio
import redis
from fastapi import HTTPException
from starlette._utils import get_route_path
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from app.config import settings
from app.redis_client import get_redis
from app.services.rate_limiter import check_rate_limit, RateLimitExceeded


def login_quota(kind: str, identity: str, limit: int) -> None:
    key = hashlib.sha256(identity.encode()).hexdigest()
    try:
        check_rate_limit(get_redis(), f"login:{kind}:{key}", limit=limit,
                         window_seconds=settings.login_window_seconds, fail_open=False)
    except RateLimitExceeded:
        raise HTTPException(429, "Too many login attempts. Try again later.",
                            headers={"Retry-After": str(settings.login_window_seconds)})
    except redis.RedisError:
        raise HTTPException(503, "Login temporarily unavailable.", headers={"Retry-After": "1"})


def declared_size(headers: Headers, limit: int) -> int | None:
    lengths = headers.getlist("content-length")
    if not lengths:
        return None
    if len(lengths) != 1 or "transfer-encoding" in headers:
        raise HTTPException(400, "Ambiguous request framing")
    value = lengths[0]
    if not value.isascii() or not value.isdecimal():
        raise HTTPException(400, "Invalid Content-Length")
    digits = value.lstrip("0") or "0"
    if len(digits) > len(str(limit)) or int(digits) > limit:
        raise HTTPException(413, "Request body too large")
    return int(digits)


class AdmissionMiddleware:
    def __init__(self, app):
        self.app = app
        self.body_slots = BoundedSemaphore(settings.request_concurrency)
        self.auth_slots = BoundedSemaphore(settings.auth_concurrency)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = get_route_path(scope).rstrip("/")
        headers = Headers(scope=scope)
        auth = path.startswith("/auth/")
        limit = min(settings.auth_body_bytes, settings.request_body_bytes) if auth else settings.request_body_bytes
        acquired = []
        try:
            size = declared_size(headers, limit)
            if any(v.strip().lower() != "identity" for v in headers.getlist("content-encoding")):
                raise HTTPException(415, "Only identity request encoding is supported")
            if scope["method"] in {"GET", "HEAD", "OPTIONS"} and size in (None, 0) and "transfer-encoding" not in headers:
                return await self.app(scope, receive, send)

            for slot in ([self.auth_slots, self.body_slots] if auth else [self.body_slots]):
                if not slot.acquire(blocking=False):
                    raise HTTPException(503, "Server busy. Try again later.", headers={"Retry-After": "1"})
                acquired.append(slot)

            if scope["method"] == "POST" and path == "/auth/login":
                peer = scope.get("client")
                await anyio.to_thread.run_sync(login_quota, "ip", peer[0] if peer else "unknown",
                                               settings.login_ip_limit)
            # Stop at the first excessive chunk. Never join a list of attacker-sized chunks.
            body = bytearray()
            try:
                async with asyncio.timeout(settings.request_body_timeout):
                    while True:
                        msg = await receive()
                        if msg["type"] == "http.disconnect":
                            return
                        chunk = msg.get("body", b"")
                        total = len(body) + len(chunk)
                        if total > limit:
                            raise HTTPException(413, "Request body too large")
                        if size is not None and total > size:
                            raise HTTPException(400, "Content-Length mismatch")
                        body.extend(chunk)
                        if not msg.get("more_body"):
                            break
            except TimeoutError:
                raise HTTPException(408, "Request body timed out")
            if size is not None and len(body) != size:
                raise HTTPException(400, "Content-Length mismatch")
            payload = bytes(body)
            del body
            delivered = False

            async def admitted_receive():
                nonlocal delivered, payload
                if delivered:
                    return await receive()
                delivered = True
                message = {"type": "http.request", "body": payload, "more_body": False}
                payload = b""
                return message

            await self.app(scope, admitted_receive, send)
        except HTTPException as exc:
            await JSONResponse({"detail": exc.detail}, status_code=exc.status_code,
                               headers=exc.headers)(scope, receive, send)
        finally:
            for slot in reversed(acquired):
                slot.release()
