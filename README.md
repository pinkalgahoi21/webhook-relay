# Webhook Relay (HookRelay)

A multi-tenant webhook delivery platform built with **FastAPI**, **PostgreSQL 16**, **Redis 7**, **AsyncIO workers**, and a **React 18 + TypeScript** operational dashboard.

Applications submit an event once (`POST /events`) with a tenant-scoped `Idempotency-Key`. The service durably commits the event and all matching endpoint delivery records in one PostgreSQL transaction before returning HTTP `202`, then dispatches signed (`HMAC-SHA256` v2) webhook requests asynchronously with backoff retries, per-endpoint circuit breakers, SSRF protections, and manual dead-letter replay.

---

## Architecture

```mermaid
flowchart TD
    Producer[Producer Application] -->|POST /events + X-API-Key + Idempotency-Key| Edge[Edge Proxy / Nginx / Caddy]
    Operator[Operator Browser] -->|React SPA + JWT| Edge
    Edge --> API[FastAPI Ingestion & Management API]
    API -->|Single ACID Commit: Event + Fan-Out Deliveries| PG[(PostgreSQL 16)]
    API -->|Rate Limits, Login Quotas, Signup OTP| Redis[(Redis 7)]
    API <-->|Verification Email| SMTP[SMTP Provider]
    Worker[AsyncIO Delivery Workers] -->|FOR UPDATE SKIP LOCKED + claim_token + lease_until| PG
    Worker -->|Shared Circuit Breakers| Redis
    Worker -->|Connect-Time IP Pinned HTTPS + HMAC v2| Subscriber[Subscriber Endpoints]
```

**Why PostgreSQL instead of Kafka/RabbitMQ/Celery?** Saving the event and its matching delivery rows in a single PostgreSQL ACID transaction avoids database-to-broker dual-write inconsistency without operating an extra message broker. Workers coordinate via PostgreSQL row locks (`FOR UPDATE SKIP LOCKED`), expiring leases, and UUID claim fencing tokens (`deliveries.claim_token`). The accepted trade-off is that queue writes and scans share PostgreSQL capacity with tenant management reads.

---

## Implemented Features

- **Atomic Event Ingestion & Fan-Out:** Single ACID transaction creates the event and one `pending` delivery per subscribed `active` endpoint (`event_types == []` subscribes to all events).
- **Producer Idempotency:** Tenant-scoped `UNIQUE(account_id, idempotency_key)` constraint returns HTTP `200` on matching retries and HTTP `409` on type or payload conflicts using type-aware JSON equality (`true` != `1`, `1` == `1.0` per RFC 8259/JSONB, object key order independent, array order significant).
- **PostgreSQL Relational Integrity (`b7e4c19a2d80`):** Enforces `UNIQUE(event_id, endpoint_id)` delivery pairs, composite foreign keys tying `deliveries.account_id` to both `events` and `endpoints`, valid state `CHECK` constraints, non-negative attempt counters, and valid claim/lease states.
- **Fenced Queue Claims & Workers:** Concurrent workers claim due deliveries using `FOR UPDATE SKIP LOCKED`, assign fresh per-claim UUIDs (`claim_token`), enforce deadlines via killable AnyIO subprocesses (`worker_io.py`), and reject stale post-replay or post-lease outcomes.
- **Retries, Circuit Breakers & Replay:** Full-jitter exponential backoff (`retry_max_attempts=5`), Redis Lua per-endpoint circuit breakers, terminal `dead` state, timestamp-ordered attempt history, and tenant-scoped `POST /deliveries/{id}/replay`.
- **HMAC-SHA256 v2 Signatures:** Authenticates version (`whr.v2`), Unix timestamp (`300 s` freshness window), delivery UUID (`X-Webhook-Id`), event UUID (`X-Webhook-Event-Id`), routing type (`X-Webhook-Event`), and exact raw body bytes (`docs/SIGNATURE_PROTOCOL.md`).
- **SSRF & Transport Hardening:** Rejects non-HTTPS (in production), unsafe schemes, credentials, loopback/private/link-local/NAT64 ranges at registration and dispatch, plus socket connection-time IP pinning preserving TLS SNI.
- **Request Admission & Auth Bounds:** `AdmissionMiddleware` enforces raw body size (`512 KiB` general / `16 KiB` auth), upload deadlines (`408`), nonblocking concurrency slots (`503`), Redis fixed-window login quotas, and Argon2 concurrency slots. Response error previews are capped at `4 KiB`.
- **Operational Dashboard:** React + Vite + Tailwind UI supporting OTP signup, JWT session management, API key lifecycle, endpoint CRUD, live polled delivery queues, attempt timelines, interactive event tester, and one-time secret reveals.

---

## Technology Stack

- **Backend & Worker:** Python 3.12, FastAPI `0.162.0`, Uvicorn `0.54.0`, SQLAlchemy `2.1.6`, Alembic `1.20.1`, HTTPX `0.28.1`, AnyIO `4.15.1`, Argon2id, Cryptography (Fernet), PyJWT, Prometheus client, structlog
- **Data Stores:** PostgreSQL 16 (durable queue + state), Redis 7 (rate limits, circuit breakers, OTP)
- **Frontend:** React 18, TypeScript, Vite, Tailwind CSS, TanStack Query, React Router v6, Vitest, Playwright
- **Edge & Packaging:** Docker multi-stage images (non-root Python runtime, Alpine Nginx SPA, Caddy 2 TLS reverse proxy), GitHub Actions CI

---

## Quickstart (Local Docker Stack)

Run Compose commands from the repository root (`Compose >= 2.24.4` required for overrides):

```bash
# 1. Start the 6-service local stack (Postgres, Redis, API, Worker, Mock Receiver, Frontend)
docker compose up -d --build --wait

# Or explicitly simulate OTP emails in server logs with local mock-receiver allowed:
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build --wait
```

- **Dashboard:** [http://localhost:3000](http://localhost:3000)
- **Proxied API & Swagger Docs:** `http://localhost:3000/api` · `http://localhost:3000/docs`
- **Direct API & Health:** `http://localhost:8000` · `http://localhost:8000/health`
- **Mock Receiver:** `http://localhost:8080/received` (`http://mock-receiver:8080/webhook` inside Compose)

### Example Event Publication

```bash
curl -i -X POST http://localhost:8000/events \
  -H "Content-Type: application/json" \
  -H "X-API-Key: whr_live_your_key_here" \
  -H "Idempotency-Key: order-1042-created" \
  -d '{"type":"order.created","payload":{"order_id":"ord_1042","amount_cents":4900}}'
```

- **New key:** `HTTP 202 Accepted` (event & matching deliveries durably committed)
- **Identical repeat:** `HTTP 200 OK` (returns existing event UUID)
- **Different type or payload on reused key:** `HTTP 409 Conflict`
- **Rate limit exceeded:** `HTTP 429 Too Many Requests` (`Retry-After` header)

---

## Delivery Lifecycle

1. `POST /events` persists the `events` row and one `pending` row per subscribed `active` endpoint in PostgreSQL.
2. Workers claim batches via `FOR UPDATE SKIP LOCKED`, move status to `in_flight`, increment `attempt_count`, set `claim_token` and `lease_until`, and commit *before* HTTP I/O.
3. Outside any DB transaction, the worker runs deadline-guarded dispatch in an isolated subprocess: breaker check -> SSRF/DNS validation -> secret decryption -> v2 HMAC signing -> HTTPX POST.
4. On `2xx`, a fenced outcome write transitions the row to `succeeded`. On failure, the row retries with full-jitter backoff up to `retry_max_attempts` (`5`), then moves to `dead` for manual operator inspection and replay.

---

## Measured Benchmarks (Isolated Local Fixtures)

Measurements below were collected in isolated local Docker fixtures with `3` subscribed endpoints per event (`40 ms` simulated latency, local HTTP mock subscriber) and **do not** represent public internet or multi-hour production SLAs. See [PERFORMANCE_ANALYSIS.md](docs/PERFORMANCE_ANALYSIS.md) and [FAILURE_RECOVERY.md](docs/FAILURE_RECOVERY.md) for methodology, AnyIO runtime conditions, and raw constraints.

| Worker Replicas | Median Deliveries/s | Speedup | Scaling Efficiency | Median e2e p50 / p95 / p99 (s) |
|---:|---:|---:|---:|---|
| 1 | 22.73 | 1.00× | 100.0% | 4.95 / 9.19 / 9.62 |
| 2 | 41.68 | 1.83× | 91.7% | 2.49 / 4.46 / 4.65 |
| 4 | 67.19 | 2.96× | 73.9% | 1.26 / 2.23 / 2.36 |
| 8 | 108.47 | 4.77× | 59.6% | 0.61 / 0.95 / 1.00 |

- **Sustained Two-Worker Load Profile:** Reconciled `4,380` measured (`+40` warm-up) deliveries across low (`8/s`), moderate (`20/s`), near-capacity (`36/s`), `12 s` overload (`60` expected/s), and recovery (`8/s`) stages; overload queue drained back to zero in `5.454 s`.
- **Distributed Failure & Backup Drills:** Verified zero duplicate committed business effects across worker kills, expired leases, replay ABA races, Redis/PostgreSQL restarts, lost acknowledgments, and older-snapshot DB rollback when paired with the reference transactional receiver (`examples/verified_receiver.py`).

---

## Testing & Verification

Run locally (see [DEVELOPMENT.md](docs/DEVELOPMENT.md) for isolated test DB setup):

```bash
# Backend full suite (271 tests in webhook-relay/ with PostgreSQL 16 + Redis 7)
pytest -q

# Frontend checks (from frontend/)
npm run lint
npm test
npm run build
```

Production deployment instructions, TLS setup, secrets management, and backup/operations guides live in [DEPLOYMENT.md](DEPLOYMENT.md), [BACKUP_RESTORE.md](docs/BACKUP_RESTORE.md), and [OPERATIONS_RUNBOOK.md](docs/OPERATIONS_RUNBOOK.md).

---

## Explicit Limitations & Roadmap

- **At-Least-Once Delivery (Not Exactly-Once HTTP):** Crashes, lost acknowledgments, or restoring an older database snapshot can re-transmit the same `X-Webhook-Id`. Subscribers must enforce transactional idempotency on verified delivery IDs.
- **No Global Tenant Fair Scheduling:** Global due-time polling allows a high-volume noisy tenant to delay quiet tenants sharing workers.
- **Uniform Failure Retries & No Automatic Pruning:** All non-2xx statuses consume the same retry budget (no `Retry-After` or permanent-4xx split); `attempts_retention_days=30` has no background pruning worker yet.
- **Pending Major-Version Dependency Upgrades & Partial Observability:** `frontend/package-lock.json` remains on `react-router-dom@6.30.6` (`ws` updated cleanly to `8.23.1`), carrying unresolved advisories that require a v7 major upgrade; `delivery_queue_depth` still counts pending rows on disabled endpoints, worker health checks only verify PostgreSQL connectivity, and scaled worker replicas do not ship automated Prometheus service discovery or alerting.
- **Key Rotation Boundary:** `whsec_...` signing-secret replacement requires provisioning a new endpoint rather than dual-key in-place rotation.
- **External Engineering Archive:** Full audit history, historical raw benchmark JSON/XML artifacts, and phase remediation logs are maintained in a separate sibling engineering archive outside this repository.

## Documentation Map

- [PROJECT_GUIDE.md](docs/PROJECT_GUIDE.md) — Architecture, schema, sequence/state diagrams, and configuration
- [API.md](docs/API.md) — HTTP endpoints, payloads, error codes, and client guidance
- [SIGNATURE_PROTOCOL.md](docs/SIGNATURE_PROTOCOL.md) — Wire format, Python/Node verifiers, and v1 migration
- [PERFORMANCE_ANALYSIS.md](docs/PERFORMANCE_ANALYSIS.md) · [FAILURE_RECOVERY.md](docs/FAILURE_RECOVERY.md) — Scaling, resource profiles, and failure experiments
- [BACKUP_RESTORE.md](docs/BACKUP_RESTORE.md) · [OPERATIONS_RUNBOOK.md](docs/OPERATIONS_RUNBOOK.md) — Disaster recovery & SRE runbooks
- [DEVELOPMENT.md](docs/DEVELOPMENT.md) · [FILE_REFERENCE.md](docs/FILE_REFERENCE.md) · [DEPLOYMENT.md](DEPLOYMENT.md)

For the maintained benchmark fixture, a short reconciliation check and historical evidence locations, see the [benchmark guide](benchmarks/README.md).
