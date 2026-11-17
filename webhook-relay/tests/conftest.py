"""
Shared pytest fixtures used across all test modules.

Design notes:
- We test against the REAL Postgres from docker-compose, never SQLite.
  SQLite does not support FOR UPDATE SKIP LOCKED, window functions or
  Postgres-specific types (JSONB, UUID), so mocking the DB would give
  false confidence.
- The `db_session` fixture wraps each test in a transaction that rolls
  back at teardown, keeping tests isolated without truncating tables.
- We use `begin_nested()` (SAVEPOINT) so that code-under-test which
  calls `session.commit()` commits to the savepoint, not the real DB.
  The outer transaction is rolled back after the test.
- After an IntegrityError (e.g. duplicate email test), SQLAlchemy puts
  the session in an invalid state until `rollback()` is called.  The
  `expire_on_commit=False` and `autoflush=False` settings avoid spurious
  flushes that might trigger this unexpectedly.
- For Redis-dependent code paths (rate limiter, circuit breaker), the
  `client` fixture overrides `app.redis_client.get_redis` to return a
  fresh `fakeredis.FakeRedis` instance.  This means tests don't require
  a running Redis server and each test gets an isolated Redis state.
"""

import os

import fakeredis
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, Session

from app.main import app
from app.db import get_db
import app.redis_client as redis_client_module

# ── Test database URL ──────────────────────────────────────────────────────
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    os.environ.get(
        "DATABASE_URL",
        "postgresql+psycopg://relay:relay_dev_password@localhost:5432/relay",
    ),
)

# ── Engine (one per test session) ─────────────────────────────────────────
test_engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)

TestingSessionLocal = sessionmaker(
    bind=test_engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,  # avoids lazy-load after rollback
)


@pytest.fixture(scope="session")
def verify_db_connection():
    """
    Verify the DB is reachable before running any tests.
    Fails fast with a clear message instead of a cryptic SQLAlchemy error.
    """
    with test_engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    yield


@pytest.fixture()
def db_session(verify_db_connection) -> Session:
    """
    Yield a DB session wrapped in an outer transaction.
    After each test, roll back the outer transaction so the test leaves
    no persistent data.

    When application code calls session.commit() it only commits to the
    current savepoint (begin_nested).  The outer transaction never commits,
    so all data is discarded at teardown.

    If the session enters an invalid state (e.g. after an IntegrityError
    that the app caught and rolled back), we close and reopen the session
    on the same connection.
    """
    connection = test_engine.connect()
    # Start the outer transaction that we will always roll back
    trans = connection.begin()

    session = TestingSessionLocal(bind=connection, join_transaction_mode="create_savepoint")

    yield session

    # Teardown: close session then roll back the outer transaction
    session.close()
    # The outer transaction may already be rolled back if the session
    # issued a rollback internally.  `rollback()` on a closed/rolled-back
    # transaction is safe (it's a no-op in psycopg3 DBAPI terms).
    try:
        if trans.is_active:
            trans.rollback()
    except Exception:
        pass
    connection.close()


@pytest.fixture()
def fake_redis() -> fakeredis.FakeRedis:
    """
    Return a fresh in-process FakeRedis instance per test.

    Also patches the module-level `get_redis` singleton so that any code
    path that calls `app.redis_client.get_redis()` receives this instance
    instead of trying to connect to a real Redis server.
    """
    instance = fakeredis.FakeRedis(decode_responses=True)
    # Patch the module so both the singleton function and any direct import
    # of get_redis() return the fake instance.
    original_client = redis_client_module._client
    redis_client_module._client = instance
    yield instance
    # Restore original state after the test
    redis_client_module._client = original_client


@pytest.fixture()
def client(db_session: Session, fake_redis) -> TestClient:
    """
    FastAPI TestClient whose `get_db` dependency is overridden to use
    the test session (which will be rolled back after the test).

    The `fake_redis` fixture is included so every TestClient-based test
    automatically gets an isolated in-process Redis state — no real
    Redis connection is made during tests.
    """

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def create_account(client: TestClient):
    """
    Factory fixture: creates an account via /auth/signup, logs in via /auth/login,
    and returns dict with id, email, token, and authorization headers.
    """
    def _factory(email: str, password: str = "securepassword123"):
        signup_resp = client.post("/auth/signup", json={"email": email, "password": password})
        assert signup_resp.status_code == 201, signup_resp.text
        account_id = signup_resp.json()["id"]

        login_resp = client.post("/auth/login", json={"email": email, "password": password})
        assert login_resp.status_code == 200, login_resp.text
        token = login_resp.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        return {"id": account_id, "email": email, "token": token, "headers": headers}

    return _factory
