"""
Tests for application configuration and production safety validation.

Verifies:
1. ALLOW_LOCAL_RECEIVER defaults to False.
2. The application refuses to start (raises ValidationError) if ALLOW_LOCAL_RECEIVER=True
   when APP_ENV='production'.
3. ALLOW_LOCAL_RECEIVER=True is allowed in development and test environments.
4. ALLOW_LOCAL_RECEIVER=False is accepted in production.
"""

import pytest
from pydantic import ValidationError

from app.config import Settings


def test_allow_local_receiver_defaults_to_false():
    """Verify that ALLOW_LOCAL_RECEIVER defaults to False by default."""
    s = Settings(database_url="postgresql+psycopg://user:pass@localhost:5432/db")
    assert s.allow_local_receiver is False


def test_production_refuses_allow_local_receiver():
    """Verify that enabling ALLOW_LOCAL_RECEIVER in production raises a ValidationError."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            database_url="postgresql+psycopg://user:pass@localhost:5432/db",
            app_env="production",
            allow_local_receiver=True,
        )
    assert "ALLOW_LOCAL_RECEIVER cannot be enabled when APP_ENV is 'production'" in str(exc_info.value)


# Valid production secrets for testing
VALID_PROD_JWT = "a" * 32
VALID_PROD_FERNET = "dGVzdC1mZXJuZXQta2V5LTMyLWJ5dGVzLWxvbmctISE="


def test_production_allows_false_local_receiver():
    """Verify that production allows ALLOW_LOCAL_RECEIVER=False with valid production secrets."""
    s = Settings(
        database_url="postgresql+psycopg://user:pass@localhost:5432/db",
        app_env="production",
        allow_local_receiver=False,
        jwt_secret=VALID_PROD_JWT,
        fernet_key=VALID_PROD_FERNET,
    )
    assert s.app_env == "production"
    assert s.allow_local_receiver is False


@pytest.mark.parametrize("dev_jwt", [
    "change-me-in-production",
    "dev-jwt-secret-not-for-production",
    "relay-dev-jwt-secret-min-32-chars-long",
])
def test_production_refuses_known_dev_jwt_secrets(dev_jwt: str):
    """Verify that production rejects all known development JWT secrets."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            database_url="postgresql+psycopg://user:pass@localhost:5432/db",
            app_env="production",
            jwt_secret=dev_jwt,
            fernet_key=VALID_PROD_FERNET,
        )
    assert "JWT_SECRET cannot use the development default" in str(exc_info.value)


def test_production_refuses_short_jwt_secret():
    """Verify that production requires JWT_SECRET to be at least 32 characters."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            database_url="postgresql+psycopg://user:pass@localhost:5432/db",
            app_env="production",
            jwt_secret="too-short-secret",
            fernet_key=VALID_PROD_FERNET,
        )
    assert "JWT_SECRET must be at least 32 characters long" in str(exc_info.value)


@pytest.mark.parametrize("dev_fernet", [
    "change-me-in-production-generate-a-real-key",
    "ZmDfcTF7_60GrrY167zsiPd67pEvs0aGOv2oasOM1Pg=",
    "k4jX9jY7q8L9o1P2r3S4t5U6v7W8x9Y0z1A2b3C4d5E=",
])
def test_production_refuses_known_dev_fernet_keys(dev_fernet: str):
    """Verify that production rejects all known development Fernet keys."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            database_url="postgresql+psycopg://user:pass@localhost:5432/db",
            app_env="production",
            jwt_secret=VALID_PROD_JWT,
            fernet_key=dev_fernet,
        )
    assert "FERNET_KEY cannot use the development default" in str(exc_info.value)


def test_development_permits_dev_secrets():
    """Verify that development environment accepts default dev secrets without error."""
    s = Settings(
        database_url="postgresql+psycopg://user:pass@localhost:5432/db",
        app_env="development",
        jwt_secret="dev-jwt-secret-not-for-production",
        fernet_key="ZmDfcTF7_60GrrY167zsiPd67pEvs0aGOv2oasOM1Pg=",
    )
    assert s.app_env == "development"



def test_development_permits_allow_local_receiver():
    """Verify that development and test environments permit ALLOW_LOCAL_RECEIVER=True."""
    s_dev = Settings(
        database_url="postgresql+psycopg://user:pass@localhost:5432/db",
        app_env="development",
        allow_local_receiver=True,
    )
    assert s_dev.allow_local_receiver is True

    s_test = Settings(
        database_url="postgresql+psycopg://user:pass@localhost:5432/db",
        app_env="test",
        allow_local_receiver=True,
    )
    assert s_test.allow_local_receiver is True
