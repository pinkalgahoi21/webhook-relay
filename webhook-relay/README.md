# Backend workspace

This directory contains the FastAPI API, PostgreSQL models, webhook delivery worker, Alembic migrations, mock receiver, and Python tests.

The supported Docker stack is defined in the **repository root**, not in this directory:

```bash
cd ..
docker compose up -d --build --wait
```

Read these maintained guides:

- [Project guide](../docs/PROJECT_GUIDE.md): end-to-end flows, persistence, worker behavior, security, configuration, and limitations.
- [File reference](../docs/FILE_REFERENCE.md#backend-application): every backend module and migration.
- [Development](../docs/DEVELOPMENT.md): Python environment, database setup, migrations, test isolation, and worker execution.
- [API integration](../docs/API.md): endpoint contracts and receiver verification.
- [Deployment](../DEPLOYMENT.md): root Compose production setup and operations.
- [Architecture decisions](docs/DECISIONS.md): design rationale.
- [Demos and benchmarks](docs/LOAD_TESTS.md): tools, prerequisites, and measurement limits.

For host Python development, install `requirements-dev.txt`, provide a reachable PostgreSQL `DATABASE_URL` and valid `FERNET_KEY`, then run the following **from this directory**:

```bash
python -m alembic upgrade head
python -m uvicorn app.main:app --reload --port 8000
```

Start `python -m app.worker` in a second terminal with the same settings. A module-level `Settings()` instance loads `.env` relative to the process working directory. Use exported environment variables or a local backend `.env` copied from the shared root template. Do not overwrite an existing file of secrets.
