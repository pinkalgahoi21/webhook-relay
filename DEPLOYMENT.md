# Production deployment and operations

Run all Compose commands from the repository root. The supported production topology merges `docker-compose.yml` and `docker-compose.prod.yml`. Backend-only copies have been removed to avoid divergent deployments.

Read the [project guide](docs/PROJECT_GUIDE.md) for runtime behavior, the [API guide](docs/API.md) for integration, and [development](docs/DEVELOPMENT.md) for local-only tools. Do not combine production with the local/demo overrides.

## 1. Requirements and topology

Provide a Linux container host, running Docker Engine, Compose 2.24.4 or newer, a public domain pointing at the host, persistent disk, and a working SMTP provider. Choose compute/database resources based on your own measured workload; this repository does not establish a universal production capacity or a cloud pricing guarantee.

The public entry point is Caddy on ports 80/443. It obtains/renews TLS certificates, routes `/api/*` to the API, and routes dashboard pages to the Nginx frontend. The API and worker share PostgreSQL and Redis on the internal Compose network. The worker can reach customer webhook destinations directly.

The production override removes host database/cache/frontend ports, binds API port 8000 to loopback, and keeps worker metrics bound to a distinct loopback port per replica. The mock receiver is excluded unless its development-only profile is explicitly enabled; do not enable it for production.

Allow public DNS, certificate issuance, and destination HTTPS egress appropriate to the deployment. Protect SSH/host administration separately. Keep backups off the application host and test their restoration. Caddy's own certificate/configuration volumes must persist across container recreation.

## 2. Configure secrets and email

For a fresh installation, copy the root `.env.example` to `.env`. If migrating an existing database, preserve the existing Fernet key and review the existing configuration instead of replacing it.

Generate independent random values on a trusted machine. These Python standard-library commands do not require importing this application:

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
python3 -c "import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
python3 -c "import secrets; print(secrets.token_urlsafe(24))"
```

Use the results as the JWT secret, Fernet key, and database password respectively. URL-safe password characters avoid ambiguity in a composed database URL. If you intentionally use reserved URI characters, provide a correctly percent-encoded `DOCKER_DATABASE_URL` rather than an unescaped interpolated URL.

Example structure (replace the placeholders):

```dotenv
POSTGRES_USER=relay
POSTGRES_PASSWORD=REPLACE_WITH_RANDOM_DATABASE_PASSWORD
POSTGRES_DB=relay
JWT_SECRET=REPLACE_WITH_INDEPENDENT_RANDOM_SECRET_AT_LEAST_32_CHARACTERS
FERNET_KEY=REPLACE_WITH_VALID_FERNET_KEY
APP_ENV=production
ALLOW_LOCAL_RECEIVER=false
DOMAIN=relay.example.com
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USER=REPLACE_WITH_SMTP_USERNAME
SMTP_PASSWORD=REPLACE_WITH_SMTP_PASSWORD
SMTP_FROM_EMAIL=relay@example.com
SMTP_TLS=true
```

Do not put real secrets into Git, command transcripts, screenshots, or issue reports. Restrict access to the `.env` file on the server. Preserve the original `FERNET_KEY` separately from database dumps: an unrelated replacement key cannot decrypt existing destination secrets. JWT secret replacement invalidates old tokens but does not rotate endpoint secrets.

Production rejects known development JWT/Fernet values and refuses `ALLOW_LOCAL_RECEIVER=true`. SMTP failures or unavailable Redis return signup errors; there is no production console-code fallback or direct-signup bypass. Verify mail delivery using an address you control before exposing signup to users.

## 3. Build and start from source

Place the repository on the server, complete `.env`, and run:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml config --quiet
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build --wait
```

`config --quiet` checks the merged model without printing expanded secrets. The API applies Alembic migrations before Uvicorn starts. A healthy API/database does not prove that SMTP, the public domain, or receiver delivery works; perform the checks below.

Keep the same Compose project name on subsequent commands. If you use `-p NAME` or `COMPOSE_PROJECT_NAME`, changing it selects different containers/networks/volumes. Never accidentally start a new empty database and mistake it for an upgrade of the original project.

Published routes:

- `https://YOUR_DOMAIN/`: dashboard.
- `/events`, `/endpoints`, `/deliveries`, `/api-keys`, `/test-event`, `/settings`: dashboard pages.
- `/api/auth/...`, `/api/events`, `/api/endpoints`, `/api/api-keys`, `/api/deliveries`: API routes.
- `/health`, `/docs`, `/redoc`, `/openapi.json`: root health/API-reference routes.
- `/metrics` and `/api/metrics`: denied publicly by Caddy.

The doubled word in `/api/api-keys` is intentional: `/api` is the deployment prefix and `/api-keys` is the router path.

## 4. Prebuilt registry images

The API, worker, and local mock receiver share the backend Dockerfile. Build/publish from the repository root using the supplied scripts after signing in to the intended registry:

```bash
./scripts/build-and-push.sh YOUR_REGISTRY_NAMESPACE v1.0.0
```

PowerShell:

```powershell
.\scripts\build-and-push.ps1 -RegistryUser 'YOUR_REGISTRY_NAMESPACE' -Tag 'v1.0.0'
```

These scripts publish images to the specified registry. Prefer immutable release tags/digests and retain a known working version for rollback. The scripts build for the active Docker platform; a multi-architecture release requires an intentional buildx/platform workflow.

On the server set:

```dotenv
API_IMAGE=YOUR_REGISTRY_NAMESPACE/webhook-relay-api:v1.0.0
WORKER_IMAGE=YOUR_REGISTRY_NAMESPACE/webhook-relay-api:v1.0.0
FRONTEND_IMAGE=YOUR_REGISTRY_NAMESPACE/webhook-relay-frontend:v1.0.0
```

Keep the root Compose files and `webhook-relay/Caddyfile` at their existing relative paths. With registry images, the server does not need to rebuild source:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml pull
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --no-build --wait
```

Do not run the build/publish helpers against a registry namespace you do not intend to update. Local UI verification does not itself publish an image or deploy a public site.

## 5. Verify the deployment

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
curl -i https://YOUR_DOMAIN/health
curl -i https://YOUR_DOMAIN/metrics
curl -i https://YOUR_DOMAIN/api/metrics
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs --tail 100 api worker caddy
```

Expect database health to be `ok` and both public metrics requests to return 403 (`webhook-relay/Caddyfile` enforces `handle @metrics` ahead of `handle_path /api/*` and the frontend SPA fallback, while internal `api:8000/metrics` and `worker:9100/metrics` remain accessible locally/on the internal Docker network). Redis is reported separately: when it fails but PostgreSQL is healthy, the API deliberately still returns HTTP 200 with `redis: degraded`. Treat that as an operational issue even though ingestion can continue. Nginx `/health` is only a frontend-server probe.

Then verify the user workflow:

1. Load the dashboard over HTTPS and navigate directly to `/events` and `/api-keys` to confirm SPA routing.
2. Register using a real mailbox you control and verify that SMTP delivers the code.
3. Log in, create an API key and an HTTPS endpoint you control, and save both one-time secrets.
4. Submit a synthetic event with an idempotency key through `/api/events`.
5. Verify the receiver's raw-body HMAC, its metadata headers, and the dashboard delivery/attempt outcome.
6. Resubmit the same event/key and confirm a duplicate 200 response without extra fan-out.

Do not use the local mock receiver, development OTP shortcuts, or benchmark outage tools for this public verification. A valid TLS certificate and a successful signed delivery must be checked in the actual hosting environment.

## 6. Monitoring and tuning

Collect API metrics locally at `http://127.0.0.1:8000/metrics` and worker dispatch metrics at the loopback address from `docker compose port --index 1 worker 9100` followed by `/metrics`, or use the internal Docker network. Configure your own protected monitoring path/SSH tunnel; do not expose those ports publicly just to make scraping convenient.

Monitor queue age/depth, `dead` deliveries, worker attempt progress, dependency failures, database disk/WAL growth, container restarts, SMTP errors, and TLS expiry/renewal. The worker's health check is a database connection check, not a guarantee that deliveries are progressing. API and worker counters are process-local and must be scraped separately.

Pydantic settings are read from the container's environment. Adding a commented tuning value to the root `.env` alone does not forward it into a service unless the Compose configuration references it. To tune worker concurrency/batch/timeouts, create an explicit environment override for the worker. Ensure leases outlive the expected batch duration and account for database/network overhead. See [configuration](docs/PROJECT_GUIDE.md#8-configuration).

The project does not include automated audit retention, monitoring servers, alert rules, or a backup scheduler. Implement those deliberately for your workload. The reserved `ATTEMPTS_RETENTION_DAYS` field does not perform pruning.

## 7. Backup and restore

The following Bash examples use default database/user names; substitute configured values. Run them from the same project directory with the same project name. Use a trusted backup destination and restrict file access.

### Backup

```bash
set -o pipefail
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T postgres \
  pg_dump -U relay -d relay --clean --if-exists | gzip > relay-backup.sql.gz
```

`-T` disables pseudo-TTY allocation so the dump stream stays suitable for pipelines. `pipefail` prevents a failed database dump from looking successful just because gzip exited cleanly. Copy successful backups to an independent system and record the matching application/migration version.

Back up the Fernet key through an independent secret store, not alongside an unencrypted database dump. Back up other deployment configuration and retain access to the appropriate image versions. Redis persistence holds OTP/rate/breaker state; the authoritative accepted-event and delivery records are in PostgreSQL.

### Restore

Restore only to the intended target and plan downtime. These commands replace database objects contained in a dump made with `--clean`:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml stop api worker
set -o pipefail
gunzip -c relay-backup.sql.gz | \
  docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T postgres \
  psql -v ON_ERROR_STOP=1 -U relay -d relay
docker compose -f docker-compose.yml -f docker-compose.prod.yml start api worker
```

Check command exit status before restarting writers. Restore the matching Fernet key/configuration, verify schema revision and row counts in a separate rehearsal first, and test a controlled delivery. Do not claim disaster recovery is validated merely because a dump file exists. See the standalone [Backup & Restoration Guide](docs/BACKUP_RESTORE.md) for custom-format (`-Fc`) snapshots, cross-tenant verification SQL, Redis state recovery semantics, and older-snapshot duplicate-delivery behavior.

## 8. Updates and rollback

Before an update, take a verified backup, retain current image identifiers, review migrations, and preserve secrets. Pull/build the new images, then recreate the stack with the same Compose files/project. API startup applies the new migration head.

Single-instance services can briefly restart; the supplied stack is not a zero-downtime rolling-deployment controller. Database changes may make an old application image incompatible. An image rollback is not necessarily a schema rollback; test downgrade/restore strategy before relying on it.

Avoid `docker compose down -v` during upgrades. It deletes named data volumes. Stop/recreate containers without deleting volumes, and use a deliberate separate process for retention or decommissioning.

## 9. Troubleshooting

- **Production refuses to start:** inspect configuration validation without publishing secrets. Check strong JWT/Fernet values, `ALLOW_LOCAL_RECEIVER=false`, and required database/domain variables.
- **Signup reports verification unavailable:** check Redis and SMTP credentials, sender permission, provider TLS/port expectations, and delivery logs. Production does not return a development code.
- **Every endpoint fails decryption after a move:** the database likely has ciphertext from a different Fernet key. Restore the original key; generating another random key is not a repair.
- **Dashboard route returns API JSON:** use the current Caddy/Nginx configurations and `/api` API prefix; do not restore the old broad root business-route matcher.
- **New code is not visible:** rebuild/pull the intended frontend image and recreate its container; changing host files alone does not edit an already-built image.
- **Queue does not move:** verify worker logs/activity, active endpoint status, `next_attempt_at`, leases, Redis breaker state, and outbound DNS/TLS/network reachability.
- **Data appears empty:** confirm the Compose project name and mounted PostgreSQL volume before changing anything. Do not delete volumes to troubleshoot.

For ongoing production operations, observability queries, and incident runbooks, see [Operations & Observability Runbook](docs/OPERATIONS_RUNBOOK.md).

## Upgrading workers to fenced claims

For Alembic revision `f11d90a85b73`, drain and stop **all old worker processes** before running the migration and starting updated API and worker instances. The nullable UUID column preserves existing rows. A pre-upgrade in-flight delivery becomes claimable at lease expiry and receives a token on its next claim. Old binaries can still write outcomes using the obsolete attempt-number check, so mixed worker versions cannot provide the fencing guarantee. For rollback, stop updated workers before changing the schema or resuming the old version. A rollback to the old worker restores the replay defect.

## Upgrading to enforced delivery integrity constraints (`b7e4c19a2d80`)

Alembic revision `b7e4c19a2d80` adds `deliveries.account_id` (backfilled from `events.account_id`), composite tenant foreign keys to `events` and `endpoints`, unique `(event_id, endpoint_id)`, and status/attempt/lease `CHECK` constraints. Before modifying the schema, the migration runs read-only pre-flight checks and aborts with a clear count report—without deleting or mutating rows—if duplicate delivery pairs, cross-tenant pairs, invalid statuses, negative counters, or inconsistent claim/lease states exist. Because adding `NOT NULL` and table constraints acquires `ACCESS EXCLUSIVE` locks, stop workers before running `alembic upgrade head`. Existing legacy pre-`f11d90a85b73` `in_flight` rows with `claim_token IS NULL` and non-null `lease_until` remain valid until lease reclaim.

## Request admission and login quotas

Rebuild API, worker and Nginx images and reload the Caddyfile for Phase 3. No new migration is required. Set `FORWARDED_ALLOW_IPS` to the exact IP addresses of immediate trusted proxies, or explicitly leave it empty for direct clients. Set it in the server environment when starting Uvicorn outside Compose. Login requires Redis and returns 503 on a limiter outage. Tune auth concurrency per API process against available Argon2 memory.

## Webhook signature protocol rollout

Rebuild and roll the worker and dashboard for v2. Rebuild the mock image if using its optional verified mode. Inventory receivers and follow the [v1-to-v2 cutover sequence](docs/SIGNATURE_PROTOCOL.md#migration-and-secrets) before enabling strict v2 receivers. A v2-only receiver rejects old workers. No database migration or new endpoint secret is needed for Phase 4.
