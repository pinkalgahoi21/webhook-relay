"""Wire-protocol tests; all keys and destinations are synthetic."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from fastapi.testclient import TestClient
from examples.verified_receiver import create_receiver
from app.services.signing import verify_signature
import httpx
import pytest

from app.services import delivery, signature_v2 as signing
from tests.test_hardening import _claimed

SECRET = "whsec_test"


@pytest.mark.asyncio
async def test_dispatch_authenticates_routing_metadata(monkeypatch):
    captured = []
    monkeypatch.setattr(delivery, "validate_url_ssrf", lambda *args, **kwargs: None)
    async def receiver(request):
        captured.append(request)
        return httpx.Response(204)
    monkeypatch.setattr(signing.time, "time", lambda: 1700000000)
    item = _claimed()
    async with httpx.AsyncClient(transport=httpx.MockTransport(receiver)) as client:
        assert (await delivery.dispatch_single_delivery(client, item)).is_success
        assert (await delivery.dispatch_single_delivery(client, replace(item, event_type="another.type"))).is_success
    req, rerouted = captured
    assert req.headers["X-Webhook-Signature"] != rerouted.headers["X-Webhook-Signature"]
    assert "v2=" in req.headers["X-Webhook-Signature"], "legacy MAC has no routing fields"
    modified = [(k, b"another.type" if k.lower() == b"x-webhook-event" else v)
                for k, v in req.headers.raw]
    assert signing.verify_v2(SECRET, req.content, req.headers.raw)
    assert signing.verify_v2(SECRET, req.content, modified) is None

VECTORS = json.loads(Path(__file__).with_name("signature_vectors.json").read_text())
V = VECTORS[0]
BODY = bytes.fromhex(V["body_hex"])
TS = V["timestamp"]


def headers(v=V, **kwargs):
    return signing.signed_headers(
        v["secret"], bytes.fromhex(v["body_hex"]), v["delivery_id"], v["event_id"],
        v["event_type"], timestamp=v["timestamp"], **kwargs,
    )


def verify(fields, body=BODY, now=TS, secret=V["secret"]):
    return signing.verify_v2(secret, body, httpx.Headers(fields).raw, current_time=now)


@pytest.mark.parametrize("v", VECTORS)
def test_independent_node_vectors(v):
    import hashlib
    import hmac
    assert hmac.new(v["secret"].encode(), bytes.fromhex(v["input_hex"]), hashlib.sha256).hexdigest() == v["digest"]
    fields = headers(v)
    assert fields["X-Webhook-Signature"] == f"t={TS},v2={v['digest']}"
    result = verify(fields, bytes.fromhex(v["body_hex"]))
    assert (result.delivery_id, result.event_id, result.event_type) == (
        v["delivery_id"], v["event_id"], v["event_type"]
    )


@pytest.mark.parametrize(("name", "new"), [
    ("X-Webhook-Id", V["event_id"]), ("X-Webhook-Event-Id", V["delivery_id"]),
    ("X-Webhook-Event", "another.type"), ("X-Webhook-Event", ""), ("X-Webhook-Id", "invalid"),
    ("X-Webhook-Signature", f"t={TS+1},v2={V['digest']}"),
    ("X-Webhook-Signature", f"t={TS},v3={V['digest']}"),
    ("X-Webhook-Signature", f"t=0{TS},v2={V['digest']}"),
    ("X-Webhook-Signature", f"t={TS},t={TS},v2={V['digest']}"),
    ("X-Webhook-Signature", f"t={TS},v2=xyz"),
])
def test_tampered_or_ambiguous_fields(name, new):
    assert verify({**headers(), name: new}) is None


@pytest.mark.parametrize("name", headers().keys())
def test_missing_and_duplicate_fields(name):
    fields = headers()
    value = fields.pop(name)
    assert verify(fields) is None
    assert verify([*fields.items(), (name, value), (name.lower(), value)]) is None


def test_raw_body_and_freshness():
    assert not verify(headers(), BODY + b" ")
    assert not verify(headers(), BODY.replace(b"7", b"8"))
    assert not verify(headers(), secret="wrong-fixture")
    for delta in [-301, 301]:
        assert not verify(headers(), now=TS+delta)
    for delta in [-300, 300]:
        assert verify(headers(), now=TS+delta)


def test_no_delimiter_injection():
    with pytest.raises(ValueError, match="metadata"):
        signing.signed_headers("fixture", BODY, V["delivery_id"], V["event_id"], "a\nb")


def test_dual_sign_migration_has_no_v2_fallback():
    dual = headers(legacy_until=TS+1)
    mac = dual["X-Webhook-Signature"]
    assert verify_signature(V["secret"], BODY.decode(), mac, current_time=TS)
    assert verify(dual)
    assert not verify({**dual, "X-Webhook-Signature":mac.replace(V["digest"], "0"*64)})
    assert not verify({**dual, "X-Webhook-Signature":mac.replace(",v2="+V["digest"], "")})
    assert ",v1=" not in headers(legacy_until=TS)["X-Webhook-Signature"]


def test_verified_receiver_commits_one_effect_concurrently(tmp_path, monkeypatch):
    monkeypatch.setattr(signing.time, "time", lambda: TS)
    dbfile = str(tmp_path / "receiver.sqlite")
    with TestClient(create_receiver(V["secret"], dbfile)) as receiver:
        assert receiver.post("/webhook", content=BODY + b" ", headers=headers()).status_code == 401
        def deliver():
            return receiver.post("/webhook", content=BODY, headers=headers()).status_code
        with ThreadPoolExecutor(2) as workers:
            futures = [workers.submit(deliver) for _ in range(2)]
            assert [future.result(timeout=5) for future in futures] == [204, 204]
    with sqlite3.connect(dbfile) as db:
        assert db.execute("SELECT total FROM event_counts").fetchall() == [(1,)]
        assert db.execute("SELECT delivery_id,event_id FROM inbox").fetchall() == [(V["delivery_id"],V["event_id"])]

def test_receiver_rolls_back_inbox_if_effect_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(signing.time, "time", lambda: TS)
    path = str(tmp_path / "rollback.sqlite")
    with TestClient(create_receiver(V["secret"], path), raise_server_exceptions=False) as receiver:
        with sqlite3.connect(path) as db:
            db.execute("CREATE TRIGGER fail BEFORE INSERT ON event_counts BEGIN SELECT RAISE(ABORT,'fixture'); END")
        assert receiver.post("/webhook", content=BODY, headers=headers()).status_code == 500
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT COUNT(*) FROM inbox").fetchone() == (0,)
            db.execute("DROP TRIGGER fail")
        assert receiver.post("/webhook", content=BODY, headers=headers()).status_code == 204

def test_mock_receiver_can_require_v2(monkeypatch):
    from mock_receiver.main import app
    monkeypatch.setenv("MOCK_WEBHOOK_SECRET", V["secret"])
    monkeypatch.setattr(signing.time, "time", lambda: TS)
    with TestClient(app) as client:
        assert client.post("/webhook", content=BODY+b" ", headers=headers()).status_code == 401
        assert client.post("/webhook", content=BODY, headers=headers()).status_code == 200
