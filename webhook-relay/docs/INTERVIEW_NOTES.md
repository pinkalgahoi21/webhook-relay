# SDE-1 Technical Interview Notes

These notes provide deep explanations, trade-offs, and defense of every architectural decision. Written so you can confidently explain and defend the codebase in technical interviews.

---

# Milestone 1: Skeleton, Database Engine, & DB-Aware Health Check

### Plain-Language Explanation
Milestone 1 establishes the production backbone of the service:
- A structured FastAPI application configured with Pydantic settings reading from `.env`.
- A resilient SQLAlchemy connection pool to PostgreSQL running in Docker Compose with `pool_pre_ping=True` and connection pooling controls (`pool_size=10`, `max_overflow=20`).
- A `/health` endpoint that actually verifies database connectivity with `SELECT 1` rather than just reporting the Python process is running.
- Pytest test suite running against real PostgreSQL with connection isolation.

### Key Design Choices & Trade-offs
1. **Liveness vs. Readiness in `/health`:**
   - Many naive health checks simply return `{"status": "ok"}` when the HTTP server responds. If the database crashes, traffic is still routed to the service, causing cascading 500 errors.
   - Our `/health` executes a lightweight query (`SELECT 1`). If the database fails, it returns HTTP 503 Service Unavailable with JSON details (`{"status": "degraded", "db": "error"}`).
   - Trade-off: Running `SELECT 1` adds minimal overhead per health check ping. We mitigate load by keeping the query trivial.

2. **`pool_pre_ping=True`:**
   - Database connections can drop silently due to firewall timeouts, database restarts, or idle connection drops. Without `pool_pre_ping`, an API worker might grab a dead connection from the pool and fail the user's request.
   - `pool_pre_ping` tests connection liveness before handing it to a request handler, automatically reconnecting if the socket is dead.
   - Trade-off: One lightweight ping per checkout, negligible compared to the stability gain.

### 5 Likely Interview Questions & Defenses

1. **Q: Why did you test against real PostgreSQL instead of SQLite in-memory?**
   - **Answer**: "SQLite does not support Postgres-specific locking constructs like `SELECT ... FOR UPDATE SKIP LOCKED`, which our worker relies on to prevent multiple workers from claiming the same webhook delivery. SQLite also behaves differently with concurrency, types (JSONB, UUID), and transactions. Testing on SQLite leads to tests passing locally while failing in production. We use Dockerized Postgres with per-test transaction rollback so tests remain fast (<1s total) without sacrificing realism."

2. **Q: What happens if your database goes down? How does `/health` handle it?**
   - **Answer**: "The `/health` endpoint catches `SQLAlchemyError` and returns HTTP 503 instead of throwing an unhandled 500. Container orchestrators (like Kubernetes or AWS ECS) or load balancers use this 503 to take the container out of rotation or restart it, while the JSON body still explains what component failed."

3. **Q: What is the difference between `pool_size` and `max_overflow` in SQLAlchemy?**
   - **Answer**: "`pool_size` is the number of persistent database connections maintained in the pool at steady state. `max_overflow` is the number of temporary connections that can be opened beyond `pool_size` during unexpected traffic spikes. Once both are exhausted, incoming requests wait up to `pool_timeout` seconds before raising a `TimeoutError`. This protects PostgreSQL from connection starvation and memory exhaustion."

4. **Q: Why do you use `yield` in the FastAPI `get_db` dependency?**
   - **Answer**: "`yield` turns `get_db` into a generator context manager. The code before `yield` creates the `SessionLocal()` and passes it to the route handler. The code in the `finally` block runs after the response is sent, guaranteeing `db.close()` is executed even if the route raised an unhandled exception. This completely prevents connection leaks."

5. **Q: Why are your API routes synchronous `def` instead of `async def`?**
   - **Answer**: "FastAPI executes synchronous `def` routes in an external threadpool (`anyio.to_thread.run_sync`). Because our database driver is synchronous psycopg 3, running it inside an `async def` route would block the main asyncio event loop, freezing all concurrent requests. By using `def`, each request gets a thread without blocking the server."

---

# Milestone 2: Accounts, Password Security, JWT, & Alembic Migrations

### Plain-Language Explanation
Milestone 2 implements multi-tenant authentication:
- Account registration (`/auth/signup`) storing email and password.
- Passwords hashed using modern, memory-hard Argon2id.
- Account authentication (`/auth/login`) issuing signed HMAC-SHA256 (HS256) JSON Web Tokens.
- Dependency injection (`get_current_account`) to authenticate subsequent requests via the `Authorization: Bearer <token>` header.
- Alembic database migration management versioning schema changes.

### Key Design Choices & Trade-offs
1. **Argon2id over bcrypt/PBKDF2:**
   - Argon2id is the winner of the Password Hashing Competition and the current gold standard recommended by OWASP. It combines data-independent and data-dependent memory access, making it resilient to both side-channel attacks and GPU-accelerated brute forcing.
   - Trade-off: Higher memory consumption per verification (~64MB) compared to bcrypt (~4KB).

2. **Dummy Hash to Thwart Timing-Based User Enumeration:**
   - When an attacker submits `/auth/login` with an email that does not exist, a naive system checks `if not account: return 401` immediately (~1ms). If the email exists but password is wrong, it hashes the password (~80ms).
   - This 80x timing difference allows attackers to easily enumerate valid user emails.
   - We execute `verify_password` against a pre-computed dummy hash when the user is not found, ensuring uniform response times across valid and invalid accounts.

3. **Database Account Verification on Token Authentication:**
   - Instead of trusting the JWT blindly without touching the database, `get_current_account` decodes the UUID `sub` and queries `db.get(Account, account_id)`.
   - Trade-off: One indexed primary-key query per authenticated request.
   - Benefit: Immediate revocation if an account is deleted or disabled, avoiding stale permissions.

### 5 Likely Interview Questions & Defenses

1. **Q: Why did you choose Argon2id instead of bcrypt?**
   - **Answer**: "bcrypt is limited to 72 bytes of password input (silently ignoring anything beyond 72 bytes) and only provides computational cost scaling, which GPUs can crack efficiently. Argon2id incorporates memory hardness: it requires large blocks of RAM per hash evaluation, eliminating the parallelism advantage of GPUs and ASICs. It also defends against side-channel cache attacks."

2. **Q: How do you prevent user enumeration attacks on your `/auth/login` endpoint?**
   - **Answer**: "Two ways: first, the error message for non-existent emails and wrong passwords is identical: `401 Invalid credentials`. Second, we prevent timing attacks. Because Argon2id is intentionally slow (~80ms), returning immediately on an unknown email would reveal account existence. When no account is found, we run the verification against a pre-computed dummy hash, ensuring both code paths take the exact same amount of time."

3. **Q: What is the structure of a JWT and what is signed vs encrypted?**
   - **Answer**: "A JWT consists of three base64url-encoded parts separated by dots: Header, Payload, and Signature. In our implementation using HS256, the payload is signed, NOT encrypted. Anyone can read the payload (`sub`, `exp`, `iat`). The signature prevents tampering: if any byte in the header or payload is modified, the signature check fails because only our backend holds the secret key."

4. **Q: Why do you query the database in `get_current_account` instead of making JWTs completely stateless?**
   - **Answer**: "Stateless JWTs suffer from the revocation problem: once issued, a token remains valid until its expiration timestamp even if the user's account is suspended, deleted, or compromised. By doing a fast primary-key lookup (`db.get(Account, account_id)`) on the indexed UUID, we gain immediate revocation capability with negligible (<1ms) overhead."

5. **Q: How does Alembic track which migrations have been applied to PostgreSQL?**
   - **Answer**: "Alembic maintains an internal table named `alembic_version` with a single column `version_num`. When `alembic upgrade head` runs, it compares the revision hash stored in `alembic_version` against the migration script dependency graph in `migrations/versions/`. It runs any pending migrations sequentially in transactions and updates `version_num` upon completion."

---

# Milestone 3: API Keys, Webhook Endpoints, SSRF Defense, & Tenant Isolation

### Plain-Language Explanation
Milestone 3 equips the platform with the core resources needed for automated webhook delivery:
- **API Key Management (`/api-keys`)**: Machines use API keys (`whr_live_...`) to ingest events. We store only SHA-256 hashes of the keys. The raw key is returned exactly once at creation and never exposed in list/get endpoints.
- **Webhook Endpoint Management (`/endpoints`)**: Tenants register HTTPS destination URLs and event subscriptions. Each endpoint is assigned a cryptographically random HMAC secret (`whsec_...`).
- **Secret Encryption at Rest**: Unlike passwords or API keys which are one-way hashed, webhook signing secrets must be recovered in plaintext by the delivery worker to sign outgoing HTTP requests with HMAC-SHA256. We encrypt them in PostgreSQL using Fernet (AES-128-CBC + HMAC-SHA256).
- **SSRF (Server-Side Request Forgery) Defense**: Because the service sends outbound HTTP requests to user-supplied URLs, attackers could probe internal VPC networks, loopback interfaces (`localhost`, `127.0.0.1`), or cloud metadata endpoints (`169.254.169.254`). We enforce HTTPS and resolve DNS to ensure all destination IPs are strictly public.
- **Strict Tenant Isolation**: All endpoints filter by `account_id`. Cross-tenant access attempts return HTTP 404 (never 403) to prevent ID enumeration.

### Key Design Choices & Trade-offs
1. **Fernet Encryption vs. Hashing for Endpoint Secrets:**
   - Password and API keys can be one-way hashed because verification only requires `hash(input) == stored_hash`.
   - Webhook signing secrets cannot be one-way hashed: our delivery worker must compute `HMAC_SHA256(secret, payload)`. To sign, the worker needs the plaintext secret.
   - We use symmetric envelope encryption with Fernet (`cryptography` library) using a master key (`FERNET_KEY`) injected via environment variables.

2. **Returning HTTP 404 instead of 403 for Unauthorized Resources:**
   - If User A creates endpoint UUID `11111111-1111-1111-1111-111111111111`, and User B requests `GET /endpoints/11111111-1111-1111-1111-111111111111`:
     - Returning 403 Forbidden leaks information: "This resource exists, but you don't own it."
     - Returning 404 Not Found conceals existence: an attacker cannot probe whether an ID exists.

3. **Multi-Stage SSRF Validation & DNS Rebinding Trade-off:**
   - We check scheme (`https://` required) and resolve DNS, verifying every returned IP against loopback (`127.0.0.0/8`, `::1`), private (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), and link-local/cloud metadata (`169.254.169.254`).
   - Trade-off: DNS resolution adds a brief latency check during registration and immediately prior to dispatch.
   - Known limitation: A DNS rebinding attack (where an attacker's DNS server returns a public IP during registration and flips to `127.0.0.1` milliseconds later) is possible unless socket IPs are pinned at the transport layer. We mitigate this by validating before dispatch and document IP pinning as future production work.

### 5 Likely Interview Questions & Defenses

1. **Q: Why are API keys one-way hashed with SHA-256 while endpoint signing secrets are encrypted with Fernet?**
   - **Answer**: "API keys are authentication credentials used by inbound requests: we only need to verify them, which is done by hashing the incoming key and comparing it against the stored SHA-256 hash using constant-time `secrets.compare_digest`. We never need the plaintext API key back. Conversely, webhook signing secrets are used by our outbound delivery worker to compute HMAC-SHA256 signatures over request bodies. To compute the signature, the worker requires the original plaintext secret. Therefore, signing secrets cannot be hashed; they must be reversibly encrypted at rest using symmetric encryption (Fernet) and decrypted in memory only when signing."

2. **Q: How does your service defend against SSRF (Server-Side Request Forgery)?**
   - **Answer**: "First, we enforce HTTPS: non-HTTPS schemes like `http://`, `file://`, or `ftp://` are immediately rejected with HTTP 422. Second, we resolve the domain name using `socket.getaddrinfo` and parse every resolved IP address using Python's `ipaddress` module. We reject any IP belonging to loopback (`127.0.0.0/8`), private networks (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), link-local/cloud metadata ranges (`169.254.169.254`), multicast, or IPv4-mapped IPv6 ranges. We validate both on endpoint registration and immediately before the delivery worker dispatches an HTTP request."

3. **Q: What is a DNS rebinding attack and how would you defend against it in production?**
   - **Answer**: "In a DNS rebinding attack, an attacker controls their own domain and authoritative DNS nameserver. When registering the webhook, their nameserver returns a benign public IP address (e.g. `93.184.216.34`) with a DNS TTL of 0. When our delivery worker makes the actual HTTP request, the nameserver resolves the same domain to an internal IP (e.g., `169.254.169.254` or `127.0.0.1`). To completely eliminate this Time-of-Check to Time-of-Use (TOCTOU) gap, production architectures pin the socket IP: the application resolves the IP, validates it, opens a raw socket directly to that IP address, and sets the HTTP `Host` header to the domain name, or configures a custom HTTP transport."

4. **Q: Why does your API return HTTP 404 instead of 403 when a user requests another tenant's endpoint?**
   - **Answer**: "Returning HTTP 403 Forbidden creates an ID enumeration vulnerability: it confirms to an attacker that the targeted resource ID exists in the system. By querying with `WHERE id = :id AND account_id = :account_id` and returning HTTP 404 Not Found when no rows match, unauthorized resource IDs and nonexistent random UUIDs are completely indistinguishable. This protects our tenants' privacy and prevents resource probing."

5. **Q: What is the purpose of storing an API key prefix like `whr_live_a1b2` in the database?**
   - **Answer**: "Because the full API key is only shown once and stored as a one-way SHA-256 hash, neither the user nor our system can view the raw key again. Storing a non-sensitive prefix (e.g. the first 14 characters) allows users to identify which key is which in a dashboard or list endpoint (e.g., 'production-key ending in ...a1b2') without exposing sufficient entropy for an attacker to reconstruct or brute-force the remaining 26+ random characters."

---

# Milestone 4: Event Ingestion, Idempotency, & Transactional Fan-Out

### Plain-Language Explanation
Milestone 4 implements the event ingestion pipeline:
- Ingestion endpoint: `POST /events` authenticated with an API key and requiring an `Idempotency-Key` header.
- Atomic fan-out: When an event arrives, the service determines all active endpoints subscribed to that event type (or wildcard subscribers) and inserts the event and all corresponding pending delivery rows in a **single atomic PostgreSQL transaction**.
- Idempotency guarantees:
  - Resending an event with the **same** idempotency key and **identical** payload returns HTTP 200 OK with the original event, and does NOT generate duplicate deliveries.
  - Reusing an idempotency key with a **different** payload or event type returns HTTP 409 Conflict to catch client-side bugs.
- Race conditions: Two concurrent requests with the same idempotency key are safely handled: the unique database constraint `UNIQUE(account_id, idempotency_key)` rejects the second insert, which rolls back and returns the committed event.

### Key Design Choices & Trade-offs
1. **Single Transaction Ingestion vs. Asynchronous Outbox:**
   - Writing the event and delivery rows in one transaction ensures strict durability: if the client receives HTTP 202 Accepted, the deliveries are guaranteed to be in the database ready for the worker.
   - Trade-off: If a tenant has 1,000+ endpoints, inserting 1,000 rows inside the HTTP request transaction increases latency and lock contention. For enterprise scale, an asynchronous Outbox pattern (writing 1 event row + publishing an event ID to a queue) is the recommended evolution path.

2. **Idempotency: HTTP 200 vs 409:**
   - Following Stripe and IETF idempotency specs: identical retries succeed with 200 (safe network retries), while key collisions with mutated bodies fail with 409 (preventing silent logic bugs).

3. **Wildcard Endpoint Subscriptions:**
   - An endpoint with an empty `event_types: []` list acts as a wildcard receiver, subscribing to all events. Endpoints with specific types only match their subscribed topics.

### 5 Likely Interview Questions & Defenses

1. **Q: Why do you insert the event and all its delivery rows in the same transaction before returning 202?**
   - **Answer**: "To guarantee zero message loss. If we accepted the event and wrote delivery rows asynchronously or in Redis, a database crash, Redis eviction, or process crash could lose the delivery tasks after acknowledging acceptance to the client. By writing the event row and all delivery rows in one ACID transaction in PostgreSQL, once the client receives HTTP 202 Accepted, the delivery workload is durably committed to disk."

2. **Q: What is the limitation of doing fan-out in the ingestion transaction? When would you change it?**
   - **Answer**: "The write latency scales linearly ($O(E)$) with the number of matched endpoints. If a tenant has 5 endpoints, the bulk insert takes 2ms. If a tenant has 5,000 endpoints, holding a database transaction open to insert 5,000 rows bloats API response time to hundreds of milliseconds and increases lock contention on the database. In an enterprise system with high fan-out, we would switch to the Transactional Outbox pattern: write the event row and a single outbox record in the transaction, return 202 immediately, and have background fan-out workers generate the delivery rows."

3. **Q: How do you prevent race conditions when two identical requests with the same Idempotency-Key arrive at the exact same millisecond?**
   - **Answer**: "We do not rely solely on application-level read checks. We enforce a composite database unique constraint: `UNIQUE(account_id, idempotency_key)`. When two concurrent requests run, both may pass the initial `SELECT` check, but at `commit()`, PostgreSQL serializes the index insertion. The second request immediately raises an `IntegrityError`. Our service catches the exception, issues a `db.rollback()`, queries the winner's committed event, validates that the payloads match, and returns the winner's event with HTTP 200 OK."

4. **Q: Why return HTTP 409 Conflict when an idempotency key is reused with a different payload?**
   - **Answer**: "An idempotency key is a promise from the client that a request represents one specific operation. If a client sends key `checkout_101` with `amount: 50` and later sends key `checkout_101` with `amount: 100`, either the client has a bug in its key generation logic or someone is attempting an exploit. Silently ignoring the second payload or overwriting the first would corrupt data. Returning HTTP 409 Conflict explicitly informs the client that the key has already been consumed by a different request payload."

5. **Q: Why do you store the event payload as PostgreSQL `JSONB` instead of `TEXT` or `JSON`?**
   - **Answer**: "`JSONB` stores JSON in a decomposed binary format rather than raw text. While ingestion has a minor parsing overhead, `JSONB` eliminates redundant whitespace, enforces JSON validity at the database engine level, and critically, supports indexing (like GIN indexes) and native containment queries (`payload @> '{\"order_id\": \"123\"}'`) without having to parse text strings."

---

# Milestone 5: Delivery Worker, HMAC Signing, & Attempt Audit Logging

### Plain-Language Explanation
Milestone 5 implements the asynchronous execution engine of Webhook Relay:
- **Delivery Worker**: A background daemon that polls PostgreSQL using `SELECT ... FOR UPDATE SKIP LOCKED` to safely claim pending and expired webhook deliveries across any number of concurrent worker processes without lock contention.
- **Lease Mechanics & Crash Recovery**: When a worker claims a delivery, it marks it `in_flight` with a `lease_until` timestamp. If a worker process crashes mid-delivery, the lease expires; subsequent worker queries automatically recover the delivery without needing a separate reaper daemon.
- **HMAC-SHA256 Signing**: Every outbound webhook is cryptographically signed using the endpoint's secret and sent with `X-Webhook-Signature: t={timestamp},v1={hmac}`. The inclusion of the Unix timestamp prevents replay attacks.
- **Attempt Audit Log**: Every outbound attempt is recorded in the append-only `delivery_attempts` table with response status code, execution duration in milliseconds, and error messages.
- **Mock Webhook Receiver**: A dedicated test receiver supporting failure injection (fixed status codes, artificial latency, random failure rates, and complete outage simulation) to thoroughly test the delivery system.

### Key Design Choices & Trade-offs
1. **Never Hold Database Transactions During HTTP Calls:**
   - The worker claims a batch in a sync transaction, marks rows `in_flight`, commits, and closes the transaction immediately.
   - HTTP dispatch occurs over `httpx.AsyncClient`.
   - Once all HTTP calls complete, a fresh short transaction records the results.
   - If we held a DB transaction open during HTTP calls, slow receiver servers (e.g. 10s latency) would exhaust our PostgreSQL connection pool.

2. **`SELECT ... FOR UPDATE SKIP LOCKED` vs. Redis/Celery Queue:**
   - PostgreSQL is the authoritative source of truth. By using `SKIP LOCKED`, multiple workers can scale horizontally without a separate message broker or coordination layer.
   - Redis can be flushed or restarted without losing any delivery state.

3. **Replay Protection via Timestamp Binding:**
   - Webhook signatures sign `f"{timestamp}.{body}"`. Receivers can reject any webhook whose timestamp is older than 5 minutes (300 seconds), making intercepted webhooks impossible to replay later.

### 5 Likely Interview Questions & Defenses

1. **Q: How does `SELECT ... FOR UPDATE SKIP LOCKED` work and why is it superior to standard polling?**
   - **Answer**: "Standard `SELECT ... FOR UPDATE` acquires an exclusive lock on matching rows. If Worker A locks 50 rows, Worker B executing the same query will block and wait until Worker A commits. If both workers attempt to lock rows in different orders, it triggers PostgreSQL deadlocks. With `SKIP LOCKED`, PostgreSQL ignores any row currently locked by another open transaction and immediately returns the next available unlocked rows. This gives us lock-free, zero-contention parallel queue processing directly inside PostgreSQL without external queue software."

2. **Q: Why must you commit the database transaction BEFORE making outbound HTTP requests?**
   - **Answer**: "Holding a database transaction open during outbound network I/O is a critical anti-pattern. Third-party receiver servers can be slow, unresponsive, or maliciously stall connections for 10 seconds or more. If 20 concurrent HTTP requests hold open 20 database connections, the PostgreSQL connection pool is instantly exhausted, starving incoming API ingestion and health checks. We commit the `in_flight` state immediately, release the database connection back to the pool, execute the HTTP calls asynchronously, and open a short transaction only to record the results."

3. **Q: How does your worker recover deliveries if a worker process crashes mid-flight?**
   - **Answer**: "When a worker claims a delivery, it sets `lease_until = now() + 60s`. If the worker crashes, the row remains in `in_flight` status, but its lease eventually expires. Our primary claim query explicitly looks for: `(status = 'pending' AND next_attempt_at <= now) OR (status = 'in_flight' AND lease_until < now)`. This means any healthy worker will automatically reclaim the stranded delivery on the next poll. Crucially, `attempt_count` is incremented at claim time, ensuring that a crashed attempt counts toward the retry budget and cannot crash workers in an infinite loop."

4. **Q: How does your HMAC signature prevent replay attacks?**
   - **Answer**: "A naive HMAC signs only the JSON body (`HMAC(secret, body)`). An attacker intercepting network traffic over plain HTTP or via an intermediary proxy could capture the valid payload and signature and replay it hours later to re-trigger an action (e.g., duplicate order fulfillment). Our signature binds a Unix epoch timestamp directly into the HMAC input: `signed_data = f'{timestamp}.{body}'`. The receiver validates both the cryptographic hash and ensures that `abs(now - timestamp) <= 300` seconds. Since the timestamp is covered by the HMAC, an attacker cannot modify the timestamp without invalidating the signature."

5. **Q: Why are delivery semantics defined as at-least-once rather than exactly-once?**
   - **Answer**: "In distributed systems communicating over unreliable networks, exactly-once delivery is provably impossible under the Two Generals' Problem. Consider the scenario where our worker sends an HTTP request, the receiver processes it successfully, but the receiver's TCP ACK or HTTP 200 response drops due to network partition. From our system's perspective, the request timed out. We must retry, causing the receiver to receive the event a second time. Therefore, our system guarantees AT-LEAST-ONCE delivery, and consumers are expected to implement idempotent processing using the `X-Webhook-Id` or event idempotency key."

---

# Milestone 6: Exponential Backoff, Jitter, Dead-Letter Queue & Replay

### Plain-Language Explanation
Milestone 6 adds resilient fault tolerance to webhook deliveries:
- **Exponential Backoff with Full Jitter**: Rather than retrying immediately or at static intervals, subsequent retry delays grow exponentially ($10\text{s}, 20\text{s}, 40\text{s}, \dots$) capped at 1 hour. Full Jitter randomizes each delay uniformly between 0 and the calculated ceiling to desynchronize retries across concurrent deliveries and avoid thundering herds.
- **Dead-Letter State (`status = 'dead'`)**: When a delivery fails repeatedly and reaches `retry_max_attempts` (default 5), it is marked `dead`. The delivery worker stops querying it, protecting system throughput from permanently broken endpoints.
- **Self-Serve Replay API (`POST /deliveries/{id}/replay`)**: Allows a tenant to fix their downstream service and manually re-queue dead deliveries back to `pending` with `attempt_count = 0` and `next_attempt_at = now()`.

### Key Design Choices & Trade-offs
1. **Full Jitter vs Equal Jitter vs Decorrelated Jitter:**
   - As demonstrated by AWS Architecture research, Full Jitter offers the lowest total work and client queue time while eliminating clustered retry spikes.
2. **Dead-Letter State in Database vs Separate Dead-Letter Queue (DLQ):**
   - In our relational architecture, keeping dead deliveries in the same `deliveries` table under `status = 'dead'` ensures zero data loss, foreign key consistency, and immediate single-row replay updates without message serialization across systems.

### 5 Likely Interview Questions & Defenses

1. **Q: What is the "thundering herd" problem and how does Full Jitter solve it?**
   - **Answer**: "If 10,000 webhook deliveries fail simultaneously during a 30-second outage at a major provider, pure exponential backoff will schedule all 10,000 retries at the exact same future timestamp ($t + 10\text{s}$). When that timestamp arrives, all 10,000 requests hit the recovering server at once, immediately crashing it again. Full Jitter picks a uniform random delay between $0$ and $\min(\text{cap}, \text{base} \cdot 2^{\text{attempt}-1})$. This completely desynchronizes the retries, spreading them out evenly over time and giving the recovering service room to stabilize."

2. **Q: Why cap the exponential backoff delay at 1 hour (`retry_max_delay`)?**
   - **Answer**: "Without a cap, exponential growth quickly reaches absurd durations ($2^{10} \times 10\text{s} \approx 2.8\text{ hours}$, $2^{20} \approx 120\text{ days}$). A 1-hour cap ensures that events continue to be retried regularly over days without starving the worker, yet allowing reasonable promptness once a customer fixes a DNS or deploy issue."

3. **Q: Why don't you delete dead deliveries after maximum retries?**
   - **Answer**: "Deleting failed deliveries causes irreversible data loss and destroys the audit trail. Customers need to know *why* an event was not delivered (e.g. reviewing error codes and timestamps in `delivery_attempts`). Retaining dead deliveries allows tenants to inspect the error, repair their endpoint, and trigger a self-serve replay."

4. **Q: How does the replay endpoint ensure tenant isolation?**
   - **Answer**: "The replay endpoint `POST /deliveries/{id}/replay` joins `Delivery` through its parent `Event` to verify that `event.account_id == current_account.id`. If a tenant attempts to replay a delivery belonging to another tenant, the query returns 404 Not Found, preventing cross-tenant information leakage or denial-of-service."

5. **Q: Is it safe to reset `attempt_count` to 0 upon manual replay?**
   - **Answer**: "Yes. When a user explicitly calls `/replay`, they are declaring that they have diagnosed and fixed the issue with their receiving endpoint. Resetting `attempt_count` gives the delivery a fresh 5-attempt retry budget under exponential backoff. The previous attempt history in `delivery_attempts` is preserved for historical auditing."

---

# Milestone 7: Redis Rate Limiting & Circuit Breaker

### Plain-Language Explanation
Milestone 7 protects both incoming and outgoing pathways using Redis:
- **Fixed-Window Ingestion Rate Limiter**: Rate-limits incoming calls to `POST /events` per API key (default: 100 requests / 60 seconds). If exceeded, returns HTTP 429 Too Many Requests with a `Retry-After` header. Uses an atomic Redis Lua script combining `INCR` and `EXPIRE`.
- **Per-Endpoint Circuit Breaker**: Tracks consecutive delivery failures per customer webhook endpoint. If 5 consecutive failures occur, the circuit breaker **OPENS** for 60 seconds. During OPEN state, delivery attempts fail fast without opening HTTP sockets or wasting worker connection slots. After 60 seconds, it enters **HALF-OPEN**, allowing a single probe request to verify endpoint recovery.

### Key Design Choices & Trade-offs
1. **Atomic Lua Script for Rate Limiting:**
   - In Redis, executing `INCR` followed by `EXPIRE` over two network roundtrips has a fatal race condition: if the application crashes or loses connection between the two calls, the key is created without a TTL and lives forever, permanently blocking the tenant. A Lua script executes atomically on the Redis engine.
2. **Fixed-Window vs Token Bucket / Sliding Window:**
   - Fixed-window provides $O(1)$ memory (1 integer key per active API key per minute) and predictable auto-expiration. While it has a boundary burst characteristic ($2\times$ rate at minute boundary), this is acceptable for API tiering and much lighter than storing timestamp lists in Sorted Sets.
3. **Circuit Breaker in Redis vs Worker Memory:**
   - In distributed deployments, workers run as multiple concurrent asyncio processes or container instances. An in-memory breaker in worker A cannot notify worker B. Storing breaker state in Redis ensures unified global health tracking across all workers.

### 5 Likely Interview Questions & Defenses

1. **Q: Why must `INCR` and `EXPIRE` be executed in a Redis Lua script instead of two separate Python commands?**
   - **Answer**: "If executed as two separate commands, a network drop, application crash, or Redis failover between the `INCR` and `EXPIRE` leaves the rate limit key without an expiration TTL. Because Redis never evicts a key without a TTL (unless memory exhaustion policies trigger), that API key would remain permanently rate-limited even days later. Redis executes Lua scripts atomically on its single-threaded execution loop, guaranteeing that if the key is incremented for the first time, its TTL is guaranteed to be set in the exact same operation."

2. **Q: What is the boundary burst issue in fixed-window rate limiting, and how would you fix it if required?**
   - **Answer**: "With fixed windows (e.g. 100 requests per 60s bucket aligned to clock minutes), a client could send 100 requests at 12:00:59 and another 100 requests at 12:01:01. Over that 2-second span, 200 requests were allowed, effectively doubling the configured rate. If this burst is unacceptable, we can upgrade to a sliding-window counter using Redis hashes (weighting previous window count by time elapsed) or a Token Bucket algorithm implemented in Lua."

3. **Q: Describe the 3 states of your circuit breaker and how transitions occur.**
   - **Answer**: 
   "
   1) **CLOSED**: Normal state. Outbound requests are dispatched. Consecutive failures increment `cb:fail:<endpoint_id>`. If failures reach the threshold (5), `cb:open:<endpoint_id>` is created with a 60-second TTL.
   2) **OPEN**: While `cb:open` exists, `allow_request` immediately returns `'open'`. The worker marks the delivery attempt failed without making any network call, failing fast.
   3) **HALF-OPEN**: Once 60 seconds pass, `cb:open` expires. Since `cb:fail` is still $\ge 5$, the breaker enters HALF-OPEN. It permits a single probe request (`half_open_max = 1`). If the probe succeeds (HTTP 2xx), `record_success` deletes all breaker keys, returning to **CLOSED**. If the probe fails, `record_failure` re-creates `cb:open` for another 60 seconds, returning to **OPEN**."

4. **Q: Why is a circuit breaker critical for a webhook delivery engine? Isn't exponential retry enough?**
   - **Answer**: "Exponential retry handles individual delivery retries, but if a customer endpoint goes down completely and thousands of deliveries are scheduled, workers will open HTTP sockets for all of them, each waiting up to 10 seconds for a timeout. With a concurrency limit of 10 workers, 10 dead deliveries completely saturate the worker pool for 10 seconds, starving deliveries destined for healthy customer endpoints. The circuit breaker trips after 5 failures and immediately skips subsequent deliveries before network dispatch (fast-fail without consuming HTTP sockets), preserving worker concurrency for healthy tenants."

5. **Q: How does `fakeredis` with `lupa` enable reliable unit testing for Redis and Lua scripts?**
   - **Answer**: "`fakeredis` provides an in-memory Redis server implementation for Python. When paired with `lupa` (a Python binding to Lua), `fakeredis` actually executes Lua scripts in-process via an embedded Lua runtime. This allows our test suite to test atomic Lua rate limiting and circuit breaking scripts with 100% fidelity without spinning up a live Redis container or suffering from network flakiness."

---

# Milestone 8: Production Observability, Structured Logging, & CI/CD Pipeline

### Plain-Language Explanation
Milestone 8 equips Webhook Relay with enterprise observability and automated quality assurance:
- **Prometheus Metrics (`/metrics`)**: Standardized telemetry scraping endpoint exposing counters for ingested events and delivery results, latency histograms for outbound HTTP calls, and live queue depth gauges for pending workloads.
- **Structured JSON Logging (`structlog`)**: Replaces unstructured console text with machine-parseable JSON lines containing timestamps, logger names, log levels, and contextual request/delivery metadata.
- **Automatic Data Sanitization**: A custom logging processor inspects every log event and redacts passwords, JWT secrets, Fernet encryption keys, raw API keys, Authorization headers, and raw event payloads to guarantee zero credential or customer PII leaks into log pipelines.
- **Production Containerization**: Multi-stage `Dockerfile` running as a non-privileged `appuser` (UID 10001) with internal container health checks.
- **Multi-Service Docker Compose & GitHub Actions CI**: Complete stack definition (`api`, `worker`, `postgres`, `redis`, `mock-receiver`) with health check dependencies, and automated GitHub Actions testing against live PostgreSQL 16 and Redis 7 containers.

### Key Design Choices & Trade-offs
1. **Pull (Prometheus) vs Push (StatsD/Datadog):**
   - Prometheus pull architecture guarantees our application is never blocked by or coupled to an external metrics receiver. In-memory atomic counters have near-zero overhead.
2. **On-Demand Gauge Computation vs Persistent Redis Counter:**
   - Instead of maintaining a fragile queue depth counter across worker crashes, `/metrics` queries PostgreSQL directly (`COUNT(*) WHERE status = 'pending'`), ensuring the metric is always 100% accurate.
3. **Redaction Processor in Logging Pipeline:**
   - Centralizing sanitization in a structlog processor ensures developers cannot accidentally leak customer secrets or payload contents through ad-hoc log statements.

### 5 Likely Interview Questions & Defenses

1. **Q: Why use Prometheus histograms instead of averages for delivery latency?**
   - **Answer**: "Averages hide critical tail latency. If 99 deliveries take 10ms and 1 delivery stalls for 10,000ms, the average is ~110ms, concealing a severe timeout problem. Prometheus histograms collect observations into cumulative buckets (e.g. 10ms, 50ms, 100ms, 500ms, 2s, 10s). Using the Prometheus function `histogram_quantile(0.99, rate(delivery_duration_seconds_bucket[5m]))`, we can accurately compute the $p_{99}$ latency, pinpointing degraded downstream endpoints."

2. **Q: How does your structured logging architecture prevent customer PII or credential leaks?**
   - **Answer**: "We configure a dedicated structlog processor, `mask_sensitive_data`, in the log processing pipeline. It intercepts every dictionary of log attributes before serialization. Any key matching sensitive patterns (`password`, `jwt_secret`, `fernet_key`, `raw_key`, `authorization`, `payload`) is replaced with `'[REDACTED]'`. We deliberately redact the entire customer event payload, logging only metadata (e.g., `event_type`, `delivery_id`, `byte_size`), adhering to strict compliance standards (GDPR, PCI-DSS)."

3. **Q: Why does the Docker container run under a non-root user (`appuser`, UID 10001)?**
   - **Answer**: "Running containerized processes as root is a major security risk. If an attacker exploits a remote code execution vulnerability in any Python dependency, running as root grants them root permissions inside the container, drastically increasing the likelihood of a container escape to the host kernel. We create a dedicated group and user `appuser` with UID 10001 without login shell or home directory, following the Principle of Least Privilege and Kubernetes Pod Security Standards."

4. **Q: Why do your GitHub Actions CI tests run against live Postgres and Redis containers rather than mocks?**
   - **Answer**: "Mocks and in-memory substitutes like SQLite do not support Postgres-specific SQL dialect features such as `SELECT ... FOR UPDATE SKIP LOCKED`, window functions, or `JSONB` index containment. Similarly, testing circuit breaker and rate-limiting logic requires verifying real Redis Lua scripts (`EVAL`). Running live PostgreSQL 16 and Redis 7 service containers in CI guarantees zero environment drift between test runs and production deployments."

5. **Q: What is the difference between `/health` and `/metrics`, and why should they be separate?**
   - **Answer**: "`/health` is a high-frequency liveness/readiness probe used by container orchestrators (like Kubernetes or Docker Compose) to determine container lifecycle actions (routing traffic or restarting a failing pod). It must be fast, returning a simple 200/503 status. `/metrics` is a pull-based telemetry endpoint queried by monitoring systems (Prometheus) at lower frequencies (e.g. every 15–30s) to collect statistical time-series data. Separating them ensures monitoring scraping overhead never interferes with container readiness checks."

---

# Milestone 9: Empirical Load Testing, Production Deployment, & Complete System Defense

### Plain-Language Explanation
Milestone 9 brings the entire Webhook Relay project to completion, packaging it as a production-grade, interview-defensible distributed system:
- **Empirical Benchmarking (`scripts/load_test.py` & `docs/LOAD_TESTS.md`)**: Replaces guesswork with measured empirical performance metrics. Evaluates ingestion throughput (146 req/s), percentile latencies ($p_{50}=108\text{ms}, p_{95}=259\text{ms}, p_{99}=338\text{ms}$), idempotent deduplication latency ($p_{50}=48\text{ms}$), and PostgreSQL `SKIP LOCKED` claim speed ($801\text{ rows/s}$ across 1,000 queued deliveries).
- **Automated Interactive Demo (`scripts/demo.py`)**: An end-to-end demonstration script that walks through the entire system lifecycle: tenant registration, machine-to-machine API keys, endpoint registration, atomic fan-out, downstream failure injection, exponential retry backoff with jitter, circuit breaker fast failure, dead-letter queue inspection, self-serve replay, and Prometheus metrics scraping.
- **Production Architecture & Deployment Strategy**: Complete Docker Compose stack with healthcheck dependencies, non-root security, and a detailed VPS sizing guide ($\sim \$4 - \$6 / \text{month}$) with clear horizontal scaling migration paths to Kubernetes.

### Key Design Choices & Trade-offs
1. **PostgreSQL Queue (`SKIP LOCKED`) vs Distributed Message Broker (Kafka/RabbitMQ):**
   - Eliminates the Dual-Write Problem: Ingesting an event and fanning out delivery rows happens in a single atomic ACID transaction. If an external queue were used, saving the event in DB and publishing to Kafka requires two separate distributed systems without 2PC (Two-Phase Commit).
   - Simplicity and Defensibility: Avoids the operational overhead of running Zookeeper/KRaft, managing topic partition rebalancing, or handling broker crashes for an MVP.
2. **Empirical Benchmarks vs Theoretical Numbers:**
   - Adheres strictly to the Honesty Rule: All resume performance claims derive from actual running code against live PostgreSQL 16 and Redis 7 containers.
3. **Decoupled Outbound Network Dispatch:**
   - Outbound HTTP requests are executed outside database transactions over `httpx.AsyncClient` bounded by an `asyncio.Semaphore`. Slow downstream receivers never hold database connections or row locks open.

### 5 Likely Interview Questions & Defenses

1. **Q: Why did you use PostgreSQL with `SELECT ... FOR UPDATE SKIP LOCKED` as your task queue instead of Kafka or RabbitMQ?**
   - **Answer**: 
     "I chose PostgreSQL with `FOR UPDATE SKIP LOCKED` primarily to prevent the **Dual-Write Problem**. In our architecture, when a tenant calls `POST /events`, we must persist the event for idempotency and create delivery records for all matching endpoints. With PostgreSQL, this is a single local ACID transaction: either both the event and deliveries are saved, or neither is.
     
     If we had used Kafka or RabbitMQ, we would have to write to PostgreSQL and then publish to Kafka. If the application crashes between those two network calls, the event is saved in the database but never delivered, or delivered but missing from the database. Solving this requires the Outbox Pattern with Change Data Capture (CDC via Debezium), which introduces massive operational complexity. For an MVP processing hundreds of deliveries per second, PostgreSQL `SKIP LOCKED` completely eliminates row contention across concurrent workers and scales beyond 800 claims/sec with zero extra infrastructure."

2. **Q: How would you scale this service from 150 requests/sec to 10,000 requests/sec?**
   - **Answer**: 
     "Scaling to 10,000 req/s requires addressing our three primary bottlenecks:
     1) **Ingestion Write Contention**: Switch from direct synchronous PostgreSQL commits to an asynchronous ingestion pipeline. The API can push events to an append-only log (Apache Kafka or AWS SQS) or set PostgreSQL `synchronous_commit = off`, increasing ingestion throughput by 3-5x by batching WAL flushes.
     2) **Database Partitioning**: The `delivery_attempts` table is append-only and grows rapidly. We would implement declarative range partitioning by month (`PARTITION BY RANGE (started_at)`), and drop older partition tables instantly without running slow `DELETE` queries that cause table bloat.
     3) **Worker Concurrency**: Scale out worker pods horizontally across a Kubernetes cluster. Because workers use `FOR UPDATE SKIP LOCKED`, they automatically partition the delivery queue across pods without worker coordination."

3. **Q: What is the dual-write problem, and how does your architecture prevent it during event ingestion?**
   - **Answer**: 
     "The dual-write problem occurs when an application must update two independent state stores (e.g. write an event to a relational database and publish a message to a broker like Kafka or RabbitMQ) without a distributed transaction coordinator. If the first write succeeds and the second fails (network glitch, pod OOM kill), the two systems become permanently inconsistent.
     
     Our architecture prevents this by keeping PostgreSQL as the **single source of truth**. Both the event record (for deduplication) and the fan-out delivery records (the delivery queue) are committed within the exact same database transaction. Redis is only used for ephemeral rate-limiting and circuit breakers; if Redis crashes, we fail open and rely entirely on PostgreSQL."

4. **Q: What were the empirical results of your load tests, and what was the main performance bottleneck?**
   - **Answer**: 
     "In our empirical benchmarks running against live PostgreSQL 16 and Redis 7 containers:
     - Ingestion throughput achieved **146 requests/second** under concurrency of 20, with a median ($p_{50}$) latency of **108ms** and $p_{95}$ of **259ms**.
     - Duplicate idempotency lookup achieved a $p_{50}$ latency of **48ms** using the composite index `(account_id, idempotency_key)`.
     - Worker claiming achieved **801.5 rows claimed/second** across 1,000 queued deliveries.
     
     The primary bottleneck was the **PostgreSQL Write-Ahead Log (WAL) synchronous commit** on disk for every ingestion transaction. In contrast, the Redis rate limiter check using an atomic Lua script took less than 0.4ms per request (<4% of total latency)."

5. **Q: Walk me through your demo script: how do you demonstrate a circuit breaker trip and recovery?**
   - **Answer**: 
     "Our automated demo script (`scripts/demo.py`) covers the complete lifecycle:
     1) Ingests an event and demonstrates immediate delivery to the mock receiver with HMAC-SHA256 signature verification.
     2) Calls the mock receiver's `/toggle-outage` endpoint to simulate a customer server outage (HTTP 503).
     3) Sends 5 failing events, which trips the Redis circuit breaker from `CLOSED` to `OPEN`.
     4) Demonstrates that the next delivery is skipped at worker dispatch time with `is_circuit_open=True`, without making any network call and without burning retry attempt budgets.
     5) Demonstrates transition to the dead-letter queue (`status = 'dead'`).
     6) Restores mock receiver health via `/toggle-outage`, calls `POST /deliveries/{id}/replay` to re-arm the delivery, and verifies it transitions back to `pending` and delivers successfully (HTTP 200)."





