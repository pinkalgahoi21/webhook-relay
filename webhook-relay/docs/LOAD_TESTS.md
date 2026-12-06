# Demo and benchmark guide

This guide describes the maintained tools, not a promise of production throughput. Historical notes mixed workstation-specific numbers, cloud prices, and proposed indexes with measured results; the current guides intentionally avoid carrying those claims forward as current facts.

## Use a disposable local stack

The tools create synthetic accounts, keys, events, and deliveries. The demo changes the mock receiver and breaker state. The claim benchmark can claim due delivery rows, so it must never run against production or a shared database containing important work.

Use a separate Compose project/database, make host ports available, and ensure the host Python `DATABASE_URL` points to that exact database. Use the root configuration template. The mock receiver/local-destination relaxation must be enabled; it is not allowed in production.

From the repository root, start the local demo setup:

```bash
docker compose -f docker-compose.yml -f docker-compose.local.yml -f docker-compose.demo.yml up -d --build --wait
```

The local override disables real SMTP; the demo override gives the worker short retry delays. Neither override belongs in a production launch. If another project is already listening on these ports, stop it or use an explicit port override. Keep the same Compose project name in every command.

## Interactive walkthrough

Activate a Python environment with the backend development requirements, then run from the repository root:

```bash
python webhook-relay/scripts/demo.py --api-url http://localhost:8000 --receiver-url http://localhost:8080
```

The default registered destination is `http://mock-receiver:8080/webhook`, resolved on the Docker network. The script inspects the root Compose worker, creates a disposable tenant/key/endpoint, ingests events, observes signed delivery traffic, simulates outages, inspects retries/breakers, replays failed work, and reads metrics. Some later inspection uses direct database/Redis helpers, so use matching host settings rather than pointing only the HTTP URL at an unrelated environment.

For an already-running named project such as the local preview, set `COMPOSE_PROJECT_NAME=relay-ui-review` in the shell before invoking the tool. Docker's CLI must be on that shell's PATH. `--wait-cooldown` waits for the real breaker open interval instead of the default local shortcut that clears breaker state. The API and worker must actually be configured for local receiver access; changing a client-side setting cannot relax a running server's protection.

The script has bounded polling windows. Unusually slow machines, pending historical work, default long retry delays, or a different Compose project can cause the demonstration to time out even when the service is otherwise operating correctly. Inspect the actual delivery and worker logs rather than treating demonstration text as an SLA.

## Load-test runner

Run from the repository root with a host Python environment and database URL matching the disposable stack:

```bash
python webhook-relay/scripts/load_test.py --api-url http://localhost:8000 --requests 100 --concurrency 10 --skip-e2e
```

To include the mock-receiver phase and choose the generated report path:

```bash
python webhook-relay/scripts/load_test.py --api-url http://localhost:8000 --requests 100 --concurrency 10 --e2e-deliveries 100 --output artifacts/local-benchmark.md
```

Flags:

- `--api-url`: direct API base, default localhost:8000.
- `--requests`: attempted ingestion workload size.
- `--concurrency`: maximum concurrent client requests used by applicable phases.
- `--e2e-deliveries`: requested end-to-end workload size.
- `--skip-e2e`: omit the real mock-receiver dispatch phase.
- `--output`: generated Markdown report. Default is the repository's `artifacts/load-tests.md`, independent of the invocation directory.

Reports contain timestamp/platform metadata and the current measured result objects. They no longer overwrite this guide, invent host specifications, or assert prices or capacity limits. `artifacts/` is ignored by Git; deliberately retain a report with its full environment details when you need a reproducible performance record.

## Interpret the phases separately

**Ingestion** measures client-observed API response times and attempted request throughput. Authentication, Redis limits, subscription fan-out, database work, and client concurrency all contribute. Inspect `status_codes`; 429s or failed requests are not successfully accepted events. The default limiter is 100 requests/key/60 seconds, so a larger load needs an intentional test-only configuration or must be interpreted as a rate-limit workload.

**Idempotency replay** measures equal duplicate requests using the existing tenant/key records and idempotency constraint. It is not a Redis payload cache. The runner uses separate keys to avoid conflating one phase's rate bucket with another's.

**Database claiming** measures selected queue operations. Background workers, seeded row counts, due times, and connection contention affect the result. Do not compare it directly to outgoing network throughput or claim it proves a production capacity bound.

**End-to-end delivery** includes ingestion, scheduling/polling, claiming, HTTP dispatch, and result persistence. Inspect `succeeded_count` against `total_deliveries` to detect incomplete work. The attempt-duration percentiles only describe individual HTTP attempts, not full time from ingestion to final delivery. A local healthy mock receiver is much faster and more predictable than many public receivers.

Record CPU/RAM, operating system, Docker limits, image/dependency versions, database settings/storage, Redis settings, worker configuration, response latency, fan-out per event, error distribution, and competing workloads alongside measurements. Bottlenecks require evidence rather than assumptions from throughput alone.

## Functional validation versus benchmarking

The backend integration suite, frontend unit tests, browser smoke flow, and a real signed local webhook delivery validate behavior. They do not determine a supported requests-per-second capacity. Follow [development/testing](../../docs/DEVELOPMENT.md) to reproduce those checks and [architecture decisions](DECISIONS.md) to understand the tradeoffs.
