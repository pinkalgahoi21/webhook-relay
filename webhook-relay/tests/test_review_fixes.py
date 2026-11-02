"""Regression tests for issues found in the code review (pure-logic, no DB needed)."""

import ipaddress

import pytest

from app.metrics import MAX_EVENT_TYPE_LABELS, event_type_label
from app.logging import mask_sensitive_data
from app.security.ssrf import is_ip_disallowed
from app.services.retry import compute_backoff_delay
from app.services.signing import compute_signature, verify_signature


def test_nat64_embedding_private_ipv4_is_disallowed():
    assert is_ip_disallowed(ipaddress.ip_address("64:ff9b::7f00:1"))  # 127.0.0.1
    assert is_ip_disallowed(ipaddress.ip_address("64:ff9b::a00:1"))  # 10.0.0.1
    assert not is_ip_disallowed(ipaddress.ip_address("64:ff9b::808:808"))  # 8.8.8.8


def test_verify_signature_non_ascii_returns_false_not_typeerror():
    header, ts = compute_signature("whsec_x", "{}", timestamp=1_700_000_000)
    assert verify_signature("whsec_x", "{}", header, current_time=ts)
    assert verify_signature("whsec_x", "{}", f"t={ts},v1=é", current_time=ts) is False


def test_backoff_does_not_overflow_for_huge_attempt_numbers():
    delay = compute_backoff_delay(5000, base_delay=10, max_delay=3600, rng=lambda a, b: b)
    assert delay == 3600


def test_event_type_label_is_bounded():
    labels = {event_type_label(f"evt.{i}") for i in range(MAX_EVENT_TYPE_LABELS + 50)}
    assert "other" in labels
    assert len(labels) <= MAX_EVENT_TYPE_LABELS + 1


def test_log_redaction_recurses_into_nested_structures():
    out = mask_sensitive_data(
        None, "info", {"headers": {"Authorization": "Bearer x"}, "items": [{"password": "p"}], "ok": 1}
    )
    assert out["headers"]["Authorization"] == "[REDACTED]"
    assert out["items"][0]["password"] == "[REDACTED]"
    assert out["ok"] == 1


class TestApiValidation:
    def _key(self, client, create_account, email):
        acc = create_account(email)
        return client.post("/api-keys", headers=acc["headers"], json={"name": "k"}).json()["key"]

    def test_email_is_case_insensitive(self, client):
        r1 = client.post("/auth/signup", json={"email": "Case@Example.com", "password": "securepassword123"})
        assert r1.status_code == 201
        assert r1.json()["email"] == "case@example.com"
        r2 = client.post("/auth/signup", json={"email": "case@example.COM", "password": "securepassword123"})
        assert r2.status_code == 409
        login = client.post("/auth/login", json={"email": "CASE@example.com", "password": "securepassword123"})
        assert login.status_code == 200

    def test_overlong_idempotency_key_is_422_not_500(self, client, create_account):
        key = self._key(client, create_account, "longkey@example.com")
        r = client.post(
            "/events",
            headers={"X-API-Key": key, "Idempotency-Key": "k" * 256},
            json={"type": "a.b", "payload": {}},
        )
        assert r.status_code == 422

    def test_event_type_with_control_chars_or_unicode_is_422(self, client, create_account):
        key = self._key(client, create_account, "badtype@example.com")
        for bad in ["a\nb", "café", "has space"]:
            r = client.post(
                "/events",
                headers={"X-API-Key": key, "Idempotency-Key": f"k-{abs(hash(bad))}"},
                json={"type": bad, "payload": {}},
            )
            assert r.status_code == 422, bad

    def test_oversized_payload_is_413(self, client, create_account, monkeypatch):
        from app.config import settings

        monkeypatch.setattr(settings, "max_event_payload_bytes", 100)
        key = self._key(client, create_account, "bigpayload@example.com")
        r = client.post(
            "/events",
            headers={"X-API-Key": key, "Idempotency-Key": "big-1"},
            json={"type": "a.b", "payload": {"blob": "x" * 500}},
        )
        assert r.status_code == 413

    def test_overlong_endpoint_url_is_422(self, client, create_account):
        acc = create_account("longurl@example.com")
        r = client.post(
            "/endpoints", headers=acc["headers"], json={"url": "https://example.com/" + "a" * 2100}
        )
        assert r.status_code == 422
