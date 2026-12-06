"""
FastAPI application entry point.

Routers are registered here as they are built milestone by milestone.
The /health endpoint lives here because it is infrastructure-level,
not business logic — it needs no router file.

/health contract:
  - 200 {"status": "ok", "db": "ok"}  when Postgres is reachable
  - 503 {"status": "degraded", "db": "error", "detail": "..."}  otherwise
  We always return JSON (never raise HTTPException for health) so monitoring
  systems get a parseable body even on 503.
"""


from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.db import check_db
from app.config import settings
from app.admission import AdmissionMiddleware
from app.logging import get_logger, setup_logging
from app.routers import api_keys as api_keys_router
from app.routers import auth as auth_router
from app.routers import deliveries as deliveries_router
from app.routers import endpoints as endpoints_router
from app.routers import events as events_router
from app.routers import ops as ops_router

setup_logging(json_logs=True)
logger = get_logger("webhook_relay.api")

app = FastAPI(
    root_path="/api" if settings.app_env.lower() in ("production", "prod") else "",
    title="Webhook Relay",
    description=(
        "A reliable webhook delivery service. "
        "Register HTTPS endpoints and enqueue durable delivery attempts "
        "with retries, circuit breaking and dead-letter replay."
    ),
    version="0.1.0",
)

# ── Register routers (milestone by milestone) ──────────────────────────────
app.add_middleware(AdmissionMiddleware)
app.include_router(auth_router.router)        # M2: /auth/signup, /auth/login
app.include_router(api_keys_router.router)    # M3: /api-keys
app.include_router(endpoints_router.router)   # M3: /endpoints
app.include_router(events_router.router)      # M4: /events
app.include_router(deliveries_router.router)  # M6: /deliveries
app.include_router(ops_router.router)         # M8: /metrics


@app.get(
    "/health",
    tags=["ops"],
    summary="Liveness + readiness probe",
    responses={
        200: {"description": "All systems operational"},
        503: {"description": "One or more systems degraded"},
    },
)
def health() -> JSONResponse:
    """
    Check that the API process is alive AND that Postgres is reachable.
    Also reports Redis connectivity status.

    Returns HTTP 200 when everything is healthy, 503 otherwise.
    Monitoring tools should alert when status != 'ok'.
    """
    db_status = "ok"
    db_detail: str | None = None

    try:
        check_db()
    except SQLAlchemyError as exc:
        db_status = "error"
        # /health is public: log the driver error, but don't leak hosts/usernames to callers.
        db_detail = "database unreachable"
        logger.error("health check: db unreachable", exc_info=True)

    redis_status = "ok"
    try:
        from app.redis_client import get_redis
        r = get_redis()
        r.ping()
    except Exception as exc:
        redis_status = "degraded"
        logger.warning("health check: redis unreachable: %s", exc)

    ok = db_status == "ok"
    body: dict = {"status": "ok" if ok else "degraded", "db": db_status, "redis": redis_status}
    if db_detail:
        body["detail"] = db_detail

    return JSONResponse(content=body, status_code=200 if ok else 503)
