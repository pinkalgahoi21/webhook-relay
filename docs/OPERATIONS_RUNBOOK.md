# Operations & Observability Runbook

Practical SRE reference for operating, monitoring, and troubleshooting **Webhook Relay** in production.

---

## 1. Confirmed Observability Signals & Current Gaps

### Implemented Endpoints & Metrics

| Signal | Location / Metric Name | What It Tells You |
|---|---|---|
| API liveness & DB/Redis readiness | `GET /health` (API `:8000`) | Returns HTTP `200` (`{"status":"ok","db":"ok","redis":"ok"}`), `200` with `redis: "degraded"`, or `503` when Postgres is unreachable. |
| Ingestion count | `events_ingested_total{event_type,status}` (API `/metrics`) | Event intake rate and duplicate/conflict/acceptance mix (event types capped at `100` labels; overflow grouped under `"other"`). |
| Delivery dispatch count | `deliveries_dispatched_total{status}` (Worker `:9100/metrics`) | Outbound delivery outcomes (`success`, `failure`, `circuit_open`, `ssrf_blocked`). |
| Delivery HTTP latency | `delivery_duration_seconds` (Worker `:9100/metrics`) | Histogram of outbound HTTP request latency. |
| Pending delivery count | `delivery_queue_depth` (API `/metrics`) | Total rows with `deliveries.status = 'pending'` (note: includes `disabled` endpoints). |
| Worker liveness timestamp | `worker_last_completed_cycle_timestamp_seconds` (Worker `:9100/metrics`) | Unix epoch updated at the end of every worker poll cycle (including empty polls). |
| Structured logs | Container `stdout` (`structlog`) | JSON logs with automatic redaction of sensitive keys (`secret`, `password`, `token`, `api_key`). |

### Known Observability Gaps (Not Currently Exported by App Metrics)

These conditions **cannot** be alerted solely from built-in Prometheus counters today and require direct SQL or host/container monitoring:

- **Eligible-only backlog vs. disabled endpoints:** `delivery_queue_depth` counts `pending` rows on `disabled` endpoints alongside active work.
- **Oldest eligible work age & expired leases:** Must be queried directly from PostgreSQL (`deliveries.next_attempt_at`, `deliveries.lease_until`).
- **Tenant-level queue dominance:** No per-account queue depth gauge exists.
- **Circuit-breaker open count across workers:** Circuit breaker state lives in Redis (`breaker:<endpoint_id>:...`) and via `GET /endpoints`.
- **SQLAlchemy pool checkout wait & worker RSS/CPU:** Monitor via PostgreSQL `pg_stat_activity` / `pg_stat_statements` and container cgroup metrics (`docker stats` / cAdvisor).

### Direct Operator SQL Queries

```sql
-- Active eligible backlog & oldest due age
SELECT count(*) AS eligible_due,
       min(d.next_attempt_at) AS oldest_due_at,
       now() - min(d.next_attempt_at) AS max_due_lag
FROM deliveries d
JOIN endpoints e ON d.endpoint_id = e.id
WHERE e.status = 'active' AND d.status = 'pending' AND d.next_attempt_at <= now();

-- Expired in-flight leases (stuck or crashed workers)
SELECT count(*) AS expired_in_flight
FROM deliveries
WHERE status = 'in_flight' AND lease_until < now();

-- Active DB connections by state
SELECT state, count(*) FROM pg_stat_activity GROUP BY state;
```

---

## 2. Incident & Operational Procedures

### A. Subscriber Outage
1. Check `deliveries_dispatched_total{status="circuit_open"}` or dashboard endpoint status (`GET /endpoints` shows live Redis breaker state).
2. Confirm failures are due to the remote subscriber (`delivery_attempts.response_status` / `error`) rather than local DNS/egress.
3. Let exponential backoff + circuit breaker defer deliveries automatically (`BREAKER_OPEN_SECONDS`, default `60 s`); do **not** delete the endpoint unless retiring it permanently (deleting an endpoint cascades history).
4. Once the subscriber recovers, inspect exhausted deliveries (`status = 'dead'`) and trigger targeted manual replay (`POST /deliveries/{id}/replay`).

### B. PostgreSQL Outage
1. `GET /health` returns HTTP `503`. `POST /events` and worker claims fail cleanly; no partially committed events exist.
2. Do **not** switch DNS or run migrations until Postgres health returns (`pg_isready`).
3. Verify Postgres logs and disk space before restarting `postgres`. Confirm `alembic current` matches expected head.
4. Resume `api` and `worker`. Workers automatically pick up due `pending` rows and reclaim expired `in_flight` leases once `lease_until < now()`.

### C. Redis Outage / Degradation
1. `GET /health` returns HTTP `200` with `"redis": "degraded"`.
2. **Expected impact:**
   - Event ingestion (`POST /events`) and worker delivery **continue (fail open)** without rate limiting or circuit breaking.
   - Dashboard login (`POST /auth/login`) and signup OTP endpoints **fail closed (`HTTP 503`)** until Redis recovers.
3. Restore or restart `redis` (Redis is ephemeral; do not flush only unless intentionally clearing rate/breaker windows).

### D. Worker Crash / Stall
1. Alert condition: `time() - worker_last_completed_cycle_timestamp_seconds > 60` or container health check failure.
2. Inspect `docker compose logs --tail 200 worker` for child process errors, DB pool exhaustion, or OOM kills (`docker inspect --format '{{.State.OOMKilled}}' <worker>`).
3. Restart worker (`docker compose up -d --no-deps worker`). Any `in_flight` rows claimed by the crashed worker automatically become claimable once `lease_until` passes; `claim_token` fencing prevents stale updates if an orphaned process returns late.

### E. Queue Overload
1. Check eligible backlog SQL query above and per-tenant event/delivery share (`SELECT account_id, count(*) ...`).
2. Scale stateless workers horizontally without colliding metrics ports:
   ```bash
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --scale worker=4 --no-recreate postgres redis api
   ```
3. Verify Postgres `max_connections` headroom (`(worker_replicas * pool_size) + api_connections < max_connections`).
4. Lower noisy client limits or temporarily disable runaway test endpoints if a single tenant is saturating shared worker slots.

### F. Dead Delivery Investigation & Manual Replay
1. Filter `GET /deliveries?status=dead` or open **Deliveries -> Dead** in the dashboard.
2. Inspect attempt history (`GET /deliveries/{id}/attempts`) to verify root cause (`response_status`, `error`, timestamps).
3. Confirm with the subscriber owner that the target URL is healthy and deduplicating by `X-Webhook-Id`.
4. Trigger replay via dashboard button or `POST /deliveries/{id}/replay`. Replay resets `attempt_count` to `0`, clears `claim_token`/`lease_until`, preserves existing `delivery_attempts` audit rows, and schedules immediate dispatch.

### G. Signing-Secret Compromise
1. **Immediate containment:** Disable trust in the compromised `whsec_...` secret at the receiving subscriber immediately.
2. Disable the compromised endpoint in Webhook Relay (`PATCH /endpoints/{id}` with `status: "disabled"`) — note that already-claimed `in_flight` requests may still finish one last send.
3. Create a replacement endpoint (`POST /endpoints`) with the same subscriptions, store its new one-time `whsec_...` secret securely at the subscriber, and verify delivery before deleting or retiring the old endpoint.

### H. Backup & Restoration
Follow [BACKUP_RESTORE.md](BACKUP_RESTORE.md).

### I. Safe Deployment & Rollback
1. Back up PostgreSQL first (see [BACKUP_RESTORE.md](BACKUP_RESTORE.md)). Never run `docker compose down -v`.
2. Preserve `.env` (`FERNET_KEY`, `JWT_SECRET`, `POSTGRES_PASSWORD`).
3. If deploying schema migrations that change worker ownership columns (such as `f11d90a85b73`), drain and stop **all** worker replicas before applying migrations and starting updated API/worker images.
4. Roll back carefully: an older container image cannot run against a forward-incompatible schema change; restore the matching pre-migration DB snapshot if rolling back across breaking schema changes.
