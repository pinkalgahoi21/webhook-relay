"""Deployment regressions that do not require a running database."""
from unittest.mock import MagicMock

import fakeredis
import pytest
import redis
from fastapi import HTTPException

from app.config import settings
from app.routers import auth
from app.schemas.auth import RequestOtpRequest, SignupRequest, VerifyOtpSignupRequest
from app.security.ssrf import SSRFError, validate_url_ssrf
from app.services.email import send_otp_email


@pytest.fixture
def otp_backend(monkeypatch):
    r = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(auth, "get_redis", lambda: r)
    monkeypatch.setattr(auth, "send_otp_email", lambda *args: True)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    return r, db


def test_production_signup_cannot_bypass_email_verification(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    db = MagicMock()
    with pytest.raises(HTTPException) as err:
        auth.signup(SignupRequest(email="a@example.com", password="password123"), db)
    assert err.value.status_code == 403
    db.add.assert_not_called()


def test_otp_request_fails_when_redis_is_down(otp_backend, monkeypatch):
    r, db = otp_backend
    monkeypatch.setattr(r, "eval", MagicMock(side_effect=redis.ConnectionError))
    with pytest.raises(HTTPException) as err:
        auth.request_signup_otp(RequestOtpRequest(email="a@example.com", password="password123"), db)
    assert err.value.status_code == 503


def test_production_otp_does_not_claim_email_was_sent(otp_backend, monkeypatch):
    _, db = otp_backend
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(auth, "send_otp_email", lambda *args: False)
    with pytest.raises(HTTPException) as err:
        auth.request_signup_otp(RequestOtpRequest(email="a@example.com", password="password123"), db)
    assert err.value.status_code == 503


def test_otp_guessing_is_limited(otp_backend):
    r, db = otp_backend
    r.setex("otp:signup:a@example.com", 600, "123456")
    body = VerifyOtpSignupRequest(email="a@example.com", password="password123", otp="999999")
    for _ in range(5):
        with pytest.raises(HTTPException) as err:
            auth.verify_signup_otp(body, db)
        assert err.value.status_code == 400
    with pytest.raises(HTTPException) as err:
        auth.verify_signup_otp(body, db)
    assert err.value.status_code == 429
    db.add.assert_not_called()


def test_otp_send_is_limited(otp_backend):
    _, db = otp_backend
    body = RequestOtpRequest(email="a@example.com", password="password123")
    for _ in range(3):
        auth.request_signup_otp(body, db)
    with pytest.raises(HTTPException) as err:
        auth.request_signup_otp(body, db)
    assert err.value.status_code == 429


def test_missing_production_smtp_does_not_log_code(monkeypatch, capsys):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "smtp_host", None)
    assert send_otp_email("a@example.com", "654321") is False
    assert "654321" not in capsys.readouterr().out


@pytest.mark.parametrize("url", ["https://[bad", "https://example.com:bad/", "https://example.com:99999/", "https://user:pass@example.com/"])
def test_invalid_destination_urls_are_validation_errors(url):
    with pytest.raises(SSRFError):
        validate_url_ssrf(url)
