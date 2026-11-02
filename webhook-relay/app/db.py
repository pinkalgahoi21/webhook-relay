"""
Database engine, session factory, and FastAPI dependency.

Design decisions:
- We use the synchronous psycopg3 driver (postgresql+psycopg) because all
  FastAPI routes are plain `def`, not `async def`.  Mixing a sync session
  into an async route would block the event loop; mixing an async session
  into a sync route is not possible without running an event loop.
  Sync routes run in FastAPI's thread-pool executor, so blocking I/O is safe.

- pool_pre_ping=True: before handing out a connection, SQLAlchemy sends
  "SELECT 1".  This detects stale connections (e.g. after Postgres restart)
  and discards them instead of giving you a dead connection.

- pool_size / max_overflow: defaults (5 / 10) are fine for development.
  Tune via env var if needed.

- The `get_db` generator uses `yield` so FastAPI calls the cleanup code
  (session.close()) even when the route raises an exception.  This is
  FastAPI's dependency-injection pattern for resource lifetimes.
"""

from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,   # probes connection health before use
    pool_size=5,
    max_overflow=10,
)

SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,   # we manage transactions explicitly
    autoflush=False,    # don't flush before every query; we flush manually
)


class Base(DeclarativeBase):
    """All ORM models inherit from this base."""
    pass


def get_db() -> Generator[Session, None, None]:
    """
    FastAPI dependency that yields one DB session per request, then
    closes it in the finally block regardless of success or exception.

    Usage in a router:
        def my_route(db: Session = Depends(get_db)): ...
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_db() -> bool:
    """
    Execute a trivial query to verify the database is reachable.
    Returns True on success, raises on failure.
    Used by the /health endpoint.
    """
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return True
