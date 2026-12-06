"""
Prometheus metrics definitions for Webhook Relay.

Exported metrics:
1. events_ingested_total: Counter of incoming events (labels: event_type, status).
2. deliveries_dispatched_total: Counter of outbound delivery attempts (labels: status).
3. delivery_duration_seconds: Histogram of outbound HTTP request latencies.
4. delivery_queue_depth: Gauge representing the number of pending deliveries in PostgreSQL.
"""

import threading

from prometheus_client import (
    Counter,
    Gauge,
    Histogram,
)

# `event_type` is a free-form string chosen by API clients, so using it as a label as-is
# would let any tenant create unbounded time series (memory growth here and in Prometheus).
# Only the first N distinct values get their own series; the rest share "other".
MAX_EVENT_TYPE_LABELS = 100
EVENT_TYPE_OVERFLOW_LABEL = "other"
_seen_event_types: set[str] = set()
_seen_lock = threading.Lock()


def event_type_label(event_type: str) -> str:
    """Return a bounded-cardinality label value for a client-supplied event type."""
    with _seen_lock:
        if event_type in _seen_event_types:
            return event_type
        if len(_seen_event_types) < MAX_EVENT_TYPE_LABELS:
            _seen_event_types.add(event_type)
            return event_type
    return EVENT_TYPE_OVERFLOW_LABEL

# ── Counters ──────────────────────────────────────────────────────────────────
EVENTS_INGESTED_TOTAL = Counter(
    "events_ingested_total",
    "Total events accepted or replayed through POST /events",
    labelnames=["event_type", "status"],
)

DELIVERIES_DISPATCHED_TOTAL = Counter(
    "deliveries_dispatched_total",
    "Total outbound webhook delivery dispatches",
    labelnames=["status"],  # success, failure, circuit_open, ssrf_blocked
)

# ── Histograms ────────────────────────────────────────────────────────────────
DELIVERY_DURATION_SECONDS = Histogram(
    "delivery_duration_seconds",
    "Duration of outbound webhook HTTP requests in seconds",
    buckets=[0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0],
)

# ── Gauges ────────────────────────────────────────────────────────────────────
DELIVERY_QUEUE_DEPTH = Gauge(
    "delivery_queue_depth",
    "Current count of pending deliveries awaiting worker dispatch",
)

WORKER_LAST_CYCLE = Gauge(
    "worker_last_completed_cycle_timestamp_seconds",
    "Unix time when this worker last returned from a claim and processing cycle, including an empty poll",
)
