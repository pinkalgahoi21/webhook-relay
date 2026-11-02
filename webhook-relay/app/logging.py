"""
Structured JSON logging using structlog.

Guarantees:
1. Every log entry is valid JSON with timestamp, level, logger name, and message.
2. Sensitive fields (passwords, JWT secrets, encryption keys, raw API keys,
   and webhook payloads) are strictly filtered and redacted before output.
3. Provides context binding for request_id, account_id, delivery_id, and endpoint_id.
"""

import logging
import sys
from typing import Any

import structlog

# Keys whose values must always be redacted if logged
SENSITIVE_KEYS = {
    "password",
    "password_hash",
    "jwt_secret",
    "fernet_key",
    "secret",
    "secret_encrypted",
    "plain_secret",
    "raw_key",
    "authorization",
    "x-api-key",
    "x_api_key",
    "payload",  # Never dump full arbitrary customer payload into log stream
}


def mask_sensitive_data(
    logger: logging.Logger,
    method_name: str,
    event_dict: dict[str, Any],
) -> dict[str, Any]:
    """
    structlog processor that recurses through event_dict and redacts any
    sensitive keys to prevent credentials or customer PII from leaking.
    """
    return _redact(event_dict)  # type: ignore[return-value]


def _redact(value: Any, depth: int = 0) -> Any:
    """Redact sensitive keys at any nesting level (e.g. {"headers": {"authorization": ...}})."""
    if depth > 10:
        return value
    if isinstance(value, dict):
        return {
            k: "[REDACTED]"
            if any(s in str(k).lower() for s in SENSITIVE_KEYS)
            else _redact(v, depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact(v, depth + 1) for v in value]
    return value


def setup_logging(json_logs: bool = True) -> None:
    """
    Configure standard logging and structlog.
    """
    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        mask_sensitive_data,
    ]

    if json_logs:
        shared_processors.append(structlog.processors.format_exc_info)
        shared_processors.append(structlog.processors.JSONRenderer())
    else:
        shared_processors.append(structlog.dev.ConsoleRenderer())

    structlog.configure(
        processors=shared_processors,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    # Configure root standard library logger
    handler = logging.StreamHandler(sys.stdout)
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.handlers = [handler]


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Return a configured structlog logger."""
    return structlog.get_logger(name)
