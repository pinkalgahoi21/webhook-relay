"""
Mock Webhook Receiver application.

Simulates customer webhook receiver servers with full failure injection:
- Configurable response status codes (e.g. 200, 429, 500, 503)
- Artificial latency / slow responses (delay_ms)
- Random failure rates [0.0 - 1.0]
- Complete outage simulation toggle (/toggle-outage)
- Audit log of all received webhooks (/received)
"""

import asyncio
import json
import os
import random
from typing import Any

from fastapi import FastAPI, Header, Request, Response
from pydantic import BaseModel, Field

from app.services.signature_v2 import verify_v2

app = FastAPI(
    title="Webhook Mock Receiver",
    description="Test receiver supporting failure injection and signature inspection.",
    version="0.1.0",
)


class MockReceiverConfig(BaseModel):
    status_code: int = Field(default=200, ge=100, le=599)
    delay_ms: int = Field(default=0, ge=0, description="Artificial delay before response")
    failure_rate: float = Field(default=0.0, ge=0.0, le=1.0, description="Probability of failure")
    outage: bool = Field(default=False, description="Simulate total receiver outage (returns 503)")


class ReceivedWebhook(BaseModel):
    id: str | None = None
    event: str | None = None
    signature: str | None = None
    headers: dict[str, str]
    body: Any


# Global mutable receiver state
_config = MockReceiverConfig()
_received: list[dict[str, Any]] = []


@app.post("/webhook")
async def receive_webhook(
    request: Request,
    x_webhook_id: str | None = Header(default=None, alias="X-Webhook-Id"),
    x_webhook_event: str | None = Header(default=None, alias="X-Webhook-Event"),
    x_webhook_signature: str | None = Header(default=None, alias="X-Webhook-Signature"),
) -> Response:
    """Receive and record a webhook payload with simulated network conditions."""
    raw_body = await request.body()
    secret = os.getenv("MOCK_WEBHOOK_SECRET")
    if secret and verify_v2(secret, raw_body, request.scope["headers"]) is None:
        return Response(status_code=401)
    try:
        json_body = json.loads(raw_body)
    except Exception:
        json_body = raw_body.decode(errors="replace")

    headers_dict = dict(request.headers)

    # Record webhook
    _received.append({
        "id": x_webhook_id,
        "event": x_webhook_event,
        "signature": x_webhook_signature,
        "headers": headers_dict,
        "body": json_body,
    })

    # 1. Outage mode
    if _config.outage:
        return Response(
            content=json.dumps({"error": "Service Unavailable - simulated outage"}),
            status_code=503,
            media_type="application/json",
        )

    # 2. Artificial latency
    if _config.delay_ms > 0:
        await asyncio.sleep(_config.delay_ms / 1000.0)

    # 3. Probabilistic failure
    if _config.failure_rate > 0.0 and random.random() < _config.failure_rate:
        return Response(
            content=json.dumps({"error": "Random simulated failure"}),
            status_code=500,
            media_type="application/json",
        )

    # 4. Standard configured status
    status = _config.status_code
    return Response(
        content=json.dumps({"status": "received", "code": status}),
        status_code=status,
        media_type="application/json",
    )


@app.get("/config")
def get_config() -> MockReceiverConfig:
    """Get current failure injection configuration."""
    return _config


@app.post("/config")
def update_config(new_config: MockReceiverConfig) -> MockReceiverConfig:
    """Update failure injection parameters."""
    global _config
    _config = new_config
    return _config


@app.post("/toggle-outage")
def toggle_outage() -> dict[str, bool]:
    """Toggle simulated receiver outage on/off."""
    global _config
    _config.outage = not _config.outage
    return {"outage": _config.outage}


@app.get("/received")
def list_received() -> list[dict[str, Any]]:
    """Retrieve all received webhooks."""
    return _received


@app.post("/reset")
def reset_receiver() -> dict[str, str]:
    """Clear received history and reset configuration to 200 OK."""
    global _config, _received
    _config = MockReceiverConfig()
    _received = []
    return {"status": "reset"}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
