# File-by-file reference

Paths are relative to the repository root. This is the inventory of maintained source/configuration/documentation, not installed packages, runtime state, or generated build files. Read the [project guide](PROJECT_GUIDE.md) for how these parts interact.

## Repository map and reading order

```text
.github/workflows/   CI
webhook-relay/       app/, migrations/, tests/, examples/, mock_receiver/, scripts/, docs/
frontend/            src/, e2e/, build and server configuration
benchmarks/          optional engineering tools and private fixture definitions
scripts/             release build helpers
docs/                technical references and performance figures in assets/
repository root      README, DEPLOYMENT, Compose variants and environment template
```

Start with README.md, then PROJECT_GUIDE.md. Follow one event from app/main.py through routers/events.py, services/ingestion.py, services/delivery.py and worker.py. Read frontend/src/App.tsx for the dashboard routes. Use DEVELOPMENT.md for tests and DEPLOYMENT.md for rollout. Normal development uses the active source, migrations, manifests and test suites. Private historical results are only needed when auditing or reproducing a prior experiment. See [benchmark inputs](../benchmarks/README.md).

The latest migration, `b7e4c19a2d80_enforce_f07_integrity_constraints.py`, enforces database integrity. Preserve it with its predecessors. The backend tests `test_f07_constraints.py`, `test_f14_idempotency.py` and `test_proxy_config.py` cover schema constraints, typed producer replay and proxy configuration. `app/admission.py` applies request admission before route processing. Local .env files configure a particular installation. Generated dist, bytecode and TypeScript metadata can be rebuilt. The local virtual environment may depend directly on the interpreter under .cache/python.

## Root and delivery configuration

- `README.md` — entry point, supported root-level startup commands, local addresses, feature boundaries, and documentation navigation.
- `DEPLOYMENT.md` — public deployment, production configuration, registry publishing, verification, backup, restore, and upgrade procedures.
- `.env.example` — shared non-secret example for Compose and host Python development. Copy to a private `.env` for a new installation; never replace the encryption key of existing data accidentally.
- `.gitignore` — excludes secrets, installed dependencies, caches, generated assets, benchmark artifacts, and TypeScript incremental metadata from version control.
- `.github/workflows/ci.yml` — active GitHub Actions pipeline: real-PostgreSQL backend tests/migrations, frontend tests/build, both Docker image builds, and production Compose syntax validation.
- `docker-compose.yml` — complete six-service local stack, image/build contexts, environment forwarding, service ordering, health checks, localhost database/cache ports, and named data volumes.
- `docker-compose.prod.yml` — focused production override: Caddy, public HTTP/HTTPS, internal-only frontend/database/cache, loopback API/worker metrics ports, strict app mode, mandatory secrets, restart policies, and mock-receiver exclusion.
- `docker-compose.local.yml` — optional local-only override that simulates SMTP and explicitly enables development/local-receiver behavior. It also makes the local review stack reproducible without an ignored scratch configuration.
- `docker-compose.demo.yml` — local-only override with short worker retry delays for the interactive demonstration. Merge with the base stack; never with production.
- `scripts/build-and-push.sh` — Bash helper that builds the backend/frontend images, checks shell failures, and publishes them to a supplied registry namespace/tag. Run from the repository root.
- `scripts/build-and-push.ps1` — PowerShell equivalent with explicit Docker exit-code checks. Its output explains that the worker can use the published backend image.

## Documentation

- `docs/PROJECT_GUIDE.md` — detailed explanation of purpose, topology, schema, authentication, ingestion, queue processing, retries, breakers, frontend, configuration, operations, and actual limitations.
- `docs/FILE_REFERENCE.md` — this inventory, including every maintained file's responsibility.
- `docs/DEVELOPMENT.md` — reproducible local setup, Compose project naming, host Python/frontend development, isolated test databases, migrations, and housekeeping.
- `docs/API.md` — base URLs, credentials, endpoint groups, example event integration, failure responses, and receiver signature verification.
- `docs/SIGNATURE_PROTOCOL.md` — wire contract, test vectors, and v1-to-v2 migration rules for signed webhooks.
- `docs/BACKUP_RESTORE.md` — PostgreSQL backup/restore runbook, Fernet key & Redis recovery dependencies, and snapshot-rollback duplicate-delivery handling.
- `docs/OPERATIONS_RUNBOOK.md` — SRE observability inventory, direct Postgres queries, and incident/recovery procedures.
- `docs/FAILURE_RECOVERY.md` — summary of isolated distributed failure drills.
- `docs/PERFORMANCE_ANALYSIS.md` — summary of multi-worker scaling, sustained load, and PostgreSQL performance profiles (`docs/assets/*.png`).
- `benchmarks/` — local measurement and failure drivers (`measure.py`, `failures.py`), shared setup (`common.py`), environment capture (`environment.py`), worker resource sampling (`monitor.py`) and signed subscriber (`subscriber.py`). See the benchmark guide for Compose setup and the reconciliation contract.
- `frontend/README.md` — frontend-specific entry point and commands, linking to the shared guides instead of duplicating backend/deployment instructions.
- `webhook-relay/README.md` — backend-specific entry point and working-directory guidance, pointing Docker users back to the repository root.
- `webhook-relay/docs/DECISIONS.md` — current architecture choices and tradeoffs; implemented behavior is separated from possible future work.
- `webhook-relay/docs/LOAD_TESTS.md` — instructions for demo and benchmark tools, report locations, data changes, and careful interpretation of measurements.

## Frontend

### Bootstrap, configuration, and serving

- `frontend/package.json` — npm scripts, app runtime dependencies, and development/test tooling dependencies. `lint` invokes TypeScript checking; `build` invokes TypeScript and Vite.
- `frontend/package-lock.json` — resolved npm dependency graph for reproducible `npm ci` installation. Keep it in version control.
- `frontend/.env.example` — browser API base and Vite development proxy target examples. It is separate from the backend/root template because these settings belong to the frontend toolchain.
- `frontend/.gitignore` — frontend-local dependency/output/editor ignore rules, also useful when this directory is opened separately.
- `frontend/.dockerignore` — excludes dependency/build/test folders, local environment files, and generated TypeScript metadata from the Docker build context.
- `frontend/Dockerfile` — builds with Node 22, then copies compiled assets into Nginx; defines the frontend container health check.
- `frontend/nginx.conf` — serves the SPA, falls back to `index.html` for dashboard navigation, forwards `/api/` and API-documentation requests, blocks proxied metrics, applies asset caching/gzip, and serves the Nginx health path.
- `frontend/index.html` — Vite HTML entry document, root mounting element, metadata/favicon, and font stylesheet references.
- `frontend/public/logo.svg` — static neutral brand/favicon asset copied to the built site.
- `frontend/tsconfig.json` — TypeScript language/module/JSX settings, strict checking, path aliases, and source inclusion.
- `frontend/vite.config.ts` — React dev/build integration, import alias, dev port, bounded `/api` proxy matcher, prefix removal, and documentation proxy routes.
- `frontend/tailwind.config.js` — scans source for utility classes, enables class-based dark mode, and defines the neutral palette and font families.
- `frontend/postcss.config.js` — registers Tailwind and Autoprefixer during stylesheet processing.
- `frontend/vitest.config.ts` — unit/component-test environment, React transform, setup module, and test-file selection.
- `frontend/playwright.config.ts` — browser smoke-test directory/browser/project settings; uses an external `PLAYWRIGHT_BASE_URL` or manages Vite locally; optionally uses an installed browser channel.
- `frontend/src/vite-env.d.ts` — Vite/TypeScript environment declarations so client code can type-check `import.meta.env`.
- `frontend/src/main.tsx` — React DOM entry point that imports global CSS and mounts the application.
- `frontend/src/App.tsx` — provider composition, shared TanStack Query defaults, and public/protected React Router routes.
- `frontend/src/index.css` — Tailwind layers, neutral theme variables, reusable dashboard panel/navigation/table styles, responsive adjustments, scrollbars, and reduced-motion handling.

### API boundary and state

- `frontend/src/api/types.ts` — request/response and resource/status TypeScript interfaces shared across the typed client and pages.
- `frontend/src/api/client.ts` — API base selection, fetch requests, query serialization, in-memory/sessionStorage JWT handling, API errors, 401 events, retry headers, and domain methods for every resource.
- `frontend/src/context/AuthContext.tsx` — login/signup/OTP operations, session state/email, logout/session-expiry handling, and query-cache clearing when credentials change.
- `frontend/src/context/ThemeContext.tsx` — initializes/persists theme preference and synchronizes the root document class.

### Layout

- `frontend/src/components/layout/AppLayout.tsx` — protected application shell, route breadcrumb titles, desktop sidebar, mobile navigation drawer, and main content area.
- `frontend/src/components/layout/Sidebar.tsx` — grouped workspace/developer links, active-route styling, account identity, theme toggle, and logout control.
- `frontend/src/components/layout/Topbar.tsx` — compact breadcrumb, mobile menu button, and API-reference link.
- `frontend/src/components/layout/ProtectedRoute.tsx` — client navigation guard preserving the requested location when redirecting an unauthenticated user to login.

### Pages

- `frontend/src/pages/LoginPage.tsx` — email/password form, local validation, session-expiry notice, API-error display, and redirect after login.
- `frontend/src/pages/SignupPage.tsx` — details/password confirmation, OTP request/resend cooldown, verification step, development-code helper, and account creation/login.
- `frontend/src/pages/OverviewPage.tsx` — live aggregate counters, delivery distribution, dependency health, recent-event table, endpoint summary, degraded warning, quickstart, and creation/detail dialogs.
- `frontend/src/pages/EndpointsPage.tsx` — destination list, breaker health, subscription/status presentation, create/edit/delete operations, secret reveal, and signature documentation.
- `frontend/src/pages/ApiKeysPage.tsx` — active key prefixes, key creation, one-time raw-key display, and confirmed revocation.
- `frontend/src/pages/EventsPage.tsx` — type filter, limit/offset list, selected-event query, event-filtered delivery query, detail drawer, and attempt selection.
- `frontend/src/pages/DeliveriesPage.tsx` — periodically refreshed delivery list, status filter, pagination, attempt history, and dead-letter replay mutation.
- `frontend/src/pages/TestEventPage.tsx` — full-page ingestion tool with temporary API-key input, JSON/event-type validation, payload sizing, and idempotency-key controls.
- `frontend/src/pages/SettingsPage.tsx` — account information, theme selection/logout, API base display, and health status.

### Reusable UI components

- `frontend/src/components/common/Badge.tsx` — resource/status labels with semantic colors and optional indicator dots.
- `frontend/src/components/common/Button.tsx` — shared size/variant styles, icons, loading state, disabled behavior, and focus styling.
- `frontend/src/components/common/CodeBlock.tsx` — scrollable monospaced code/JSON display and clipboard copy action.
- `frontend/src/components/common/ConfirmModal.tsx` — action confirmation built on the shared modal and buttons.
- `frontend/src/components/common/EmptyState.tsx` — consistent empty-list message, icon, explanation, and optional call to action.
- `frontend/src/components/common/Input.tsx` — reusable labeled input with icons, helper/error text, forwarded ref, and standard styling.
- `frontend/src/components/common/Modal.tsx` — shared overlay/dialog layout, size selection, close control, Escape listener, and body-scroll management. It is not a complete dedicated focus-trap library.
- `frontend/src/components/common/Pagination.tsx` — previous/next actions derived from offset, limit, and returned item count, without assuming a total-count API.
- `frontend/src/components/common/SecretRevealModal.tsx` — one-time key/signing-secret presentation, show/hide and copy controls, plus the reminder to save it safely.
- `frontend/src/components/common/Skeleton.tsx` — reusable loading placeholders and table skeletons.
- `frontend/src/components/common/Toast.tsx` — contextual notifications with type-specific styling, lifetimes, dismissal, and live-region announcements.
- `frontend/src/components/deliveries/AttemptsTimelineDrawer.tsx` — loads and presents a delivery's timestamped attempt results, durations, errors, and HTTP statuses.
- `frontend/src/components/endpoints/AddEndpointModal.tsx` — URL/subscription editor that creates an endpoint and passes the one-time secret response to the parent.
- `frontend/src/components/endpoints/EditEndpointModal.tsx` — form for an existing destination's URL, event subscriptions, and status.
- `frontend/src/components/endpoints/SignatureDocsModal.tsx` — Node/Python receiver examples explaining raw-body HMAC verification and replay-window checks.
- `frontend/src/components/events/EventDetailDrawer.tsx` — event identifiers, creation time, fan-out count, payload viewer, and related delivery links.
- `frontend/src/components/events/SendTestEventModal.tsx` — modal ingestion tool with API key, event type, JSON payload, idempotency key, and result/error handling.

### Frontend tests

- `frontend/src/test/setup.ts` — shared Vitest/Testing Library DOM setup.
- `frontend/src/api/client.test.ts` — token storage, authorization attachment, 401 handling, FastAPI error normalization, and ingestion retry-header tests.
- `frontend/src/context/AuthContext.test.tsx` — verifies that logout removes tenant data from the query cache.
- `frontend/src/components/common/SecretRevealModal.test.tsx` — secret rendering, copy behavior, and dismissal UI tests.
- `frontend/e2e/smoke.spec.ts` — real-browser development signup/OTP, login, endpoint creation, one-time secret reveal, and destination-table confirmation.

## Backend application

### Runtime and infrastructure modules

- `webhook-relay/.python-version` — intended Python runtime version for version managers.
- `webhook-relay/.gitignore` — backend-local Python environment/cache/output/scratch ignores.
- `webhook-relay/.dockerignore` — keeps local environments, secrets, tests, docs, and tools out of the backend runtime image context.
- `webhook-relay/requirements.txt` — pinned production Python dependencies, including the HTTPX/HTTP Core versions used by the transport adapter.
- `webhook-relay/requirements-dev.txt` — production requirements plus pytest, async/HTTP mocks, FakeRedis/Lua, and checking tools.
- `webhook-relay/Dockerfile` — Python 3.12 runtime image, dependency installation, application/migration/mock-receiver copying, non-root user, API health check, and default Uvicorn command. Compose overrides the command/health check for other process types.
- `webhook-relay/pytest.ini` — Python import path, test discovery, short traceback options, asyncio mode, and an existing targeted warning filter.
- `webhook-relay/alembic.ini` — Alembic logging and migration location configuration; the actual database URL is supplied from Settings in `migrations/env.py`.
- `webhook-relay/Caddyfile` — production domain/HTTPS site, public metrics denial, `/api` prefix stripping, root API-reference/health forwarding, SPA forwarding, compression, and response security headers.
- `webhook-relay/app/__init__.py` — declares the application package.
- `webhook-relay/app/config.py` — typed settings/defaults, `.env` loading, and production-secret/local-receiver validation.
- `webhook-relay/app/db.py` — SQLAlchemy declarative base, synchronous engine/session factory, request-scoped database dependency, and health query.
- `webhook-relay/app/deps.py` — JWT/account and ingestion-key/account dependencies; validates credentials before returning a tenant context.
- `webhook-relay/app/main.py` — FastAPI metadata, production deployment prefix, router registration, logging setup, and dependency health endpoint.
- `webhook-relay/app/worker_io.py` — killable claim, dispatch and persistence operations with PostgreSQL time limits.
- `webhook-relay/app/worker.py` — signal-aware poll loop, lease sizing, batch processing/concurrency, thread-offloaded result writes, transport construction, and separate worker metrics listener.
- `webhook-relay/app/redis_client.py` — lazy shared Redis client with response decoding and bounded connection/socket timeouts.
- `webhook-relay/app/logging.py` — structlog configuration, timestamps/levels, recursive sensitive-key redaction, and logger factory.
- `webhook-relay/app/metrics.py` — ingestion/dispatch counters, latency histogram, queue-depth gauge, and bounded event-type labels.

### HTTP routers

- `webhook-relay/app/routers/__init__.py` — router package marker.
- `webhook-relay/app/routers/auth.py` — signup OTP send/verify limits, Redis/email failure handling, production shortcut restriction, account creation, and JWT login.
- `webhook-relay/app/routers/api_keys.py` — tenant-owned key creation, active-key listing, and revocation.
- `webhook-relay/app/routers/endpoints.py` — tenant-owned destination CRUD, registration/update SSRF checks, signing-secret creation/encryption, and Redis breaker overlays for endpoint reads.
- `webhook-relay/app/routers/events.py` — ingestion authentication/rate limiting/input size and idempotency-key validation, service invocation, list filtering/pagination, and detailed event ownership checks.
- `webhook-relay/app/routers/deliveries.py` — aggregate status counts, event/status-filtered delivery lists, ordered attempt history, and row-locked dead-delivery replay.
- `webhook-relay/app/routers/ops.py` — Prometheus scrape response and refresh of the pending-delivery gauge from PostgreSQL.

### Database models

- `webhook-relay/app/models/__init__.py` — imports/registers model classes so relationships and Alembic metadata see the complete model graph.
- `webhook-relay/app/models/account.py` — account UUID/email/password hash/timestamp fields and ownership relationships.
- `webhook-relay/app/models/api_key.py` — key name/prefix/hash, account relationship, and creation/revocation timestamps.
- `webhook-relay/app/models/endpoint.py` — destination, encrypted secret, subscription array, status, timestamps, and legacy persisted breaker fields.
- `webhook-relay/app/models/event.py` — event type/payload/idempotency key, tenant ownership, delivery relationship, and composite idempotency uniqueness constraint.
- `webhook-relay/app/models/delivery.py` — both delivery queue/state and attempt-audit models, relationships, timestamps, leases, and queue/audit indexes.

### Request and response schemas

- `webhook-relay/app/schemas/__init__.py` — schema package marker.
- `webhook-relay/app/schemas/auth.py` — normalized email/password/code inputs, account-safe response, token response, and OTP response.
- `webhook-relay/app/schemas/api_key.py` — bounded key-name input, safe metadata response, and creation-only raw-key field.
- `webhook-relay/app/schemas/endpoint.py` — bounded destination/subscription fields, status validation, safe responses, and creation-only signing-secret response.
- `webhook-relay/app/schemas/event.py` — printable ASCII event-name and object-payload input plus event/detail output.
- `webhook-relay/app/schemas/delivery.py` — safe delivery and attempt fields serialized from ORM objects.

### Security helpers

- `webhook-relay/app/security/__init__.py` — security package marker.
- `webhook-relay/app/security/passwords.py` — Argon2id hash creation and mismatch/malformed-hash-safe verification.
- `webhook-relay/app/security/jwt.py` — JWT claim construction, signing, expiry, and signature/subject decoding.
- `webhook-relay/app/security/api_keys.py` — random raw key generation, display-prefix extraction, SHA-256 digest, and comparison helper.
- `webhook-relay/app/security/encryption.py` — random endpoint-secret generation and Fernet encryption/decryption using the configured application key.
- `webhook-relay/app/security/ssrf.py` — scheme/host/port/credential validation, DNS resolution, public-IP policy, IPv6 embedded-address checks, and explicit local test relaxation.
- `webhook-relay/app/security/transport.py` — connection-time DNS/IP validation, numeric-IP socket connection, preserved original TLS hostname, and HTTPX transport adapter.

### Domain services

- `webhook-relay/app/services/__init__.py` — service package marker.
- `webhook-relay/app/services/ingestion.py` — idempotency lookup/conflict resolution, exact subscription matching, atomic event/delivery creation, and concurrent insert recovery.
- `webhook-relay/app/services/delivery.py` — claimed/result dataclasses, locked queue claiming, bounded HTTP dispatch, HMAC headers, breaker updates, stale-result checks, audit insertion, and outcome state transitions.
- `webhook-relay/app/services/retry.py` — bounded full-jitter exponential delay, next-attempt timestamps, retry eligibility, and jittered breaker deferral.
- `webhook-relay/app/services/circuit_breaker.py` — Redis keys, state queries, Lua guard/failure transitions, half-open probe lock, success reset, and fail-open behavior.
- `webhook-relay/app/services/rate_limiter.py` — fixed-window Redis Lua counter with atomic TTL, API-key bucket selection, limit exception, and selectable fail-open/fail-closed behavior.
- `webhook-relay/app/services/signing.py` implements the legacy v1 MAC.
- `webhook-relay/app/services/signature_v2.py` builds and verifies v2 messages. See `docs/SIGNATURE_PROTOCOL.md` for the wire contract and migration.
- `frontend/src/components/endpoints/verifyWebhook.mjs` supplies the dashboard's Node example. Its adjacent test checks the published signature and metadata validation.
- `webhook-relay/examples/verified_receiver.py` verifies a bounded raw request and atomically deduplicates a local business write in SQLite.
- `webhook-relay/tests/test_signature_v2.py` exercises signing, verification, migration and the receiver against independent fixtures in `webhook-relay/tests/signature_vectors.json`.
- `webhook-relay/app/services/email.py` — verification-email text/HTML construction, SMTP/SSL/STARTTLS sending, development-only simulation, and delivery failure reporting.

### Schema migrations

- `webhook-relay/migrations/env.py` — connects Alembic to Settings and all ORM metadata, escapes percent characters in URL configuration, and supports online/offline migration execution.
- `webhook-relay/migrations/script.py.mako` — template for newly generated migration revision files.
- `webhook-relay/migrations/versions/2ae15c2b7c87_create_accounts_table.py` — initial account table migration and its downgrade.
- `webhook-relay/migrations/versions/44c7c1d296b4_create_api_keys_and_endpoints_tables.py` — next revision, adding key/destination storage and ownership constraints.
- `webhook-relay/migrations/versions/f11d90a85b73_add_delivery_claim_token.py` — adds the nullable per-claim ownership token.
- `webhook-relay/migrations/versions/c832fc0e9102_create_events_deliveries_and_delivery_.py` — next revision, adding event/queue/attempt tables, idempotency constraint, and supporting indexes.

All three revisions are required for a fresh database, even when existing installations have applied them already.

### Local tools and receiver

- `webhook-relay/mock_receiver/main.py` — FastAPI test destination: `/webhook`, health, received-history view, configuration, reset, and outage toggle. State is in memory and has no production authentication layer.
- `webhook-relay/scripts/demo.py` — interactive local walkthrough of account/key/endpoint creation, fan-out, signatures, failures, breaker behavior, replay, and metrics. It can inspect the configured Compose project and modify the local receiver/Redis state.
- `webhook-relay/scripts/load_test.py` — synthetic workload runner with ingestion, duplicate lookup, database claim, and optional mock-receiver end-to-end measurements. `--output` writes measured JSON sections inside a Markdown report under ignored `artifacts/` by default.

### Backend tests

- `webhook-relay/tests/conftest.py` — real-PostgreSQL engine, connectivity fixture, per-test outer transaction/savepoint sessions, isolated FakeRedis, API dependency override, and account factory.
- `webhook-relay/tests/test_api_keys.py` — key generation/storage/list/revocation and credential behavior.
- `webhook-relay/tests/test_auth.py` — account creation/login, input rejection, JWT claims, and invalid/expired credential dependencies.
- `webhook-relay/tests/test_circuit_breaker.py` — Redis/Lua closed/open/half-open transitions and probe/failure/success behavior.
- `webhook-relay/tests/test_config.py` — production validation and development/local-receiver setting behavior.
- `webhook-relay/tests/test_delivery.py` — claim/dispatch/signature/outcome scenarios, failures, and concurrency behavior.
- `webhook-relay/tests/test_delivery_dashboard.py` — aggregate counts beyond list limits, tenant-safe event filtering, and live breaker information in endpoint responses.
- `webhook-relay/tests/test_deployment_regressions.py` — production signup verification, OTP send/guess limits, Redis/SMTP failures, development-code logging restrictions, and malformed destination validation.
- `webhook-relay/tests/test_endpoints.py` — tenant destination CRUD, validation, encrypted secrets, and status/subscription updates.
- `webhook-relay/tests/test_worker_deadline.py` — worker budgets, real database contention, cancellation and loopback HTTP regressions.
- `webhook-relay/tests/test_claim_fencing.py` — PostgreSQL replay, ownership, expiry, process termination and concurrent transition regressions.
- `webhook-relay/tests/test_hardening.py` — response/deadline bounds, stale-result fencing, queue ordering, concurrent idempotency, lease sizing, and other reliability regressions.
- `webhook-relay/tests/test_health.py` — health success/failure contracts.
- `webhook-relay/tests/test_ingestion.py` — event acceptance, idempotency, fan-out, event listing/detail, and persistence behavior.
- `webhook-relay/tests/test_ops.py` — metrics response, queue-depth collection, and related operational helpers.
- `webhook-relay/tests/test_rate_limit_http.py` — authenticated HTTP ingestion rate limits, retry header, and key-scoped behavior.
- `webhook-relay/tests/test_rate_limiter.py` — Redis fixed-window counting/expiry and limit behavior.
- `webhook-relay/tests/test_redis_fail_open.py` — continuity of ingestion/delivery behavior when Redis is unavailable.
- `webhook-relay/tests/test_retry.py` — jitter bounds, exponential cap, retry eligibility, dead state, replay, and delivery filtering/ownership.
- `webhook-relay/tests/test_review_fixes.py` — IPv6/signature/overflow/logging/label regressions and HTTP validation fixes.
- `webhook-relay/tests/test_ssrf.py` — URL/IP rejection, DNS policy, and allowed public/local-test cases.
- `webhook-relay/tests/test_tenant_isolation.py` — cross-account protection for endpoints, events, deliveries, attempts, and replay.
- `webhook-relay/tests/test_transport.py` — numeric-IP pinning, blocked rebinding before socket connection, and installation of the validating transport backend.

## Local/generated paths that are intentionally not source

- `.git/` — repository history and index; never application cleanup material.
- `.env`, `frontend/.env`, `webhook-relay/.env` — private local values. Existing files are preserved and ignored.
- `frontend/node_modules/` — installed Node dependencies, recreated with `npm ci`; retained for a working development checkout.
- `.venv/` — installed Python development environment. This machine's environment uses its interpreter from `.cache/python/`, which is intentionally retained while that environment exists.
- `.cache/python/` — checkout-local interpreter required by this machine's `.venv`; other transient downloads/screenshots/experiments are removed during cleanup.
- `frontend/dist/` — generated frontend build output; Docker runs its own copied build inside the image, so the host folder is not required to keep the container running.
- `*.tsbuildinfo`, `__pycache__/`, `.pytest_cache/`, `.ruff_cache/`, `test-results/`, and `playwright-report/` — regenerable compiler/test caches or reports, ignored by Git.
- `artifacts/` — generated benchmark reports, ignored so a benchmark never replaces maintained documentation.
- Docker named volumes — database/cache/certificate state managed by Docker, outside the source tree. They are preserved by source cleanup.

## Consolidation performed

The old backend-only Compose copies, nested inactive CI workflow, duplicate backend environment template/deployment guide, boilerplate migration README, tracked TypeScript cache, and overlapping explanation/interview notes were removed. Useful concepts now live in the maintained guide and architecture decisions. The short demo override moved to the repository root; application code, schema history, tests, lockfiles, and useful tools remain.

`webhook-relay/tests/test_resource_limits.py` checks request admission, concurrent password work and response preview bounds. `frontend/src/components/endpoints/verifyWebhook.test.mjs` verifies the dashboard webhook verification example. Both are development tests. The checked-in lockfile, migration chain and signing test vectors must stay synchronized with their respective code and verification steps.
