"""
Milestone 1 — /health endpoint tests.

Tests:
1. health_ok: DB is up → 200 {"status": "ok", "db": "ok"}
2. health_db_down: DB unreachable → 503 {"status": "degraded", "db": "error"}
"""

from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.main import app


def test_health_returns_ok(client: TestClient) -> None:
    """Happy path: Postgres is reachable, /health returns 200."""
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["db"] == "ok"


def test_health_returns_503_when_db_down() -> None:
    """
    Sad path: simulate DB failure by patching check_db to raise.
    The endpoint must return 503 with {"status": "degraded"}.
    We use a plain TestClient here (no db_session override needed because
    we're patching at the service level, not the session level).
    """
    with patch("app.main.check_db") as mock_check:
        mock_check.side_effect = OperationalError(
            "could not connect", params=None, orig=None
        )
        with TestClient(app) as c:
            response = c.get("/health")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["db"] == "error"
    assert "detail" in body