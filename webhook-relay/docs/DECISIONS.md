# Architecture decisions

These records summarize the implementation as it exists now. The [project guide](../../docs/PROJECT_GUIDE.md) explains the full behavior, and the [file reference](../../docs/FILE_REFERENCE.md) maps these decisions to code. They replace overlapping milestone/interview notes that mixed historical observations and proposed features with the current design.

## ADR 001: PostgreSQL is both durable storage and the queue

Event ingestion and delivery fan-out use one database transaction. This avoids a dual write between a database and an external broker. The worker claims work with row-level locks rather than adding Redis/RabbitMQ/Kafka queue infrastructure.

The cost is shared database load, ongoing growth of queue/audit tables, and a need to monitor indexes, disk, queue age, and retention. This does not establish a particular requests-per-second capacity.

## ADR 002: Synchronous API database access, asynchronous network delivery

FastAPI endpoints are synchronous functions using SQLAlchemy with psycopg 3, so request database work runs in the framework's thread pool. Delivery HTTP work uses HTTPX/asyncio and a concurrency semaphore. Claim locks are committed before network dispatch. Outcome database writes are offloaded to threads so a slow write does not stall every sibling HTTP timeout.

This keeps transactions short without rewriting the complete application around an asynchronous ORM. The worker still needs a bounded database connection pool and realistic batch/lease sizing.

## ADR 003: Real PostgreSQL for integration tests

SQLite cannot accurately represent the PostgreSQL JSONB/ARRAY types or `FOR UPDATE SKIP LOCKED` behavior used here. Tests therefore use a dedicated PostgreSQL database and transactional savepoints. FakeRedis with Lua support isolates most Redis behavior without requiring a live server for every unit test.

A separate real Docker-stack smoke check complements the mocks; in-process Redis testing is not a guarantee of identical network/failover behavior.

## ADR 004: Tenant-wide idempotency belongs in a database constraint

The unique pair `(account_id, idempotency_key)` is the final authority under concurrency. Equal type/payload returns the existing event. Conflicting data receives 409. A pre-insert lookup is an optimization; the IntegrityError recovery path is necessary when two writers race.

Idempotency keys are shared across API keys of one account. They are not expired automatically, and later-added endpoints do not receive historical events through duplicate submissions.

## ADR 005: Credentials serve distinct purposes

Passwords use Argon2id. Dashboard JWTs identify an account and are checked against that account's database existence. Ingestion keys are high-entropy random strings stored only as SHA-256 hashes/prefixes. Recoverable endpoint signing secrets use Fernet encryption because the worker must sign with their plaintext.

The distinction prevents raw ingestion keys from being recoverable through a key-list endpoint. It also makes the Fernet key part of disaster recovery: restoring ciphertext without the original key does not restore working signing capability.

## ADR 006: Verify signup in production, expose development shortcuts explicitly

Production signup requires a Redis-backed six-digit email code, bounded sends/verification attempts, and successful SMTP delivery. Verification storage failures fail closed. Development can expose disposable codes and use the direct signup endpoint for tests/tools.

This keeps local tests practical without silently weakening production behavior. Per-email limits are not a complete per-IP/global anti-abuse system, and password reset is not implemented.

## ADR 007: Validate the destination and pin the connection address

URL validation rejects invalid protocols/hosts/ports, embedded credentials, disallowed hostnames, and non-public IPs, including embedded IPv4 forms in IPv6. It runs at registration and before dispatch. The worker transport also resolves/validates at socket creation and connects to a numeric approved IP while preserving the original TLS hostname.

This replaces the earlier documented DNS rebinding window between a public DNS check and a second hostname lookup by the HTTP client. Environment proxies and redirects are not enabled for delivery. HTTPX/HTTP Core versions are pinned because the transport adapter uses their internal interfaces.

`ALLOW_LOCAL_RECEIVER` is an explicit broad local-network testing relaxation and is rejected in production. It must not become a production convenience switch.

## ADR 008: Leases and result checks recover abandoned work

Workers use `SKIP LOCKED` to avoid claiming the same row concurrently, a lease to recover abandoned in-flight rows, and a lock-protected check of status, per-claim UUID, attempt number and unexpired database-time lease before accepting a result. The main loop sizes a lease for the number of concurrency waves in a batch.

This fences state updates even when replay reuses an attempt number but does not create exactly-once network delivery. A receiver can process a request before a worker crashes, losing the acknowledgement/outcome write. Receivers must deduplicate delivery UUIDs and accept possible reordering.

## ADR 009: Retries use full jitter and dead-letter retention

Failed HTTP attempts use bounded exponential backoff with a uniform random delay. The default budget is five attempts; exhausted work remains as `dead`, with audit history and an explicit replay operation. Replay reuses the delivery UUID and retains old audit rows while restarting its counter.

Keeping dead work supports diagnosis and controlled recovery. It is not an automatic guarantee that every destination will recover, and the current worker does not classify HTTP 4xx errors as permanently non-retryable or consume receiver `Retry-After` headers.

## ADR 010: Redis coordinates rate limits and breakers atomically

Fixed-window Lua counters increment and establish TTL atomically. The circuit breaker uses shared endpoint keys and a single half-open probe lock so independent workers cooperate. Open circuits defer work without charging a real HTTP attempt against the retry budget.

Ingestion and delivery fail open during Redis errors to preserve availability of accepted work. Signup verification fails closed because unavailable verification state cannot prove email ownership. Fixed windows permit bursts near boundaries; this is a deliberate simpler design than a sliding-window/token-bucket limiter.

## ADR 011: Same-origin proxies and separate dashboard/API routes

The browser normally calls `/api/*`; Vite/Nginx/Caddy forward to root FastAPI routers. Dashboard `/api-keys` is explicitly outside Vite's `/api` matcher. Production APIs use `/api`, while root business routes belong to the SPA. Documentation and health routes have deliberate proxy handling.

The backend has no default cross-origin CORS middleware. Separate-origin deployments must add an appropriate proxy or an intentional CORS configuration. SessionStorage/memory credentials and query-cache clearing protect normal account switching, but they do not remove the need for XSS defenses.

## ADR 012: Metrics are process-local, and documentation must reflect measured behavior

API and worker registries are separate; worker dispatch counters have their own metrics listener. The API queue gauge is computed from the database. Public proxies deny metrics, and event-type labels are bounded to limit cardinality.

Benchmark reports now record current-run result objects and runner metadata instead of hard-coded workstation specifications, prices, assumed bottlenecks, or capacity guarantees. Reports live under ignored `artifacts/` instead of overwriting maintained guides.

## Possible future work, not implemented guarantees

Potential enhancements include retry classification, scheduled retention, authentication abuse controls, password recovery/refresh tokens, organizations/roles, managed secret rotation, receiver backpressure policies, historical analytics, and external queue/partitioning strategies at demonstrated scale.

A reserved setting or old proposal is not evidence that one of these features exists. Check the implementation and tests before advertising it.
