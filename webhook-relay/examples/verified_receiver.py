"""Single-endpoint reference receiver. Run uvicorn examples.verified_receiver:from_env --factory."""
import json
import os
from contextlib import closing
import sqlite3

from fastapi import FastAPI, Request, Response
from starlette.concurrency import run_in_threadpool

from app.services.signature_v2 import VerifiedWebhook, verify_v2


def apply_once(database: str, msg: VerifiedWebhook) -> None:
    # SQLite's unique constraint arbitrates concurrent requests across connections.
    with closing(sqlite3.connect(database)) as db, db:
        inserted = db.execute(
            "INSERT INTO inbox(delivery_id,event_id) VALUES (?,?) ON CONFLICT(delivery_id) DO NOTHING",
            (msg.delivery_id, msg.event_id),
        )
        if inserted.rowcount:
            db.execute(
                "INSERT INTO event_counts(kind,total) VALUES (?,1) "
                "ON CONFLICT(kind) DO UPDATE SET total=total+1", (msg.event_type,),
            )


def create_receiver(secret: str, database: str) -> FastAPI:
    if not secret:
        raise ValueError("Configure an endpoint signing secret")
    with closing(sqlite3.connect(database)) as db, db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS inbox(delivery_id TEXT PRIMARY KEY, event_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS event_counts(kind TEXT PRIMARY KEY, total INTEGER NOT NULL);
        """)
    app = FastAPI()

    @app.post("/webhook")
    async def receive(request: Request):
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 512 * 1024:
                return Response(status_code=413)
            body.extend(chunk)
        raw = bytes(body)
        msg = verify_v2(secret, raw, request.scope["headers"])
        if msg is None:
            return Response(status_code=401)
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            return Response(status_code=400)
        if not isinstance(payload, dict):
            return Response(status_code=400)
        await run_in_threadpool(apply_once, database, msg)
        return Response(status_code=204)

    return app


def from_env() -> FastAPI:
    return create_receiver(os.environ["WEBHOOK_SECRET"], os.environ["INBOX_DB"])
