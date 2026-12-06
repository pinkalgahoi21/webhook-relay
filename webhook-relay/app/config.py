"""
Application settings loaded from environment variables / .env file.

pydantic-settings reads fields from the environment first, then falls back
to the .env file.  Every secret lives here; nothing is hard-coded elsewhere.
"""

from typing import ClassVar
from ipaddress import ip_address

from cryptography.fernet import Fernet
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.services.signature_v2 import V1_SUNSET


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # ── Database ──────────────────────────────────────────────────────────
    database_url: str  # postgresql+psycopg://user:pass@host:port/db

    # ── Redis ─────────────────────────────────────────────────────────────
    redis_url: str = "redis://localhost:6379/0"

    # ── JWT ───────────────────────────────────────────────────────────────
    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24  # 24 hours

    # ── Endpoint secret encryption (Fernet) ───────────────────────────────
    # Must be a URL-safe base64-encoded 32-byte key.
    # Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    fernet_key: str = "change-me-in-production-generate-a-real-key"

    # Absolute migration sunset: 2027-02-01 00:00 UTC. Zero sends only v2.
    webhook_v1_until: int = Field(default=0, ge=0, le=V1_SUNSET)
    forwarded_allow_ips: str = ""
    request_body_bytes: int = Field(default=512 * 1024, gt=0)
    auth_body_bytes: int = Field(default=16 * 1024, gt=0)
    request_body_timeout: float = Field(default=10.0, gt=0, allow_inf_nan=False)
    request_concurrency: int = Field(default=64, gt=0)
    auth_concurrency: int = Field(default=2, gt=0)
    login_ip_limit: int = Field(default=30, gt=0)
    login_account_limit: int = Field(default=10, gt=0)
    login_window_seconds: int = Field(default=60, gt=0)

    # Worker settings
    worker_poll_interval: float = 2.0       # seconds between DB polls
    worker_batch_size: int = Field(default=50, gt=0)             # deliveries claimed per poll
    worker_concurrency: int = Field(default=10, gt=0)            # max concurrent HTTP sends
    worker_lease_seconds: int = 60          # how long a claim is held
    worker_delivery_timeout: float = Field(default=10.0, gt=0, allow_inf_nan=False)
    worker_persist_timeout: float = Field(default=5.0, gt=0, allow_inf_nan=False)
    worker_max_response_bytes: int = Field(default=4096, gt=0)  # hard ceiling also applies in the reader
    worker_metrics_port: int = 9100         # worker's own Prometheus endpoint; 0 disables it

    # ── Retry ─────────────────────────────────────────────────────────────
    retry_max_attempts: int = 5
    retry_base_delay: float = 10.0   # seconds
    retry_max_delay: float = 3600.0  # 1 hour cap

    # ── Rate limiting (Redis fixed-window per API key) ─────────────────────
    rate_limit_requests: int = 100
    rate_limit_window_seconds: int = 60

    # ── Circuit breaker ───────────────────────────────────────────────────
    breaker_failure_threshold: int = 5    # consecutive failures → open
    breaker_open_seconds: int = 60        # how long open state lasts
    breaker_half_open_max: int = 1        # probes allowed in half-open

    # ── Ingestion limits ──────────────────────────────────────────────────
    max_event_payload_bytes: int = 256 * 1024  # serialized JSON size of one event payload

    # ── attempt retention ─────────────────────────────────────────────────
    attempts_retention_days: int = 30

    # ── App ───────────────────────────────────────────────────────────────
    app_env: str = "development"          # "production" tightens some checks
    allow_local_receiver: bool = False    # Set true in docker-compose / demo to allow mock-receiver

    # ── SMTP Email Service (Used for sending OTP verification emails) ─────
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from_email: str | None = None
    smtp_tls: bool = True

    KNOWN_DEV_JWT_SECRETS: ClassVar[set[str]] = {
        "change-me-in-production",
        "dev-jwt-secret-not-for-production",
        "relay-dev-jwt-secret-min-32-chars-long",
    }
    KNOWN_DEV_FERNET_KEYS: ClassVar[set[str]] = {
        "change-me-in-production-generate-a-real-key",
        "ZmDfcTF7_60GrrY167zsiPd67pEvs0aGOv2oasOM1Pg=",
        "k4jX9jY7q8L9o1P2r3S4t5U6v7W8x9Y0z1A2b3C4d5E=",
    }

    @field_validator("forwarded_allow_ips")
    @classmethod
    def validate_trusted_peers(cls, value: str) -> str:
        if value:
            for peer in value.split(","):
                ip_address(peer.strip())  # Exact proxy addresses only; no wildcard or subnet.
        return value

    @model_validator(mode="after")
    def validate_production_safety(self) -> "Settings":
        if self.app_env.lower() in ("production", "prod"):
            if self.allow_local_receiver:
                raise ValueError(
                    "ALLOW_LOCAL_RECEIVER cannot be enabled when APP_ENV is 'production'. "
                    "Local receiver bypass violates SSRF protection in production."
                )
            if self.jwt_secret in self.KNOWN_DEV_JWT_SECRETS:
                raise ValueError(
                    f"JWT_SECRET cannot use the development default ({self.jwt_secret!r}) when APP_ENV is 'production'. "
                    "Provide a strong random secret in .env."
                )
            if len(self.jwt_secret) < 32:
                raise ValueError(
                    "JWT_SECRET must be at least 32 characters long in production."
                )
            if self.fernet_key in self.KNOWN_DEV_FERNET_KEYS:
                raise ValueError(
                    f"FERNET_KEY cannot use the development default ({self.fernet_key!r}) when APP_ENV is 'production'. "
                    "Generate a fresh 32-byte urlsafe-base64 key in .env."
                )
            try:
                Fernet(self.fernet_key.encode())
            except Exception as exc:
                raise ValueError(
                    "FERNET_KEY is not a valid Fernet key (32 url-safe base64 bytes). "
                    "Generate one with Fernet.generate_key()."
                ) from exc
        return self


settings = Settings()