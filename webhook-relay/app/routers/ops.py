"""
Operations and observability endpoints.

- GET /metrics: Exposes Prometheus metrics for scraping.
  Reports:
  - events_ingested_total (counter)
  - deliveries_dispatched_total (counter)
  - delivery_duration_seconds (histogram)
  - delivery_queue_depth (gauge, updated from DB pending count)
"""

from fastapi import APIRouter, Depends, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.metrics import DELIVERY_QUEUE_DEPTH
from app.models.delivery import Delivery

router = APIRouter(tags=["ops"])


@router.get(
    "/metrics",
    summary="Prometheus metrics scrape endpoint",
    response_class=Response,
)
def get_metrics(db: Session = Depends(get_db)) -> Response:
    """
    Expose Prometheus metrics for scraping.

    Updates the queue depth gauge from PostgreSQL before serialization.
    """
    try:
        pending_count = db.scalar(
            select(func.count(Delivery.id)).where(Delivery.status == "pending")
        )
        if pending_count is not None:
            DELIVERY_QUEUE_DEPTH.set(pending_count)
    except Exception:
        # If DB query fails during scrape, keep existing gauge value
        pass

    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST,
    )
