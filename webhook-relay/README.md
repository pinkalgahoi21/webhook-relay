# Webhook Relay

> A production-grade, distributed webhook delivery service built with FastAPI, PostgreSQL, Redis, and asyncio. Implements guaranteed **at-least-once** delivery semantics, exponential backoff with Full Jitter, distributed circuit breaking, fixed-window rate limiting, and self-serve dead-letter replay.

[![CI](https://github.com/example/webhook-relay/actions/workflows/ci.yml/badge.svg)](https://github.com/example/webhook-relay/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.162.0-009688.svg)](https://fastapi.tiangolo.com/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-336791.svg)](https://www.postgresql.org/)
[![Redis](https://img.shields.io/badge/Redis-7-DC382D.svg)](https://redis.io/)

---

## 🏗 Architecture Overview

```mermaid
flowchart TD
    Client([Client / Tenant]) -->|POST /events + Idempotency-Key| API[FastAPI Ingestion API]
    API -->|1. Validate API Key| DB[(PostgreSQL)]
    API -->|2. Check Rate Limit Lua| Redis[(Redis)]
    API -->|3. Atomic Event + Deliveries Commit| DB

    subgraph Background Delivery Engine
        Worker[AsyncIO Delivery Worker] -->|SELECT ... FOR UPDATE SKIP LOCKED| DB
        Worker -->|Check Endpoint Breaker| Redis
        Worker -->|Compute HMAC-SHA256 with Timestamp| Worker
        Worker -->|Concurrent POST via httpx + Semaphore| Destination[Receiver / Customer Webhook]
        Worker -->|Record Success / Failure Outcome| Redis
        Worker -->|Append Audit Log & Reschedule / Dead-Letter| DB
    end

    Client -->|POST /deliveries/:id/replay| API
    Prometheus([Prometheus / Datadog]) -->|GET /metrics| API
```

### Core Design Principles
1. **PostgreSQL as Single Source of Truth**: Events, deliveries, endpoints, and attempt logs reside durably in PostgreSQL. Redis is strictly an ephemeral layer for sub-millisecond rate-limiting and distributed circuit breakers. Redis can be flushed at any time without data loss.
2. **Zero Ingestion Loss**: Incoming events and all fan-out delivery records are persisted within a single ACID transaction before returning `HTTP 202 Accepted`.
3. **Lock-Free Worker Scaling**: Workers poll using `SELECT ... FOR UPDATE SKIP LOCKED`. Multiple workers scale horizontally across pods with zero row contention and zero deadlocks.
4. **Never Hold DB Transactions During Network I/O**: Workers claim deliveries in a short sync transaction, commit `in_flight` state immediately, dispatch HTTP requests over `httpx.AsyncClient` outside any DB transaction, and record results in a second short transaction.
5. **Fail-Open Resilience**: If Redis suffers an outage, rate limiting and circuit breaking log warnings and fail open, guaranteeing continuous ingestion and delivery.

---

## ⚡ Quickstart

### Prerequisites
- Docker Desktop & Docker Compose
- Python 3.12+ (for local development)
- PowerShell (Windows 11) or Bash (Linux/macOS)

### 1. Run Everything via Docker Compose
```powershell
# Clone the repository
git clone https://github.com/example/webhook-relay.git
cd webhook-relay

# Start API, delivery worker, PostgreSQL, Redis, and mock receiver
docker compose up -d --build

# Verify all containers are healthy
docker compose ps
```

Services exposed:
- **API & Docs**: [http://localhost:8000/docs](http://localhost:8000/docs) (Swagger UI)
- **Prometheus Metrics**: [http://localhost:8000/metrics](http://localhost:8000/metrics)
- **Health Check**: [http://localhost:8000/health](http://localhost:8000/health)
- **Mock Receiver**: [http://localhost:8080](http://localhost:8080)

---

## 💻 Local Development & Testing

```powershell
# Create and activate virtual environment
python -m venv .venv
.venv\Scripts\Activate.ps1

# Install runtime and testing dependencies
pip install -r requirements-dev.txt

# Run database migrations
alembic upgrade head

# Run full test suite (140 automated unit & integration tests)
pytest -v
```

---

## 📡 API Usage & Workflow

### 1. Tenant Authentication & API Key Creation
```powershell
# Register a tenant account
$signupResp = Invoke-RestMethod -Uri "http://localhost:8000/auth/signup" -Method Post `
  -ContentType "application/json" `
  -Body '{"email": "tenant@example.com", "password": "SecurePassword123!"}'

# Login to obtain JWT
$loginResp = Invoke-RestMethod -Uri "http://localhost:8000/auth/login" -Method Post `
  -ContentType "application/json" `
  -Body '{"email": "tenant@example.com", "password": "SecurePassword123!"}'
$token = $loginResp.access_token
$jwtHeaders = @{ Authorization = "Bearer $token" }

# Generate a machine-to-machine API key
$keyResp = Invoke-RestMethod -Uri "http://localhost:8000/api-keys" -Method Post `
  -Headers $jwtHeaders -ContentType "application/json" `
  -Body '{"name": "Production Ingestion Key"}'
$apiKey = $keyResp.key
Write-Host "API Key: $apiKey"
```

### 2. Register Webhook Endpoint
```powershell
# Register endpoint with secret and topics
$epResp = Invoke-RestMethod -Uri "http://localhost:8000/endpoints" -Method Post `
  -Headers $jwtHeaders -ContentType "application/json" `
  -Body '{
    "url": "http://mock-receiver:8080/webhook",
    "secret": "whsec_supersecretkey1234567890123456",
    "event_types": ["payment.succeeded", "order.completed"]
  }'
$endpointId = $epResp.id
```

### 3. Ingest an Event (Idempotent + Rate Limited)
```powershell
$ingestHeaders = @{
  "X-API-Key" = $apiKey
  "Idempotency-Key" = "evt_idemp_001"
  "Content-Type" = "application/json"
}

# Post event (returns HTTP 202 on new, HTTP 200 on identical replay, 409 on mutated replay)
$eventResp = Invoke-RestMethod -Uri "http://localhost:8000/events" -Method Post `
  -Headers $ingestHeaders `
  -Body '{
    "type": "payment.succeeded",
    "payload": {"customer_id": "cust_123", "amount_cents": 4900}
  }'
```

### 4. Inspect Delivery Attempts & Replay Dead Letters
```powershell
# List deliveries
$deliveries = Invoke-RestMethod -Uri "http://localhost:8000/deliveries" -Headers $jwtHeaders

# Inspect delivery attempts
$deliveryId = $deliveries[0].id
$attempts = Invoke-RestMethod -Uri "http://localhost:8000/deliveries/$deliveryId/attempts" -Headers $jwtHeaders

# If delivery enters dead-letter state ('dead'), replay it self-serve:
Invoke-RestMethod -Uri "http://localhost:8000/deliveries/$deliveryId/replay" -Method Post -Headers $jwtHeaders
```

---

## 🛡 Security & Reliability Features

| Feature | Implementation | Interview Defense |
|---|---|---|
| **SSRF Protection** | `app/security/ssrf.py` | Validates hostnames, unwrap IPv6 tunnels (6to4, Teredo), and rejects all non-global IPs: loopback, RFC 1918 private subnets, link-local (169.254.x cloud metadata), CGNAT (`100.64.0.0/10`), and multicast before dispatch. |
| **Worker Fencing & DoS Shield** | `app/services/delivery.py` | Caps streaming response bodies at 4KB (defeating zip bombs), enforces wall-clock total timeouts via `asyncio.wait_for` (defeating slow-loris hangs), runs DNS non-blocking in thread pool, and locks rows with optimistic attempt fencing against stale worker overwrites. |
| **Replay Protection** | `app/services/signing.py` | Binds timestamp into signature: `v1 = HMAC-SHA256(secret, f"{timestamp}.{body}")`. Receivers reject timestamps older than 300 seconds. |
| **Secret Encryption** | `app/security/encryption.py` | Endpoint signing secrets are encrypted at rest using AES-128-CBC + HMAC-SHA256 (Fernet) with per-deployment keys. Validates key validity at boot in production. |
| **Distributed Circuit Breaker** | `app/services/circuit_breaker.py` | Redis-backed 3-state breaker (CLOSED $\to$ OPEN $\to$ HALF-OPEN). Opens after 5 consecutive failures, fast-fails in-memory via Redis, uses jittered deferral to avoid thundering herds, and atomically tests recovery via `SET NX EX` probe lock. |
| **Fixed-Window Rate Limiting** | `app/services/rate_limiter.py` | Per API key rate limit (100 req / 60s) using an atomic Redis Lua script combining `INCR` and `EXPIRE` to prevent key immortality leaks. |
| **Exponential Backoff & Full Jitter** | `app/services/retry.py` | Retries schedule at $t = \text{random}(0, \min(\text{cap}, \text{base} \cdot 2^{a - 1}))$, eliminating thundering-herd synchronization spikes. |
| **Audit Logs & Redaction** | `app/logging.py` | Structured JSON logs automatically scrub passwords, raw API keys, Authorization headers, and customer payloads before emitting. |

---

## 📈 Observability & Metrics

Metrics are exported in standard Prometheus exposition format. The API serves `GET /metrics` (ingestion
metrics, queue depth); the delivery worker serves its own on port `9100` (`WORKER_METRICS_PORT`) with
`deliveries_dispatched_total` and `delivery_duration_seconds`. Scrape both. `event_type` is capped at
100 distinct label values (the rest are reported as `other`).

Ingestion limits: event `type` must be printable ASCII without spaces, `Idempotency-Key` max 255 chars,
payload max 256 KB (`MAX_EVENT_PAYLOAD_BYTES`, HTTP 413). Emails are case-insensitive (stored lowercase).

Exported metrics:

- `events_ingested_total{event_type, status}`: Counter of accepted, duplicate, and rate-limited events.
- `deliveries_dispatched_total{status}`: Counter of outbound webhook deliveries (`success`, `failure`, `circuit_open`, `ssrf_blocked`).
- `delivery_duration_seconds_bucket`: Latency histogram for outbound HTTP delivery calls ($p_{50}, p_{90}, p_{99}$).
- `delivery_queue_depth`: Gauge of pending deliveries awaiting dispatch in PostgreSQL.

---

## 🧪 Interactive End-to-End Demo

Run the automated demonstration script to observe real-world failure handling:

```powershell
# Optional: Launch with the demo overlay for fast retry delays (seconds instead of minutes)
docker compose -f docker-compose.yml -f docker-compose.demo.yml up -d

# Run the demo script against the local stack
python scripts/demo.py
```

What the demo proves:
1. Normal delivery dispatches with valid HMAC signature and achieves HTTP 200.
2. Simulates mock receiver outage (`/toggle-outage`).
3. Outbound attempts fail; exponential retry backoff engages.
4. Circuit breaker trips after 5 failures $\to$ Subsequent deliveries are fast-failed in-memory before opening outbound HTTP sockets.
5. Delivery naturally reaches max retries via background worker and transitions to `status = 'dead'`.
6. Outage is resolved $\to$ Self-serve replay is triggered via `POST /deliveries/:id/replay`.
7. Webhook delivery succeeds!

---

## 🔄 Resetting to a Clean State

To reset PostgreSQL and the Redis cache to an empty, clean initial state:

```powershell
# Stop all containers and wipe persistent Docker volumes (pgdata, rddata, caddy data)
docker compose down -v

# Start the stack with fresh volumes and apply clean migrations
docker compose up -d --build
```

> [!NOTE]
> **Understanding Load-Test Data vs. Real Delivery Success Rate**:  
> Running the load test (`scripts/load_test.py`) creates synthetic benchmark deliveries. If the benchmark endpoint targets a placeholder domain like `benchmark.example.com`, those deliveries intentionally fail SSRF validation or DNS resolution and eventually transition to `status = 'dead'`.
>
> These historical dead deliveries in the database reflect **synthetic stress test runs**, not the production system's delivery success rate. For true delivery performance measurements against active receivers, refer to the [End-to-End Delivery Benchmark](docs/LOAD_TESTS.md#6-end-to-end-delivery-benchmark-mock-receiver-http-200) (which achieves 100% success rate to the mock receiver) or reset to a clean slate using `docker compose down -v`.

---

## 📚 Architectural Decisions & Interview Defenses

- [Architecture Decision Records (ADRs 001 - 024)](docs/DECISIONS.md)
- [Technical Interview Defense Guide (Milestones 1 - 9)](docs/INTERVIEW_NOTES.md)
- [Empirical Load Test Results & Capacity Analysis](docs/LOAD_TESTS.md)
- [Production Deployment Guide (Docker Compose, Caddy TLS, Backups)](docs/DEPLOY.md)
