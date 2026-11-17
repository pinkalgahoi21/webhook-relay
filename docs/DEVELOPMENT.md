# Development, testing, and maintenance

Use the repository root for Compose and publishing scripts. Use `webhook-relay/` for Python module/migration/test commands and `frontend/` for npm commands. The backend package is called `app`; its parent directory must be on Python's import path.

## Prerequisites

- Docker Engine/Desktop running with Linux containers.
- Docker Compose 2.24.4 or newer for `!reset`/`!override` in production. Compose 5 is also compatible with the tested setup.
- Python 3.12 for host-side backend development/tests.
- Node.js 22 and npm for frontend development/tests.
- A browser installed through Playwright, or an installed supported Chrome channel.

Keep real environment files outside Git. `.env.example` contains development examples, not deployment secrets. The existing `.env` and installed dependencies are intentionally preserved during repository cleanup.

## Full-stack Docker development

For a first checkout, copy `.env.example` to `.env`. If the file already exists, review it instead of overwriting it.

```bash
docker compose up -d --build --wait
docker compose ps
```

To simulate email locally and enable the mock destination explicitly:

```bash
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build --wait
```

Visit `http://localhost:3000`. Direct API calls use `http://localhost:8000`; browser-proxied calls use `http://localhost:3000/api`. The mock receiver is reachable on the host at `http://localhost:8080`, but a registered endpoint for Docker workers should use `http://mock-receiver:8080/webhook`.

The API startup runs `alembic upgrade head`. The worker may initially encounter an uninitialized schema while API migrations finish; it logs the error and retries its poll loop. The frontend waits for API health before starting.

### Compose projects and the existing local preview

The preview created during this project's validation uses the project name `relay-ui-review`. Its data volumes are separate from a stack started under the default project name. To manage that preview:

```bash
docker compose -p relay-ui-review -f docker-compose.yml -f docker-compose.local.yml ps
docker compose -p relay-ui-review -f docker-compose.yml -f docker-compose.local.yml logs --tail 100 api worker
docker compose -p relay-ui-review -f docker-compose.yml -f docker-compose.local.yml stop
```

Use the same `-p` and `-f` arguments for `up`, `stop`, `logs`, and other commands. `COMPOSE_PROJECT_NAME` can be used instead of repeatedly passing `-p`; the interactive demo's Docker check honors the environment variable too.

To restart the preview after changing source:

```bash
docker compose -p relay-ui-review -f docker-compose.yml -f docker-compose.local.yml up -d --build --wait
```

A different project can fail to bind the same host ports while this preview is running. Stop the first project or choose explicit alternative host ports. Avoid interpreting a new project's empty database as deletion of another project's data.

### Useful operations

```bash
docker compose logs --tail 100 api worker
docker compose restart worker
docker compose exec postgres pg_isready -U relay -d relay
docker compose exec redis redis-cli ping
docker compose stop
```

These examples use the default development database names; substitute configured values when customized. `stop` preserves containers/volumes. `down` removes the selected project's containers/network; adding `-v` also removes named volumes and their data.

## Host Python development

At the repository root, create a virtual environment if one does not exist:

```bash
python -m venv .venv
```

Activate it using the command appropriate to your shell:

```bash
# Bash
source .venv/bin/activate
```

```powershell
# PowerShell
.\.venv\Scripts\Activate.ps1
```

Install requirements and start PostgreSQL/Redis using the root Compose stack or equivalent local services:

```bash
python -m pip install -r webhook-relay/requirements-dev.txt
docker compose up -d postgres redis
```

The Python process needs a host-reachable `DATABASE_URL`, `REDIS_URL`, a valid `FERNET_KEY`, and appropriate app settings. Export environment variables before launching it, or create `webhook-relay/.env` from the root example for this working directory. An existing backend `.env` is private local state and must not be overwritten casually. Compose's `postgres` hostname normally does not resolve from a host process; use localhost in host connection URLs.

From `webhook-relay/`:

```bash
python -m alembic upgrade head
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

In a second terminal with the same environment/working directory:

```bash
python -m app.worker
```

Do not start a host API on port 8000 while the Docker API already publishes it. For mixed development, keep the API in Docker and run only Vite on the host, or use a different host API port and set Vite's proxy target accordingly.

## Frontend development

With a healthy backend on port 8000, from `frontend/`:

```bash
npm ci
npm run dev
```

Open `http://localhost:5173`. If needed, copy `frontend/.env.example` to a local frontend `.env` and configure:

```dotenv
VITE_API_URL=/api
BACKEND_PROXY_URL=http://localhost:8000
```

The Vite proxy deliberately matches `/api/` rather than the unrelated `/api-keys` SPA route. API documentation paths are forwarded too. The same-origin pattern avoids cross-origin CORS requirements. Vite settings are development/build inputs; an environment variable added when starting an already-built Nginx container does not rewrite compiled JavaScript.

## Backend tests with a disposable database

Use PostgreSQL, not SQLite. The schema uses PostgreSQL-specific JSONB/arrays/UUIDs, row locking, and query behavior. Create a dedicated test database once on your local development PostgreSQL service:

```bash
docker compose exec postgres createdb -U relay relay_test
```

Do not point tests at production or a database containing important data. Migrations are applied before test transactions are created. The test suite also includes scenarios that intentionally commit using separate connections.

Example Bash test environment (development-only credentials; adapt them to your database):

```bash
export DATABASE_URL='postgresql+psycopg://relay:relay_dev_password@localhost:5432/relay_test'
export TEST_DATABASE_URL="$DATABASE_URL"
export APP_ENV=test
export ALLOW_LOCAL_RECEIVER=false
export JWT_SECRET='local-test-jwt-secret-at-least-32-characters'
export FERNET_KEY='k4jX9jY7q8L9o1P2r3S4t5U6v7W8x9Y0z1A2b3C4d5E='
cd webhook-relay
python -m alembic upgrade head
python -m pytest -q
```

Equivalent PowerShell environment setup:

```powershell
$env:DATABASE_URL = 'postgresql+psycopg://relay:relay_dev_password@localhost:5432/relay_test'
$env:TEST_DATABASE_URL = $env:DATABASE_URL
$env:APP_ENV = 'test'
$env:ALLOW_LOCAL_RECEIVER = 'false'
$env:JWT_SECRET = 'local-test-jwt-secret-at-least-32-characters'
$env:FERNET_KEY = 'k4jX9jY7q8L9o1P2r3S4t5U6v7W8x9Y0z1A2b3C4d5E='
Set-Location webhook-relay
python -m alembic upgrade head
python -m pytest -q
```

The supplied Fernet value is intentionally a known development key accepted in test mode, not a production secret. Exporting settings avoids surprises from a preexisting working-directory `.env`.

### What fixtures do

`tests/conftest.py` creates a shared test engine, verifies connectivity when a DB fixture is requested, and wraps each `db_session` in an outer transaction. SQLAlchemy `join_transaction_mode='create_savepoint'` lets application commits stay inside that outer transaction. Teardown rolls back normal test changes. Client tests override FastAPI's database dependency and use a fresh FakeRedis with Lua support. Pure logic tests no longer require a database connection solely because they share the same conftest.

Both `DATABASE_URL` and `TEST_DATABASE_URL` should identify the same isolated test database. They serve different purposes: the application imports its Settings URL, while the fixture's engine can use the explicit test URL.

## Frontend checks

From `frontend/`:

```bash
npm run lint
npm test
npm run build
```

`lint` currently means TypeScript checking. Vitest covers the API client, tenant-cache isolation, and one-time secret UI. `build` type-checks and creates `dist/`, which is generated and ignored along with `*.tsbuildinfo`. Use `npm ci` when the lockfile changes.

### Browser smoke test

The test creates a disposable account through the signup UI and requires Redis plus development OTP visibility. Disable real SMTP with the local-only override so tests do not send email.

For a running Docker frontend in PowerShell:

```powershell
Set-Location frontend
$env:PLAYWRIGHT_BASE_URL = 'http://localhost:3000'
$env:PLAYWRIGHT_CHANNEL = 'chrome'
npm run test:e2e
```

For Bash:

```bash
cd frontend
PLAYWRIGHT_BASE_URL=http://localhost:3000 PLAYWRIGHT_CHANNEL=chrome npm run test:e2e
```

If no supported browser is installed, install the Playwright browser with `npx playwright install chromium` and omit `PLAYWRIGHT_CHANNEL`. Without `PLAYWRIGHT_BASE_URL`, Playwright starts/reuses Vite on port 5173. With a URL, it targets the existing site without starting another server.

Browser smoke coverage includes signup, OTP, automatic login, endpoint creation, secret reveal, and table confirmation. Responsive page checks and real worker/signature verification complement it; a single happy-path browser test is not a complete accessibility/security audit.

## Database migrations

From `webhook-relay/`, with the intended database URL:

```bash
python -m alembic current
python -m alembic upgrade head
python -m alembic revision --autogenerate -m "describe schema change"
```

Review generated SQL/revisions before applying them. Keep the existing migration chain for fresh deployments. Back up data and the matching Fernet key before production upgrades. Do not use schema auto-creation as a replacement for versioned migrations.

## CI

The active workflow is `.github/workflows/ci.yml` at the repository root. It installs the Python dependencies, starts PostgreSQL 16, applies migrations, and runs the backend suite. Separate jobs install/test/build the frontend and validate backend/frontend Docker builds plus production Compose syntax.

Playwright browser tests are run explicitly against a development stack; the current CI workflow does not start the full stack for them. There is no active nested backend-only CI workflow.

## Housekeeping and cleanup boundaries

Generated `dist/`, compiler/test caches, screenshots, old database test clusters, downloaded temporary tools, and benchmark output are not source. The repository ignores them. Preserve:

- the lockfile and Python requirements;
- every applied Alembic revision;
- real `.env` files and the original Fernet key;
- Docker named data volumes;
- installed dependencies if you expect local commands to work immediately.

This checkout's `.venv` uses an interpreter under `.cache/python/`; deleting that interpreter would break that local environment. It is retained even though unrelated scratch artifacts are removed. A future clean checkout can create a normal venv using an installed Python instead.

Do not run a blanket recursive cleanup over the project, `.git`, environment files, or Docker volumes. See the [file reference](FILE_REFERENCE.md#consolidation-performed) for the specific redundancies removed and [deployment](../DEPLOYMENT.md) for data-safe operational procedures.
