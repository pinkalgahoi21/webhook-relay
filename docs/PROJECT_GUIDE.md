# Complete project guide

This guide explains the current implementation. Read the [README](../README.md) for the quickstart, the [file reference](FILE_REFERENCE.md) when navigating source code, and the [API guide](API.md) when integrating another application.

## 1. What the project is for

A webhook is an HTTP request sent when something happens: an order is created, a payment succeeds, or a customer changes details. Sending webhooks directly inside a business application's request handler couples that application to every receiver's latency and availability.

Webhook Relay separates accepting an event from delivering it. A producer submits an event to this service. The service saves it and the required delivery work in PostgreSQL, then returns promptly. A background worker sends the outgoing requests. Temporary failures lead to retries; persistent failures remain visible for investigation and manual replay.

Each account is a tenant with its own API keys, endpoint registrations, events, and delivery history. The dashboard lets that account operate its delivery pipeline without database access. This is a webhook dispatcher, not an arbitrary TCP relay, incoming public webhook inbox, message transformation engine, or general-purpose workflow scheduler.

### Example

A shop registers two endpoints: one subscribed to `order.created`, another with an empty subscription list. It submits one `order.created` event with a JSON payload. One `events` row and two `deliveries` rows are committed together. Both receivers receive signed copies of the payload. If one is unavailable, the other can succeed independently while the failed delivery retries.

A later event of type `payment.succeeded` reaches only the endpoint with an empty subscription list. Subscriptions are exact string matches. An empty list means all events; `*` is not a special wildcard subscription in the matching code.

## 2. Architecture

```mermaid
flowchart TD
  Producer[Producer application] -->|API key + idempotency key| Proxy[Same-origin proxy]
  Browser[React dashboard] -->|JWT| Proxy
  Proxy --> API[FastAPI API]
  API -->|Event + delivery transaction| PG[(PostgreSQL)]
  API -->|Rate limits and OTP| Redis[(Redis)]
  Worker[Async delivery worker] -->|Claim and record outcomes| PG
  Worker -->|Shared circuit breaker| Redis
  Worker -->|Signed HTTP POST| Receiver[Customer receiver]
  SMTP[SMTP provider] <-->|Verification email| API
```

The proxy is Nginx in the local Docker stack. In production, Caddy terminates HTTPS and routes `/api/*` directly to FastAPI while routing dashboard pages to Nginx. During frontend development, Vite acts as the browser's same-origin API proxy.

### The six local services

- **PostgreSQL 16** is the durable source of truth and delivery queue. Events are not queued only in process memory or Redis.
- **Redis 7** holds fixed-window counters, circuit-breaker keys, and short-lived signup codes. AOF is enabled in the base stack.
- **API** runs FastAPI under Uvicorn. Its Compose startup command applies Alembic migrations before starting HTTP service.
- **Worker** runs `python -m app.worker`, independently of the API process. It polls PostgreSQL and dispatches HTTP requests concurrently.
- **Mock receiver** is a local test destination with configurable failures and an in-memory record of received webhooks. It is excluded from the normal production startup.
- **Frontend** serves compiled React assets using Nginx and forwards browser API requests.

Production adds **Caddy** and persistent certificate/configuration volumes. Base and production Compose files must be merged; the production file is not a standalone complete stack.

### Why a database queue

An external queue would require coordination between saving an event and publishing its delivery work. This implementation creates both in the same PostgreSQL transaction, avoiding a database-to-broker dual write. Workers use row locks rather than consuming broker messages. The tradeoff is that queue traffic, business data, indexes, and audit writes share the database and must be monitored as volume grows.

## 3. Data model

The application has six domain tables and Alembic's migration-version table.

### Accounts

`accounts` stores a UUID, normalized lowercase email, Argon2id password hash, and creation timestamp. The email is unique. An account is the ownership boundary for the other resources. The current system does not model organizations with multiple members, invitations, role-based access control, or billing plans.

### API keys

`api_keys` stores the owning account, display name, short display prefix, SHA-256 hash, creation timestamp, and optional revocation timestamp. The full raw key is returned only by key creation. Revocation marks a row with `revoked_at`; it does not erase its history or the events already accepted using it.

### Endpoints

`endpoints` stores the account, destination URL, Fernet-encrypted signing secret, subscription array, `active`/`disabled` status, and timestamps. It also retains legacy failure/pause columns. The endpoint read API overlays those columns with the **live Redis breaker state**; workers do not update the legacy database breaker fields.

An endpoint secret is encrypted because the worker must recover its plaintext to sign requests. API keys can be one-way hashed because authentication only needs to compare a supplied key's hash.

### Events

`events` stores an account UUID, event type, JSONB payload, idempotency key, and creation timestamp. The composite uniqueness constraint on `(account_id, idempotency_key)` makes idempotency tenant-wide, including across different API keys belonging to the same account.

### Deliveries

`deliveries` joins an event to a destination endpoint within the same tenant (`account_id`). It stores status (`pending`, `in_flight`, `succeeded`, `dead`), non-negative attempt count, nullable `claim_token`, next scheduled attempt, optional lease expiry, last error, and creation/update timestamps. Revision `b7e4c19a2d80` enforces `UNIQUE(event_id, endpoint_id)`, composite foreign keys `(event_id, account_id)` and `(endpoint_id, account_id)` preventing cross-tenant pairing, status/counter checks, and `(status, claim_token, lease_until)` state consistency at the PostgreSQL layer (while preserving legacy nullable `claim_token` on pre-`f11d90a85b73` `in_flight` rows). Composite indexes support queries by pending status/due time and by in-flight status/lease expiry.

### Delivery attempts

`delivery_attempts` stores the delivery UUID, positive attempt number (`>= 1`), start timestamp, non-negative duration in milliseconds, optional bounded HTTP status (`100`–`599`), and error preview. The successful response body is not stored as an application event. Audit rows remain when a delivery is replayed, so attempt numbers can repeat after replay; history is sorted by start time and attempt number.

Foreign-key cascades remove dependent deliveries/audits when their parent data is deleted. Deleting an endpoint is therefore a destructive operation, not an alternative to temporarily disabling it.

## 4. Account and credential flows

### Signup and email verification

1. The signup form validates email and a password of at least eight characters.
2. `POST /auth/request-otp` checks for an existing account and applies a Redis-backed send limit: three requests per email per fixed ten-minute window.
3. A random six-digit code is stored in Redis for ten minutes.
4. The email service sends it through SMTP. Port 465 uses implicit TLS; other ports can use STARTTLS according to settings.
5. In development/test modes, the response may contain `dev_otp` and missing SMTP can be simulated. Production does not expose or log a simulated code and returns 503 if verification storage or email delivery is unavailable.
6. `POST /auth/verify-otp` allows five verification requests per email per fixed ten-minute window, compares the code, hashes the password, commits the account, then removes the code where possible.
7. The dashboard logs in after account creation.

`POST /auth/signup` remains a development/test shortcut for scripts and tests. Production rejects that shortcut so callers cannot skip verification. Signup rate limits are currently scoped by email, not a global per-IP anti-abuse system.

### Dashboard login

`POST /auth/login` finds the normalized email and verifies the Argon2id hash. A dummy hash comparison is used when an account is absent. Invalid credentials receive the same 401 response. A successful login returns an HS256 JWT with the account UUID as `sub`, issuance time, and expiry (24 hours by default).

JWT-protected requests verify the signature and expiry and look up the account in PostgreSQL. Deleting an account invalidates subsequent lookups. There is no refresh-token rotation or separate per-session server-side revocation list.

### Ingestion API keys

A logged-in account creates a key through `POST /api-keys`. The raw value starts with `whr_live_`; the database stores only its hash and prefix. For event submission, `X-API-Key` is accepted, as is `Authorization: Bearer whr_live_...`. Ingestion keys do not replace the dashboard JWT for management endpoints.

The server validates the key and checks revocation before using its record UUID as a rate-limit bucket. Raw keys are not used in Redis bucket names.

### Tenant isolation

Management queries are constrained to the authenticated account. Delivery queries join through the event to enforce event ownership. A foreign resource UUID normally returns 404, so another tenant cannot use 403/404 differences to enumerate ownership. Client-side route guards help navigation; authorization is enforced by the API independently.

## 5. Event ingestion, step by step

```mermaid
sequenceDiagram
  participant P as Producer
  participant A as API
  participant R as Redis
  participant D as PostgreSQL
  P->>A: POST /events + API key + Idempotency-Key
  A->>D: Verify active API key/account
  A->>R: Increment atomic fixed-window counter
  A->>D: Look up account + idempotency key
  alt Existing identical type and payload
    A-->>P: 200 existing event
  else New event
    A->>D: Insert event + all matching delivery rows
    D-->>A: Commit
    A-->>P: 202 accepted event
  end
```

The router validates a nonempty trimmed idempotency key of at most 255 characters. An event type must be printable ASCII without whitespace, between one and 255 characters. The payload is a JSON object. Its compact JSON representation must fit the configured payload-byte limit (256 KiB by default); this application-level check happens after request parsing.

The service finds the account's active endpoints and matches their subscriptions. It writes the new event and every matching delivery in one transaction. A request matching no endpoints still creates an event successfully, with no delivery rows. Registering a new endpoint later does not retroactively fan out existing events.

For a duplicate key, the existing event is returned only when type and payload are equal under type-aware recursive JSON equality (`json_values_equal`: JSON `true`/`false` are strictly distinct from `1`/`0`, RFC 8259 / PostgreSQL JSONB numeric equivalence makes `1 == 1.0`, object key order is ignored, array element order is significant, and missing keys differ from explicit `null`); a different type or payload receives 409. Concurrent duplicate inserts are resolved using the unique constraint: the losing transaction rolls back, loads the winning row, and applies the same equality rule. Idempotency records have no automatic expiry in the current implementation.

HTTP 202 means durable acceptance of work, not that a receiver has already received it. Network delivery happens later in another process.

## 6. Delivery engine

### Claiming work

The worker selects due `pending` deliveries and expired `in_flight` deliveries, restricted to active endpoints. It uses `FOR UPDATE SKIP LOCKED` so another worker can skip rows already being claimed. Rows are ordered by due time. Each claim changes status to `in_flight`, increments `attempt_count`, assigns a fresh internal claim UUID, and sets `lease_until`.

```mermaid
stateDiagram-v2
  [*] --> pending: Event + deliveries committed
  pending --> in_flight: Worker claim (SKIP LOCKED + new claim_token)
  in_flight --> in_flight: Lease expired and reclaimed (new claim_token)
  in_flight --> pending: Failed with retries left (jittered backoff)
  in_flight --> pending: Open circuit breaker deferral (budget reverted)
  in_flight --> succeeded: HTTP 2xx recorded with live token
  in_flight --> dead: Final retry exhausted
  dead --> pending: Manual replay (attempt_count=0, token cleared)
```

Related event/endpoint data is copied into `ClaimedDelivery` objects. The claim transaction commits before outgoing HTTP requests start. The worker does not retain those row locks while waiting for a receiver.

The main loop computes a lease long enough for a batch's concurrency waves: at least the base lease and a rounded-up `ceil(batch_size / concurrency) * (delivery_timeout + persist_timeout) + 30` seconds. With defaults this is 105 seconds. The local monotonic lease budget starts before the database clock sample, so claim and queue waits consume it. A process crash leaves claimed rows recoverable after their leases expire.

### Dispatch

An asyncio semaphore limits concurrent attempts (ten by default). Each dispatch uses a scoped HTTP client in a reusable, cancellable child process. For each claim, the worker:

1. Checks the endpoint's distributed Redis circuit breaker.
2. Revalidates the destination URL and DNS/IP policy.
3. Decrypts its signing secret.
4. Serializes the event payload as compact JSON and signs the exact string.
5. POSTs that payload, with webhook metadata headers.
6. Treats any 2xx response as success; other statuses or exceptions are failures.
7. Updates breaker state and records the result in a short database transaction.

The worker uses a custom transport that resolves and validates addresses at socket creation, then connects to an approved numeric IP while HTTP Core retains the original hostname for TLS verification/SNI. Environment proxy settings are disabled for this client. Redirect following is not enabled.

A dispatch deadline covers preflight, Redis, DNS, HTTP, response decoding and client cleanup. The supervisor reserves a separate persistence budget, and stops stuck child operations. A streamed response preview is capped at the smaller of the configured response-byte limit and 4096 bytes. The database stores only a short error preview for non-2xx responses, not an unrestricted receiver response.

### Signatures and metadata

The worker sends the payload JSON with authenticated delivery and event UUIDs and event type. It signs a version-prefixed sequence of ASCII metadata lines followed by the same bytes passed to HTTPX. A receiver verifies freshness and HMAC before using those fields, then records the delivery ID atomically with its business effect. See the [v2 protocol and migration guide](SIGNATURE_PROTOCOL.md).

### Recording outcomes and recovering crashes

```mermaid
sequenceDiagram
  participant W as Worker supervisor
  participant C as AnyIO subprocess
  participant PG as PostgreSQL
  participant R as Subscriber
  W->>C: Claim up to batch_size (5s persist budget)
  C->>PG: SELECT FOR UPDATE SKIP LOCKED + claim_token + lease_until
  PG-->>C: Claimed rows
  C-->>W: ClaimedDelivery list
  W->>C: Dispatch (deadline = min(dispatch_timeout, lease - 5s))
  C->>R: Connect-time DNS/IP check + TLS + HMAC v2 POST
  R-->>C: HTTP status / timeout / transport error
  C-->>W: DeliveryResult (4 KiB max error preview)
  W->>C: Persist outcome (remaining lease budget)
  C->>PG: Lock row, verify token + attempt_count + now() < lease_until
  PG-->>W: Updated status + attempt audit row
```

The result writer locks the row and accepts an outcome only for the matching claim UUID and attempt number while the lease is live according to PostgreSQL. A valid outcome clears the token. Replay also clears it. A stale HTTP result may add history, but cannot change the current delivery state. These checks do not eliminate duplicate network sends; at-least-once receivers must still deduplicate.

```mermaid
sequenceDiagram
  participant W1 as Original Worker (slow)
  participant PG as PostgreSQL
  participant Op as Operator Replay
  participant W2 as New Worker
  W1->>PG: Claim attempt=1, token=T1
  Note over W1: Delayed past lease / exhaustion
  Op->>PG: Replay dead delivery (attempt=0, token=NULL)
  W2->>PG: Claim attempt=1, token=T2
  W1->>PG: Persist late HTTP result with token=T1
  Note over PG: Lock checks claim_token (T1 != T2)
  PG-->>W1: Stale state rejected (audit row appended)
  W2->>PG: Persist outcome with token=T2 (accepted)
```

```mermaid
sequenceDiagram
  participant W as Delivery Worker
  participant S as Subscriber Endpoint
  participant DB as Subscriber DB Inbox
  W->>S: POST /webhook (X-Webhook-Id=D1, v2 HMAC)
  S->>DB: BEGIN -> INSERT inbox(D1) + APPLY effect -> COMMIT
  Note over W,S: Response lost or worker dies before 204 ACK
  W->>S: Retry POST /webhook (same X-Webhook-Id=D1)
  S->>DB: INSERT inbox(D1) ON CONFLICT DO NOTHING
  Note over DB: 0 rows inserted -> skip effect
  S-->>W: Return 204 No Content (no duplicate effect)
```

A success changes the row to `succeeded`. A failed attempt with retry budget remaining returns it to `pending`, with a scheduled next attempt. An exhausted delivery becomes `dead`. Sibling tasks are collected independently so an unavailable result write does not cancel other deliveries. Unrecorded work is recovered by its lease.

### Retry policy

The default retry limit is five attempts. The delay after a failed attempt is sampled uniformly from:

```text
0 .. min(RETRY_MAX_DELAY, RETRY_BASE_DELAY * 2^(attempt - 1))
```

Defaults give upper bounds of 10, 20, 40, and 80 seconds before the next attempts; actual delays include full jitter. The cap is 3600 seconds. The schedule uses the attempt's recorded start time. Non-2xx responses are handled uniformly; there is no implemented permanent-4xx classification or receiver `Retry-After` scheduling policy.

### Circuit breaker

Redis uses `cb:fail:<endpoint>`, `cb:open:<endpoint>`, and `cb:probe:<endpoint>` keys. Lua scripts make guard and failure transitions atomic across workers.

- Closed endpoints allow normal requests.
- Five consecutive failures open the breaker for 60 seconds by default.
- When the open sentinel expires but failures remain above threshold, a single half-open probe is allowed through a Redis `SET NX EX` lock (30-second probe lifetime by default).
- Probe success clears breaker keys. Probe failure reopens the circuit.

A breaker-skipped delivery does not consume a real retry attempt: the claim increment is reverted, the row is deferred, and no HTTP audit attempt is written. Deferral waits an open interval plus jitter, avoiding a synchronized burst after recovery. The legacy `BREAKER_HALF_OPEN_MAX` setting is not a configurable multi-probe implementation; the current guard allows a single probe.

### Disable, delete, and replay

Disabling an endpoint stops new fan-out and prevents its queued rows from being claimed. Existing claims may still complete because dispatch uses metadata copied at claim time. Re-enabling resumes due queued work. Deleting an endpoint cascades its delivery data.

`POST /deliveries/{id}/replay` accepts only a tenant-owned `dead` delivery. It locks the row, resets its counter to zero, clears its lease/error, and schedules it immediately. Previous audit rows are retained. This does not reingest the event or create a new delivery UUID.

## 7. Dashboard

The browser starts in `main.tsx`, creates providers in `App.tsx`, and renders React Router pages. `ProtectedRoute` redirects users without a client token to login. The API remains responsible for verifying the actual credential.

`AuthContext` holds the token/email, stores them in sessionStorage, logs in after signup, and clears TanStack Query's cache when authentication changes. Clearing that cache prevents a later account from seeing previously cached tenant data. The central API client attaches JWTs where needed, keeps ingestion API-key requests separate, normalizes FastAPI errors, handles 401 session expiry, and reads rate-limit retry headers.

`ThemeContext` persists a light/dark preference in localStorage and toggles the document's `dark` class. The credential is not stored in localStorage. SessionStorage is still accessible to JavaScript, so preventing XSS remains important.

### Pages and data

- **Overview** reads aggregate delivery counts, recent events, endpoint/Redis breaker state, and health. It refreshes delivery and endpoint data every five seconds, events every ten seconds, and health every fifteen seconds. Its distribution bar uses real counts rather than simulated history.
- **Endpoints** creates/edits destinations, changes status, deletes entries, shows breaker information, and displays signing guidance.
- **API keys** lists display prefixes, creates keys, shows their one-time raw values, and revokes them.
- **Events** supports type filtering and offset pagination. Selecting an event loads its detail and deliveries filtered by that event UUID.
- **Deliveries** polls, filters by status, paginates, loads attempts, and replays exhausted work.
- **Send test event** holds a pasted API key in component state, validates payload JSON/size, and submits with an idempotency key.
- **Settings** shows account, theme controls, and API/database/Redis health.
- **Signup/login** perform the verification and session workflows described above.

Backend list APIs return arrays with limit/offset rather than page totals. The overview uses a separate aggregate summary so counts do not stop at the list's 100-row maximum. The event drawer currently requests at most 100 matching deliveries. The UI has no historical time-series reporting service.

### Routing and the proxy boundary

Browser API requests default to `/api`. In development, Vite strips the prefix and forwards to the API; in Docker, Nginx does the same. In production, Caddy strips it before forwarding directly. The FastAPI router definitions therefore remain `/events`, `/endpoints`, etc.; production `root_path=/api` supplies the deployment prefix for generated API documentation.

Dashboard `/api-keys` must not match Vite's API prefix. API reference routes `/docs`, `/redoc`, and `/openapi.json` also reach the API. Standalone `vite preview` is not the configured development API proxy. The backend does not enable cross-origin CORS by default; preserve the same-origin proxy when hosting separately.

## 8. Configuration

`app/config.py` creates a Pydantic Settings instance when imported. Process environment variables take precedence over `.env` in the current working directory. Extra `.env` keys are ignored so root Compose settings can coexist with application settings.

Root `.env.example` is the shared template. The frontend has its own template because Vite uses different names/build-time rules. Real `.env` files are ignored and must not be committed.

### Storage and identity

- `DATABASE_URL`: required by the Python application; use `postgresql+psycopg://...`.
- `REDIS_URL`: defaults to localhost Redis database zero.
- `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`: Compose's PostgreSQL setup, defaulting to `relay`, a development password, and `relay`.
- `DOCKER_DATABASE_URL`, `DOCKER_REDIS_URL`: optional overrides for Compose-internal URLs. Container hostnames normally use `postgres` and `redis`; host tools use localhost.
- `JWT_SECRET`, `JWT_ALGORITHM`, `JWT_EXPIRE_MINUTES`: signing configuration; defaults are HS256 and 1440 minutes. Production rejects known development secrets and secrets shorter than 32 characters.
- `FERNET_KEY`: URL-safe base64 encoding of 32 bytes. Production validates its form and rejects known development keys. Back it up separately from database dumps and preserve it across redeployments.
- `APP_ENV`: development/test permit explicit development behaviors; production/prod enable stricter validation.
- `ALLOW_LOCAL_RECEIVER`: false by the Settings default, enabled by local Compose. Production rejects it when true. It broadly permits private/local test destinations, not only the named mock container.

### Worker and queue settings

- `WORKER_POLL_INTERVAL=2.0`, `WORKER_BATCH_SIZE=50`, `WORKER_CONCURRENCY=10`.
- `WORKER_LEASE_SECONDS=60`, `WORKER_DELIVERY_TIMEOUT=10.0`.
- `WORKER_MAX_RESPONSE_BYTES=1048576`; the retained streaming preview has the additional 4096-byte ceiling.
- `WORKER_METRICS_PORT=9100`; zero disables the separate metrics listener.
- `RETRY_MAX_ATTEMPTS=5`, `RETRY_BASE_DELAY=10.0`, `RETRY_MAX_DELAY=3600.0`.
- `MAX_EVENT_PAYLOAD_BYTES=262144`.
- `RATE_LIMIT_REQUESTS=100`, `RATE_LIMIT_WINDOW_SECONDS=60`, scoped to the verified ingestion key record.
- `BREAKER_FAILURE_THRESHOLD=5`, `BREAKER_OPEN_SECONDS=60`.
- `BREAKER_HALF_OPEN_MAX=1` and `ATTEMPTS_RETENTION_DAYS=30` are legacy/reserved settings; no multi-probe tuning or scheduled audit-pruning job currently consumes them.

**Compose detail:** listing a setting in `.env` does not automatically insert it into a container. The base Compose file forwards an explicit subset. To tune another application setting, add an `environment` entry for the correct service in a focused override. The demo override illustrates this for retry delays. Host Python processes can receive the settings directly through environment variables or their working-directory `.env`.

### Email, images, and browser settings

- `SMTP_HOST`, `SMTP_PORT=587`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_TLS=true`: SMTP delivery.
- `DOMAIN`: Caddy's production public hostname. Only the production override requires it.
- `API_IMAGE`, `WORKER_IMAGE`, `FRONTEND_IMAGE`, `MOCK_RECEIVER_IMAGE`: Compose image-name overrides. API and worker use the same Dockerfile; registry publishing can point both to the same backend image.
- `VITE_API_URL=/api`: browser API base, compiled into frontend builds. Docker excludes local `.env` files so the safe relative default is used.
- `BACKEND_PROXY_URL=http://localhost:8000`: Vite's development proxy target, not a runtime Nginx variable.
- `PLAYWRIGHT_BASE_URL`: an existing frontend URL; when present Playwright does not start Vite.
- `PLAYWRIGHT_CHANNEL`: optional installed browser channel such as `chrome`.
- `TEST_DATABASE_URL`: database used by pytest fixtures. Application `DATABASE_URL` should point to the same isolated test database when running integration tests.

## 9. Observability and operations

### Health

The API `/health` checks PostgreSQL and Redis. An unreachable database returns 503 with a sanitized detail. Redis failure is reported as `redis: degraded` while an otherwise healthy database still yields HTTP 200 and top-level `status: ok`, matching the ingestion fail-open policy. Monitor the Redis field separately; HTTP 200 alone does not mean OTP signup is operational.

The frontend `/health` checks Nginx, not dependencies. Worker health in Compose checks database connectivity; it is not a proof that the worker is currently making progress. Monitor queue age, attempt activity, container restarts, and logs as well.

### Metrics

The API exports `events_ingested_total` and a database-derived `delivery_queue_depth` at `/metrics`. Worker HTTP counters/histograms are maintained in the worker process and exposed on its separate metrics listener. An API registry does not include counters held only in another process. Event-type labels are bounded to the first 100 types plus an overflow label to limit memory/cardinality growth.

Nginx blocks its `/api/metrics` proxy path with HTTP `403`, and `webhook-relay/Caddyfile` wraps `@metrics` (`/metrics`, `/metrics/*`, `/api/metrics`, `/api/metrics/*`) inside a mutually exclusive `handle @metrics` block ahead of `handle_path /api/*` and the SPA fallback so public metrics requests always receive `403`. Internal container requests to `http://api:8000/metrics` and production host-loopback worker `:9100/metrics` ports remain accessible for collection. The project does not include a Prometheus/Grafana deployment or alert rules.

### Backup restoration and duplicate delivery

```mermaid
sequenceDiagram
  participant Live as Original Relay DB
  participant Snap as Backup Dump
  participant Rec as External Receiver
  participant Clone as Restored DB
  Live->>Snap: pg_dump while delivery D1 is pending
  Live->>Rec: Live worker delivers D1 (effect applied=1)
  Snap->>Clone: pg_restore rolls DB back to D1=pending
  Clone->>Rec: Resumed worker sends D1 again
  Rec->>Rec: Unique inbox on X-Webhook-Id deduplicates (effect applied=0)
```

Restoring a PostgreSQL snapshot rewinds the relay's own knowledge of deliveries completed after the backup timestamp, so subscribers must keep transactional idempotency keys across the RPO window. See [Backup & Restoration Guide](BACKUP_RESTORE.md).

### Logging

API structlog events include timestamps and levels; configured processors redact known sensitive keys recursively. Worker and Uvicorn logs also use standard logging. Do not assume every line is JSON or that arbitrary secrets embedded in free-form strings will be automatically redacted. Development OTP simulation intentionally reveals disposable codes and must remain development-only.

### Persistence and upgrades

Named PostgreSQL/Redis volumes outlive containers. Running `docker compose down -v` deletes persisted service data and is not an ordinary restart command. Changing a Compose project name creates/selects different volumes, which can look like data loss when the original volumes still exist.

Apply migrations with the versioned Alembic chain. Do not remove old migration files or rewrite applied revisions just because a database has already been initialized. Back up both database contents and the matching Fernet key before an upgrade. Detailed restore commands are in [deployment](../DEPLOYMENT.md).

## 10. Current limits and honest guarantees

- Exactly-once delivery and global/per-endpoint ordering are not provided. Concurrent workers, retries, and crashes can produce duplicates or reordering.
- Automatic retries are bounded. `dead` deliveries require operator intervention; a durable row does not ensure a receiver will eventually recover.
- Redis fail-open behavior temporarily reduces rate-limit/breaker protection. Signup verification cannot operate without Redis.
- Disabling an endpoint affects future claims, not every already-dispatched request.
- No automated retention scheduler currently prunes events, deliveries, or attempts. Plan database growth and retention deliberately.
- No roles/invitations, password-reset flow, refresh-token workflow, key rotation migration, or historical analytics service is implemented.
- The transport adapter uses pinned HTTPX/HTTP Core internals; dependency upgrades must re-run transport tests and real delivery verification.
- The local mock receiver's history/configuration lives in memory and disappears on restart.
- Load-test scripts write synthetic data, may change mock/breaker state, and are for a disposable development stack. Historical throughput figures are not capacity guarantees.
- Passing tests and local Docker checks does not provision a domain, real SMTP, backups, or public TLS. Those are separate production setup steps.

## 11. Where to read next

For a first code walkthrough, read `app/main.py`, one router such as `app/routers/events.py`, `app/services/ingestion.py`, the event/delivery models, `app/worker.py`, then `app/services/delivery.py`. This follows the path from an accepted request to an outgoing network request.

For the UI, read `src/main.tsx`, `src/App.tsx`, `AuthContext`, `api/client.ts`, `AppLayout`, and `OverviewPage`. Then follow a page's query or mutation into its corresponding API router.

Use [FILE_REFERENCE.md](FILE_REFERENCE.md) to identify each remaining file and [DEVELOPMENT.md](DEVELOPMENT.md) to reproduce the checks rather than relying on historical notes.

## Resource limits at the API and subscriber boundaries

Before FastAPI parses a write request, the admission middleware checks framing and encoding, nonblockingly reserves capacity, and counts the incoming bytes against the route limit. Login is rate-limited by trusted client IP and normalized email. A separate per-process guard surrounds Argon2 itself. The worker accepts 2xx from headers, skips encoded diagnostic bodies, and reads at most 4 KiB into the raw error preview.
