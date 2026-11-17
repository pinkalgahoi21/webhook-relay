# Webhook Relay

Webhook Relay is a multi-tenant webhook delivery service with a React management dashboard. Applications submit an event once; the service stores it in PostgreSQL, creates a delivery for each subscribed endpoint, and sends signed HTTP requests in the background. The dashboard shows endpoints, event payloads, delivery attempts, failures, and replay controls.

The stack uses Python 3.12, FastAPI, SQLAlchemy, PostgreSQL 16, Redis 7, React 18, TypeScript, Vite, Tailwind CSS, Nginx, and an optional Caddy HTTPS proxy.

## Start here

- [Complete project guide](docs/PROJECT_GUIDE.md): purpose, architecture, database, request flows, delivery engine, security, configuration, limitations, and troubleshooting.
- [File-by-file reference](docs/FILE_REFERENCE.md): the responsibility of every maintained project file.
- [Development and testing](docs/DEVELOPMENT.md): local Python/Node setup, Docker commands, tests, migrations, and maintenance.
- [API integration guide](docs/API.md): authentication, endpoint registration, event ingestion, status codes, and signature verification.
- [Production deployment](DEPLOYMENT.md): domain, secrets, SMTP, HTTPS, image publishing, backups, and upgrades.
- [Architecture decisions](webhook-relay/docs/DECISIONS.md): why the implementation uses these approaches.
- [Demo and benchmark guide](webhook-relay/docs/LOAD_TESTS.md): safe reproduction and interpretation of measurements.

## Run locally with Docker

Run all Compose commands from this repository's root. Docker Engine/Desktop must be running. Compose 2.24.4 or newer is required for the production override syntax.

For a new checkout, copy `.env.example` to `.env` and review it. Keep an existing `.env`; it may contain the key required to decrypt existing endpoint secrets.

```bash
docker compose up -d --build --wait
```

The base Compose file has development defaults. To explicitly simulate email and allow the local mock receiver:

```bash
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build --wait
```

Open [the dashboard](http://localhost:3000). Create an account using the signup screen. With SMTP absent in development, the verification screen displays a development code. This bypass is disabled in production.

Useful local addresses:

- Dashboard: `http://localhost:3000`
- Browser-facing API: `http://localhost:3000/api`
- API reference through Nginx: `http://localhost:3000/docs`
- Direct API / health: `http://localhost:8000` / `http://localhost:8000/health`
- Mock receiver health and received requests: `http://localhost:8080/health` and `/received`
- Worker metrics on host loopback: `http://127.0.0.1:9100/metrics`

The local stack contains six services: `postgres`, `redis`, `api`, `worker`, `mock-receiver`, and `frontend`. PostgreSQL and Redis use named Docker volumes; stopping containers does not delete those volumes.

```bash
docker compose ps
docker compose logs --tail 100 api worker
docker compose stop
```

If you started a custom project with `-p NAME`, use the same project name and the same override files for later commands. See [development](docs/DEVELOPMENT.md#compose-projects-and-the-existing-local-preview).

## Typical workflow

1. Sign up and log in to the dashboard.
2. Add a destination and choose event subscriptions. An empty subscription list receives all event types.
3. Save the endpoint signing secret shown at creation.
4. Create an ingestion API key and save its one-time raw value.
5. Send an event using that API key and a unique `Idempotency-Key` header.
6. Inspect deliveries and attempt history. Replay a delivery if its retry budget is exhausted.

For a Docker-only demonstration destination, use `http://mock-receiver:8080/webhook` with `ALLOW_LOCAL_RECEIVER=true`. It is resolved by containers, not by your browser. Production destinations must use HTTPS and resolve to permitted public addresses.

## Reliability and security

- Event and delivery rows are committed together before a new event receives HTTP 202.
- A PostgreSQL uniqueness constraint enforces idempotency per tenant, including concurrent requests.
- Workers claim due rows with `FOR UPDATE SKIP LOCKED`, use leases for recovery, and send outside the claim transaction.
- Failed deliveries retry with full-jitter exponential backoff, then remain available as `dead` deliveries for inspection and replay.
- Redis coordinates rate limits and circuit breakers; ingestion and delivery continue when Redis is unavailable, while OTP verification fails closed.
- Endpoint secrets are encrypted with Fernet; passwords use Argon2id; API keys are stored as SHA-256 hashes.
- Outbound requests use HMAC-SHA256 signatures, URL/IP validation, and connection-time IP pinning.

Delivery is at-least-once, with a bounded automatic retry policy. It is not exactly-once, globally ordered, or a promise that a permanently failing receiver will eventually accept a request. Receivers should deduplicate by `X-Webhook-Id` and acknowledge only after accepting the event durably.

## Deploy publicly

Follow [DEPLOYMENT.md](DEPLOYMENT.md). Production requires independent strong secrets, a public domain, working SMTP, and `ALLOW_LOCAL_RECEIVER=false`.

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build --wait
```

Production dashboard pages use `/events`, `/endpoints`, `/deliveries`, and `/api-keys`. API clients use `/api/events`, `/api/endpoints`, and the corresponding `/api` paths. Public metrics are blocked by the proxies. Development-only overrides must not be combined with production.

## Repository layout

```text
.github/workflows/ci.yml     CI for backend, frontend, and Docker
.env.example                Shared configuration template
README.md                   Entry point and quickstart
DEPLOYMENT.md               Production operations
docker-compose*.yml         Root stack and focused overrides
docs/                       System, API, development, and file guides
frontend/                   React dashboard, browser tests, Nginx image
scripts/                    Docker image build/publish helpers
webhook-relay/              API, worker, schema migrations, Python tests/tools
```

Generated caches, local environment files, compiled assets, benchmark reports, and installed dependencies are ignored by Git. They are not part of the application source.
