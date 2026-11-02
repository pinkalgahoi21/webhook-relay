# Architecture Decision Records (ADRs)

## ADR 001: Synchronous SQLAlchemy with psycopg 3 for API Routes

- **Status**: Accepted
- **Context**: The API handles incoming HTTP requests (auth, endpoints, event ingestion). The delivery worker concurrently dispatches webhooks via HTTP.
- **Options Considered**:
  1. Full async stack: `create_async_engine`, `async_sessionmaker`, `async def` routes.
  2. Sync stack for API: standard `create_engine`, `sessionmaker`, `def` routes in FastAPI; worker uses sync DB sessions to claim/record and `asyncio` + `httpx.AsyncClient` for outbound HTTP.
- **Decision**: Option 2.
- **Rationale**:
  - FastAPI executes sync `def` routes in a dedicated thread pool (`anyio.to_thread.run_sync`), preventing blocking of the main event loop.
  - SQLAlchemy sync with psycopg 3 is rock-solid, simpler to debug, and avoids complex async session leak pitfalls and greenlet lifecycle issues.
  - Outbound webhook delivery is where high concurrency is truly needed (I/O wait on third-party servers); the worker claims batches with sync `SELECT ... FOR UPDATE SKIP LOCKED` and dispatches them asynchronously via `httpx.AsyncClient` without holding open DB connections during HTTP calls.
- **Consequences**: API routes must use `def` (not `async def`) to run in threadpools. Outbound delivery worker bridges sync DB transactions and async network calls.

---

## ADR 002: Real PostgreSQL in Tests (No SQLite)

- **Status**: Accepted
- **Context**: The system relies heavily on PostgreSQL-specific features: `SELECT ... FOR UPDATE SKIP LOCKED`, `JSONB`, partial indexes, and transaction isolation levels.
- **Options Considered**:
  1. SQLite in-memory for unit/integration tests.
  2. Real PostgreSQL running in Docker Compose with transaction rollback isolation per test.
- **Decision**: Option 2.
- **Rationale**:
  - SQLite does not support `FOR UPDATE SKIP LOCKED`, which is the core claiming mechanism of the delivery worker.
  - Testing against SQLite creates false confidence: queries and migration syntax pass in tests but fail in production.
  - Transaction rollbacks (`connection.begin()` / `trans.rollback()`) provide fast, isolated test execution without re-migrating the DB between tests.
- **Consequences**: Docker PostgreSQL must be running to execute the test suite.

---

## ADR 003: Argon2id for Password Hashing

- **Status**: Accepted
- **Context**: User accounts require secure password storage that resists offline brute-force and hardware-accelerated attacks (GPUs/ASICs).
- **Options Considered**:
  1. bcrypt
  2. PBKDF2
  3. Argon2id (via `argon2-cffi`)
- **Decision**: Option 3.
- **Rationale**:
  - Argon2 won the Password Hashing Competition (PHC) and is the OWASP recommendation.
  - Argon2id provides memory-hardness (preventing ASIC/GPU parallel cracking) and resistance against side-channel cache attacks.
  - Unlike bcrypt which truncates passwords at 72 bytes, Argon2 supports arbitrarily long passphrases.
- **Consequences**: Slightly higher CPU and memory cost per hash verification (~64MB RAM, ~50-100ms per verification with recommended parameters).

---

## ADR 004: State-Checked JWT with Database Account Lookup

- **Status**: Accepted
- **Context**: How to authenticate requests after login.
- **Options Considered**:
  1. Purely stateless JWTs (embedding permissions/email in payload, no DB query).
  2. State-checked JWTs: token contains `sub` (account UUID) and expiry; `get_current_account` queries DB on every request.
  3. Server-side session tokens in Redis.
- **Decision**: Option 2.
- **Rationale**:
  - Completely stateless JWTs cannot be revoked immediately if an account is suspended or deleted before token expiry.
  - Querying the `accounts` table by primary key (UUID index) takes <1ms in PostgreSQL.
  - Avoids introducing a Redis dependency for core auth in early milestones.
- **Consequences**: Adds one indexed DB query per authenticated API request. Can add an in-memory/Redis short TTL cache if auth lookup ever becomes a bottleneck.

---

## ADR 005: Dummy Hash Verification Against Timing-Based User Enumeration

- **Status**: Accepted
- **Context**: When a user attempts to log in via `/auth/login`, returning immediately with 401 if the email does not exist introduces a measurable timing difference compared to verifying an Argon2id hash (which takes ~50-100ms).
- **Options Considered**:
  1. Return immediately with 401 if account is not found.
  2. Always execute Argon2id verification: against `account.password_hash` if found, or against a pre-computed constant dummy hash if not found.
- **Decision**: Option 2.
- **Rationale**:
  - Prevents attackers from enumerating registered email addresses by measuring HTTP response latency.
  - Both "user not found" and "incorrect password" return identical HTTP 401 status and error messages with indistinguishable response times.
- **Consequences**: Login requests for non-existent users consume the same hashing CPU time as valid users.

---

## ADR 006: Fernet Symmetric Encryption for Webhook Signing Secrets at Rest

- **Status**: Accepted
- **Context**: When endpoints are registered, signing secrets are generated for HMAC webhook verification. Storing raw plaintext secrets in the database creates a major security risk if database backups or dumps leak. Unlike passwords and API keys (which are one-way hashed), webhook signing secrets MUST be recoverable by our worker to sign outbound HTTP payloads.
- **Options Considered**:
  1. Store raw plaintext secrets in PostgreSQL.
  2. One-way hash (SHA-256): Not viable because HMAC signing requires the secret in plaintext.
  3. Symmetric envelope encryption using Fernet (`cryptography` library) with a master key from environment variables.
- **Decision**: Option 3.
- **Rationale**:
  - Fernet provides authenticated symmetric encryption using AES-128-CBC with PKCS7 padding and HMAC-SHA256 authentication.
  - Plaintext secrets are displayed exactly once in the `POST /endpoints` response.
  - The database stores only ciphertext.
  - The worker decrypts the secret in-memory only when preparing an HTTP dispatch.
- **Consequences**: Master key (`FERNET_KEY`) must be securely injected via environment configuration. Key rotation requires re-encrypting endpoint secrets.

---

## ADR 007: SSRF Protection via Multi-Stage Validation & Known DNS Rebinding Limitations

- **Status**: Accepted
- **Context**: In a webhook delivery system, arbitrary third-party URLs are registered and dispatched by our backend. An attacker could register URLs pointing to localhost (`127.0.0.1`), internal VPC services (`10.0.0.0/8`, `192.168.0.0/16`), or cloud instance metadata endpoints (`169.254.169.254`) to exfiltrate IAM credentials.
- **Options Considered**:
  1. Naive string checking on the URL scheme and hostname.
  2. Complete socket IP pinning via custom HTTP transport.
  3. Multi-stage validation: Strict scheme check (HTTPS only) + DNS resolution + IP range blacklisting on registration and immediately before outbound dispatch.
- **Decision**: Option 3.
- **Rationale**:
  - Hostname string matching fails against DNS aliases, alternative representations (hex/decimal IPs), or IPv4-mapped IPv6.
  - Multi-stage validation resolves hostnames to concrete IP addresses and checks every address against loopback, private, link-local, multicast, and cloud metadata ranges using Python's `ipaddress` library.
  - Enforcing HTTPS prevents plain HTTP downgrade attacks and credential sniffing.
  - **Known Limitation**: A Time-of-Check to Time-of-Use (TOCTOU) DNS rebinding window still theoretically exists between DNS resolution and HTTP dispatch if an attacker controls their own authoritative DNS nameserver with a TTL of 0. IP pinning on the HTTP connection level is documented as future work.
- **Consequences**: Outbound webhook targets must have public DNS records and valid HTTPS endpoints.

---

## ADR 008: Strict Tenant Isolation Returning HTTP 404 (Not 403)

- **Status**: Accepted
- **Context**: When an authenticated user requests a resource (endpoint, API key, event) that belongs to another tenant or does not exist, what status code should be returned?
- **Options Considered**:
  1. Return HTTP 403 Forbidden when the resource exists but belongs to another account, and HTTP 404 Not Found when the ID does not exist.
  2. Return HTTP 404 Not Found in both cases.
- **Decision**: Option 2.
- **Rationale**:
  - Returning 403 confirms to an attacker that a given resource ID exists in the system (information disclosure / ID enumeration).
  - Returning 404 makes nonexistent IDs and cross-tenant resource IDs completely indistinguishable.
  - All SQL queries combine `resource.id == id` AND `resource.account_id == current_account.id` in a single query filter.
- **Consequences**: Client applications cannot distinguish between a mistyped ID and an unauthorized ID, which is the intended security property.

---

## ADR 009: Ingestion & Fan-Out in One Atomic Database Transaction

- **Status**: Accepted
- **Context**: When an event is ingested, it must be stored and fanned out to all matching subscribed endpoints.
- **Options Considered**:
  1. Asynchronous Fan-Out / Outbox Pattern: Store the event row and enqueue an event ID into a Redis / Kafka queue; a background worker reads the event and creates delivery rows later.
  2. Synchronous Atomic Ingestion: Write the event row and ALL delivery rows in a single database transaction before returning HTTP 202 Accepted.
- **Decision**: Option 2 for MVP.
- **Rationale**:
  - **Zero Loss / Immediate Durability**: Once the client receives HTTP 202, both the event and all pending delivery rows are durably committed in PostgreSQL. Even if Redis crashes or is flushed immediately afterward, no accepted event or delivery work is lost.
  - **Simpler Failure Modes**: Eliminates the partial failure state where an event is accepted but a background queue failure prevents delivery rows from ever being scheduled.
  - **Bulk Insert Optimization**: Deliveries are created using bulk `db.add_all(...)` (a single multi-value INSERT in PostgreSQL), minimizing round-trips.
  - **Trade-off & Scaling Limit**: Write latency scales with the number of matched endpoints ($O(E)$). If a single tenant has hundreds or thousands of endpoints, holding a transaction to insert 1,000+ delivery rows will bloat write latency and increase lock contention. For enterprise-scale fan-out (>50 endpoints per event), an asynchronous Outbox pattern with a dedicated fan-out worker is the documented evolution path.
- **Consequences**: Endpoint fan-out occurs synchronously inside the HTTP request transaction.

---

## ADR 010: Idempotency Semantic Guarantees (HTTP 200 vs 409)

- **Status**: Accepted
- **Context**: Distributed clients frequently retry API requests upon network timeouts or transient connection drops. How should the ingestion endpoint handle duplicate `Idempotency-Key` headers?
- **Options Considered**:
  1. Reject all duplicates with 409 Conflict.
  2. Blindly overwrite or re-ingest duplicate events.
  3. Strict payload validation: matching payload returns the original event (200 OK); differing payload returns 409 Conflict.
- **Decision**: Option 3.
- **Rationale**:
  - Conforms to industry standards (Stripe, IETF draft).
  - **Safe Retries**: If a client sends an event, our server commits it, but the network drops before the client receives the 202, the client's automated retry receives the original event with HTTP 200 OK without creating duplicate deliveries.
  - **Bug Detection**: If a client reuses an idempotency key for two completely different events (e.g. key `checkout-1` used for both order A and order B), returning 409 Conflict alerts the client to a logic bug rather than silently corrupting state.
  - **Concurrency Safety**: Enforced at the database layer via `UNIQUE(account_id, idempotency_key)`. Concurrent race conditions are caught via `IntegrityError`, rolled back, and resolved against the committed winner.
- **Consequences**: Clients must supply unique idempotency keys per distinct event.

---

## ADR 011: Claiming Workload via SELECT ... FOR UPDATE SKIP LOCKED

- **Status**: Accepted
- **Context**: Multiple worker processes must poll PostgreSQL for pending deliveries without double-processing deliveries or encountering database lock deadlocks.
- **Options Considered**:
  1. Traditional message broker (RabbitMQ / Kafka): High operational overhead for MVP; risks losing messages unless transactional outbox is used.
  2. Database polling with standard `SELECT ... FOR UPDATE`: Workers block each other waiting for table/row locks, causing severe contention and deadlocks.
  3. `SELECT ... FOR UPDATE SKIP LOCKED`: Workers concurrently query rows and skip any rows locked by other transactions.
- **Decision**: Option 3.
- **Rationale**:
  - PostgreSQL natively skips locked rows instantly without blocking.
  - Scales cleanly horizontally: adding more worker processes increases throughput without coordination code or distributed locks.
  - Keeps PostgreSQL as the single source of truth.
  - Workers commit and release the locks immediately after marking rows `in_flight`, so database connections are never held open during third-party HTTP dispatches.
- **Consequences**: Requires careful indexing on `(status, next_attempt_at)` to keep queries fast as the table grows.

---

## ADR 012: In-Flight Worker Leases vs. Separate Reaper Daemon

- **Status**: Accepted
- **Context**: When a delivery worker claims a delivery, it marks it `in_flight`. If the worker process abruptly crashes (OOM, container restart, hardware failure), the delivery row remains stuck in `in_flight`.
- **Options Considered**:
  1. A separate background reaper cron job that periodically resets stuck `in_flight` rows back to `pending`.
  2. Lease expiration integrated directly into the primary worker claim query.
- **Decision**: Option 2.
- **Rationale**:
  - Eliminates the need to build, deploy, monitor, and scale a separate reaper process.
  - The claim query simply queries: `(status = 'pending' AND next_attempt_at <= now) OR (status = 'in_flight' AND lease_until < now)`.
  - At claim time, `attempt_count` is incremented. If a worker crashes mid-attempt, the crash counts toward the retry budget, preventing a toxic payload from crashing workers indefinitely.
- **Consequences**: If a delivery HTTP call takes longer than `worker_lease_seconds` (e.g. 60s), a second worker could claim it before the first finishes, producing a duplicate send (allowed by at-least-once delivery semantics). The HTTP client timeout (10s) is kept well below the lease duration (60s).

---

## ADR 013: HMAC-SHA256 Webhook Signing with Timestamp Header

- **Status**: Accepted
- **Context**: Receivers must verify that incoming webhooks are authentic, untampered, and not replayed by malicious intermediaries.
- **Options Considered**:
  1. Static shared secret / bearer token in header.
  2. HMAC-SHA256 of payload body only.
  3. HMAC-SHA256 of timestamp + payload body (`t={timestamp},v1={hmac}`).
- **Decision**: Option 3 (Stripe/Svix standard).
- **Rationale**:
  - Static secrets fail if the request is intercepted over plaintext, and cannot defend against replay attacks.
  - Signing only the body prevents tampering, but allows an attacker who intercepted the message to re-send (replay) the exact same webhook later.
  - Binding the Unix timestamp into the HMAC signature payload (`f"{timestamp}.{body}"`) ensures the timestamp cannot be forged. Receivers verify both the HMAC signature and that the timestamp is within a 5-minute tolerance window.
- **Consequences**: Webhook receivers must implement standard HMAC verification and timestamp freshness checks.

---

## ADR 014: Exponential Backoff with Full Jitter for Retries

- **Status**: Accepted
- **Context**: When an outbound webhook delivery fails, scheduling retries at fixed intervals causes severe retry spikes ("thundering herds") that can re-crash recovering endpoints.
- **Options Considered**:
  1. Fixed linear delay (e.g. retry every 30s).
  2. Exponential backoff without jitter ($t = \text{base} \cdot 2^{a - 1}$).
  3. Exponential backoff with Full Jitter ($t = \text{random}(0, \min(\text{cap}, \text{base} \cdot 2^{a - 1}))$).
- **Decision**: Option 3 (AWS Architecture Center recommendation).
- **Rationale**:
  - Pure exponential backoff clusters retry attempts into synchronized pulses (e.g., all deliveries that failed during an outage retry together at +10s, +20s, +40s).
  - Full Jitter spreads retry attempts uniformly across the interval $[0, \text{sleep\_cap}]$, smoothing load on both the delivery workers and the receiving customer servers.
  - Delay is capped at `settings.retry_max_delay` (1 hour) to ensure failed events are retried reasonably promptly over days rather than drifting into weeks.
- **Consequences**: Delivery retry delays are non-deterministic, but bounded and predictable on aggregate.

---

## ADR 015: Dead-Letter Delivery State and Manual Replay API

- **Status**: Accepted
- **Context**: What happens to a webhook delivery when it repeatedly fails and reaches `settings.retry_max_attempts` (default 5)?
- **Options Considered**:
  1. Delete the delivery record from the database.
  2. Keep retrying forever in background.
  3. Transition delivery to `status = 'dead'` and provide a self-serve replay endpoint `POST /deliveries/{id}/replay`.
- **Decision**: Option 3.
- **Rationale**:
  - Deleting deliveries causes silent data loss and violates the zero-loss design requirement.
  - Retrying forever wastes worker throughput and compute resources on abandoned, deleted, or permanently broken customer URLs.
  - Marking `status = 'dead'` stops worker polling overhead on exhausted deliveries while preserving full audit history in `delivery_attempts`.
  - The `POST /deliveries/{id}/replay` endpoint enables tenants to fix their server bug and immediately re-trigger delivery without needing support intervention or re-publishing original events.
- **Consequences**: Dead deliveries remain in the database until pruned by explicit retention policies.

---

## ADR 016: Redis Fixed-Window Rate Limiter with Atomic Lua Script

- **Status**: Accepted
- **Context**: The `/events` ingestion endpoint must protect the system against abusive tenants, rogue scripts, or runaway loops exhausting database connections and disk space.
- **Options Considered**:
  1. In-memory dictionary per application process (e.g. `collections.defaultdict`).
  2. PostgreSQL counter queries on events table.
  3. Redis Sliding-Window Log (using Sorted Sets / `ZREMRANGEBYSCORE`).
  4. Redis Fixed-Window Counter with Lua script (`INCR` + conditional `EXPIRE`).
- **Decision**: Option 4.
- **Rationale**:
  - In-memory rate limiting fails across multiple Uvicorn worker processes or horizontally scaled instances because state is not shared.
  - Querying PostgreSQL on every incoming API request adds write amplification and database locking to what should be a fast sub-millisecond check.
  - Sliding-window sorted sets (`ZADD`/`ZCARD`) provide exact rate limiting but have $O(\log N)$ overhead and store every individual request timestamp in memory.
  - Fixed-window counter with Redis Lua script provides $O(1)$ operations, sub-millisecond latency, and automatic key expiration.
  - The Lua script ensures atomicity between `INCR` and `EXPIRE`. If done as separate Python calls, a process crash or network partition between `INCR` and `EXPIRE` could create immortal keys without TTL, permanently rate-limiting an API key.
- **Consequences**: Fixed-window allows up to $2\times$ the rate limit at the boundary of two windows (e.g. 100 requests at 00:59 and 100 requests at 01:00). For API protection in this workload, this trade-off is acceptable for simplicity and $O(1)$ constant memory.

---

## ADR 017: Distributed Circuit Breaker Pattern in Redis for Webhook Endpoints

- **Status**: Accepted
- **Context**: When a destination webhook endpoint goes down, the delivery worker continues claiming deliveries, attempting HTTP requests, timing out after 10s, and retrying. If 1,000 deliveries are queued for a dead endpoint, workers waste worker threads and socket descriptors hammering a dead server ("DoS by webhook").
- **Options Considered**:
  1. No circuit breaker — rely solely on exponential retry backoff.
  2. Local in-process circuit breaker (e.g. pybreaker in Python worker memory).
  3. Centralized Redis-backed circuit breaker with CLOSED, OPEN, and HALF-OPEN states.
- **Decision**: Option 3.
- **Rationale**:
  - Without a breaker, workers spend precious concurrency slots stalled on 10s socket timeouts to broken servers, starving healthy deliveries for other tenants.
  - In-process breakers do not share state across worker tasks or separate worker pods. Worker A would have to fail 5 times, Worker B another 5 times, defeating rapid fail-fast.
  - A Redis-backed breaker shares endpoint health state globally across all workers.
  - States:
    - **CLOSED**: Requests flow normally. Failures increment `cb:fail:<id>`. When threshold is reached (e.g. 5 failures), `cb:open:<id>` sentinel is set with TTL `open_seconds` (e.g. 60s).
    - **OPEN**: While `cb:open:<id>` exists, workers immediately drop the delivery attempt without opening a socket or making an HTTP call, failing fast.
    - **HALF-OPEN**: When `cb:open:<id>` expires after 60s, the presence of `cb:fail:<id>` indicates the circuit is in probe mode. A limited probe quota (`half_open_max = 1`) is allowed through to test downstream recovery.
    - If the probe succeeds (HTTP 2xx), `record_success` deletes all breaker keys, resetting to CLOSED.
    - If the probe fails, `record_failure` re-sets `cb:open:<id>` with full cooldown, returning to OPEN.
- **Consequences**: Deliveries claimed while the circuit is open are recorded as failed attempts and rescheduled with backoff without consuming outbound network resources.

---

## ADR 018: Prometheus Pull-Based Metrics Architecture

- **Status**: Accepted
- **Context**: Operational monitoring requires high-resolution metrics tracking ingestion volume, delivery success/failure rates, attempt latencies, and worker queue depths.
- **Options Considered**:
  1. Push metrics via StatsD / Datadog agent over UDP.
  2. Write metrics to PostgreSQL table on every request.
  3. Pull-based Prometheus metrics endpoint (`GET /metrics`) with in-memory atomic collectors.
- **Decision**: Option 3 (`prometheus-client`).
- **Rationale**:
  - Pull-based metrics decouple the application from monitoring server availability; if Prometheus is restarting or congested, our API and worker performance is completely unaffected.
  - In-memory counters and histograms have negligible microsecond overhead compared to writing metrics to a database.
  - Histogram buckets for latency (`0.01s` to `10.0s`) allow calculating percentiles ($p_{50}, p_{90}, p_{99}$) directly in Grafana.
  - Queue depth is computed on-demand during Prometheus scrape via a fast indexed count on PostgreSQL (`status = 'pending'`), providing real-time visibility without maintaining persistent counters across crashes.
- **Consequences**: Exposing `/metrics` requires internal-only network protection or firewall rules in production deployments to prevent sensitive traffic pattern disclosure.

---

## ADR 019: Structured JSON Logging with Automatic Credential and Payload Redaction

- **Status**: Accepted
- **Context**: In production, plain-text logs are difficult to parse, search, and aggregate across distributed containers. However, naive JSON logging risks leaking customer secrets, auth tokens, and sensitive payloads into log aggregators (e.g. Datadog, CloudWatch, ELK).
- **Options Considered**:
  1. Standard library `logging` with plain text format.
  2. `structlog` with JSON renderer and custom field masking processor.
- **Decision**: Option 2.
- **Rationale**:
  - `structlog` produces machine-parseable JSON lines (`{"timestamp": "...", "level": "info", "event": "...", "delivery_id": "..."}`).
  - A custom processor `mask_sensitive_data` inspects all logged keys and masks passwords, JWT secrets, encryption keys, raw API keys, Authorization headers, and webhook payloads (`[REDACTED]`).
  - Webhook payloads are never logged in full; only metadata (event type, delivery ID, payload size) is permitted to prevent PII and credit card leakage into logs.
- **Consequences**: Developers must adhere to context-based key-value logging rather than string interpolation (`logger.info("event", key=val)` vs `logger.info(f"event {val}")`).

---

## ADR 020: Non-Root Container Security & CI with Live Service Containers

- **Status**: Accepted
- **Context**: Running containers as `root` is a critical vulnerability that allows container escapes to compromise host systems. Testing against mocked in-memory databases hides engine-specific bugs.
- **Options Considered**:
  1. Run Docker container as default `root` user; run SQLite in CI.
  2. Multi-stage build with dedicated `appuser` (UID 10001); run GitHub Actions CI with live PostgreSQL 16 and Redis 7 service containers.
- **Decision**: Option 2.
- **Rationale**:
  - Creating `appuser` (UID 10001) adheres to the Principle of Least Privilege and Kubernetes Pod Security Standards (`runAsNonRoot: true`).
  - Running CI tests against real PostgreSQL and Redis containers validates real SQL semantics (`FOR UPDATE SKIP LOCKED`, JSONB, unique indexes) and real Lua script execution, eliminating parity bugs before deployment.
## ADR 021: Empirical Benchmarking Methodology & Worker Capacity Profiling

- **Status**: Accepted
- **Context**: Estimating system throughput and latency based on theoretical assumptions produces inaccurate sizing recommendations and unreliable resume claims. An empirical, reproducible load testing harness is required.
- **Options Considered**:
  1. Rely on theoretical calculations (e.g. "FastAPI can do 10,000 req/s").
  2. External load tools like Locust / k6.
  3. Standalone, repo-native benchmarking script (`scripts/load_test.py`) with statistical latency distributions ($p_{50}, p_{90}, p_{95}, p_{99}$, mean, RPS) targeting the actual service stack.
- **Decision**: Option 3 (`scripts/load_test.py`).
- **Rationale**:
  - Requires zero additional external software or node installations; runs directly in the developer's Python virtual environment.
  - Measures the entire lifecycle: concurrent HTTP ingestion (`POST /events`), composite unique index lookups (`account_id, idempotency_key`), Redis Lua rate-limiting, and PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED` claim speed under deep queues (100, 500, 1000 items).
  - Automatically exports raw empirical data to `docs/LOAD_TESTS.md`, strictly enforcing the Honesty Rule.
- **Consequences**: Load test execution consumes local database and Redis resources; benchmarks must be run on isolated test accounts.

---

## ADR 022: Production Deployment Strategy — Docker Compose on VPS vs PaaS

- **Status**: Accepted
- **Context**: Production deployment requires running 4 interacting components: API, Delivery Worker, PostgreSQL, and Redis. Free-tier PaaS offerings (e.g., Render, Railway, Fly.io) either enforce strict inactivity sleep timeouts, lack background worker concurrency, or have low ephemeral Redis limits.
- **Options Considered**:
  1. Distributed serverless functions (AWS Lambda + SQS + RDS Aurora Serverless + ElastiCache).
  2. PaaS hobby tiers (Railway / Render free tiers).
  3. Single-node Linux VPS (Hetzner Cloud / DigitalOcean) running `docker-compose.yml` with health checks and restart policies.
- **Decision**: Option 3 ($4 - $6 / month VPS) for initial production; Kubernetes + Managed Postgres for enterprise scale.
- **Rationale**:
  - Total predictability: zero surprise egress fees or execution time limits.
  - Background worker runs as a persistent daemon with sub-second polling, avoiding cold start latency.
  - Exactly mirrors local development: developers run the exact same `docker compose up -d` locally and in production.
  - Clear horizontal scaling path: when volume exceeds 1,000 req/s, the worker and API can be split onto independent nodes while moving PostgreSQL to a managed database with read replicas.
- **Consequences**: Single VPS setup introduces a single point of failure (SPOF) for the host VM. Daily automated PostgreSQL volume backups (pg_dump / WAL archiving) are mandatory.

---

## ADR 023: Metric Cardinality Management & Exclusion of High-Cardinality Identifiers

- **Status**: Accepted
- **Context**: In operational monitoring, Prometheus creates a separate in-memory and disk time series for every unique combination of metric label key-value pairs. Including dynamic identifiers such as `endpoint_id` (a UUID per webhook endpoint), `delivery_id`, or `user_id` in Prometheus counter or histogram labels creates an unbounded high-cardinality explosion.
- **Options Considered**:
  1. Include `endpoint_id` in `DELIVERIES_DISPATCHED_TOTAL` label names (`["endpoint_id", "event_type", "status"]`).
  2. Drop `endpoint_id` from Prometheus metric labels, keeping only low-cardinality enums (`status`, `event_type`), and delegate per-endpoint drill-down to structured JSON logging (`structlog`).
- **Decision**: Option 2.
- **Rationale**:
  - With 10,000 active endpoints and 10 event types across 4 delivery statuses, Option 1 creates $10,000 \times 10 \times 4 = 400,000$ active time series. This can rapidly exhaust Prometheus server RAM, slow down TSDB compaction, and degrade scrape performance.
  - Prometheus best practices explicitly warn: *"Do not use labels with high cardinality (many different label values), such as user IDs, email addresses, or other unbounded sets of values."*
  - Structured logs (emitted via `structlog` in JSON format) already capture `endpoint_id`, `delivery_id`, `duration_ms`, and `response_status`. Log aggregation systems (Datadog, Loki, OpenSearch) use inverted indexes optimized for querying individual UUIDs without creating stateful time series.
- **Consequences**: Developers cannot query Prometheus PromQL for single-endpoint delivery rates directly in Grafana metrics; per-endpoint failure analysis is performed via log queries and PostgreSQL attempt records.

---

## ADR 024: Handling Non-Retryable Delivery Failures (Immediate Dead-Letter vs Exponential Backoff)

- **Status**: Proposed (Under Review)
- **Context**:
  Currently, when a delivery fails outbound validation or network dispatch, the worker treats all errors uniformly: it computes exponential backoff with full jitter and retries up to `settings.retry_max_attempts` (default 5 attempts over up to ~1 hour) before marking the delivery `dead`.
  Specifically:
  1. **SSRF security blocks**: Destination URLs resolving to forbidden IPs (loopback `127.0.0.1`, RFC-1918 private subnets `10.0.0.0/8`, `192.168.0.0/16`, `172.16.0.0/12`, or cloud metadata `169.254.169.254`).
  2. **Non-resolving hostnames**: DNS resolution raises `socket.gaierror` (`[Errno 11001] getaddrinfo failed` or `NXDOMAIN`).
  Under current behavior, both classes of errors consume 5 retry attempts, occupy worker concurrency slots, hold worker leases, and in the case of unresolvable hostnames, increment the Redis circuit breaker failure counter.

- **Options Considered**:
  1. **Option 1: Status Quo (Uniform Exponential Retries for All Failures)**:
     - Retry everything up to 5 attempts with exponential backoff.
     - *Pros*: Simple, unified state machine; protects against transient DNS server glitches or newly registered domains experiencing DNS propagation lag.
     - *Cons*: Wastes worker leases, consumes database I/O, delays tenant notification of invalid configuration, and unnecessarily burns retry budget on permanent security blocks.
  2. **Option 2: Bifurcated Failure Classification (Immediate Dead-Letter for SSRF Blocks; Backoff for DNS & 5xx)**:
     - Hard SSRF blocks (forbidden IP literals or DNS resolutions resolving to loopback/private/metadata subnets) immediately transition to `status = 'dead'`.
     - DNS resolution errors (`socket.gaierror` / `NXDOMAIN`) and HTTP 5xx / timeouts continue to retry with exponential backoff.
     - *Pros*:
       - Hard SSRF violations are permanent security/configuration errors: an endpoint targeting `169.254.169.254` or `127.0.0.1` will *never* become valid on subsequent attempts. Immediate transition saves worker capacity and database I/O.
       - DNS resolution failures can be transient (DNS server timeout, split-horizon DNS failover, or propagation delay when a customer registers a new domain and webhooks are sent seconds later). Retrying DNS failures allows transient DNS outages to recover.
     - *Cons*:
       - If a customer accidentally misconfigures an unresolvable hostname (e.g., typo `https://api.mycmopany.com`), it will still retry 5 times before dying.
  3. **Option 3: Immediate Dead-Letter for Both SSRF Blocks and DNS Failures**:
     - Both SSRF IP blocks and DNS `getaddrinfo` failures immediately transition to `status = 'dead'`.
     - *Pros*: Maximum worker throughput savings; immediate failure feedback to tenants.
     - *Cons*: High false-positive rate during transient DNS resolver hiccups or propagation delays, causing permanent delivery failure for potentially legitimate webhooks that would have succeeded 30 seconds later.

- **Proposed Decision**:
  Adopt **Option 2 (Bifurcated Failure Classification)**:
  1. **Hard Security & Configuration Failures -> Immediate Dead-Letter**:
     - When `validate_url_ssrf` raises an `SSRFError` due to forbidden IP subnets (loopback, private network, link-local, cloud metadata `169.254.169.254`, non-HTTPS scheme in production), the delivery immediately transitions to `status = 'dead'` (`next_attempt_at = None`, `last_error = "Permanent error: SSRF blocked (...)"`).
     - Crucially: **SSRF violations must NOT trip the destination circuit breaker**, as circuit breakers protect downstream servers from overload, whereas SSRF is a client configuration/security block.
  2. **Transient Failures -> Exponential Backoff with Jitter**:
     - Unresolvable hostnames (DNS `getaddrinfo` failure / NXDOMAIN), connection timeouts, connection resets, and HTTP 5xx responses continue to retry up to `retry_max_attempts`.

- **Trade-Off Analysis**:

| Failure Category | Examples | Proposed Action | Rationale |
| :--- | :--- | :--- | :--- |
| **Permanent Security Violation** | `http://169.254.169.254`, `http://10.0.0.1` | **Immediate `dead`** (0 retries) | IP will never become public. Zero worker resources wasted. |
| **Permanent Protocol Violation** | `http://insecure.com` in production | **Immediate `dead`** (0 retries) | Plain HTTP rejected by policy; retrying will never succeed. |
| **Transient / Unresolved DNS** | `NXDOMAIN`, `SERVFAIL`, timeout | **Retry with backoff** (5 attempts) | Protects against DNS propagation lag and temporary resolver outages. |
| **Downstream Outage / Overload** | HTTP 500, 502, 503, 504, Timeout | **Retry with backoff + Circuit Breaker** | Downstream server may recover. Exponential backoff + jitter prevents thundering herds. |
| **Downstream Client Error** | HTTP 400, 404, 422 | **Immediate `dead`** (Future Proposal) | Malformed payload or invalid endpoint path rejected by receiver. |

- **Consequences & Next Steps (When Implemented)**:
  - Add `is_permanent: bool = False` attribute to `DeliveryResult`.
  - In `app/worker.py`, check `if result.is_permanent: next_attempt = None` before updating `Delivery`.
  - Exclude permanent security failures from calling `record_failure` on the Redis circuit breaker.







