# Backup & Restoration Guide

This runbook documents how to take consistent PostgreSQL backups for **Webhook Relay**, restore them cleanly, manage external encryption and Redis state, and handle duplicate-delivery risks after snapshot rollback.

---

## 1. What Must Be Backed Up Together

PostgreSQL is the single source of truth for accounts, API keys, endpoints, events, deliveries, and delivery attempts. However, a database dump alone is **insufficient** to restore a working service:

| Component | Required at Restore? | Notes |
|---|---|---|
| **PostgreSQL database** | **Yes** | Contains all durable records and Alembic schema revision (`alembic_version`). |
| **`FERNET_KEY`** | **Yes (mandatory)** | Stored in `.env` / secret manager, **never** inside the database. Encrypts `endpoints.secret_encrypted`. Losing or rotating it permanently renders stored endpoint signing secrets undecryptable. |
| **`JWT_SECRET`** | **Yes** | Required for signing/verifying dashboard tokens. Changing it logs out all dashboard users. |
| **Redis** | **No (ephemeral)** | Rate-limit windows, login quotas, circuit-breaker counters, and active signup OTPs (`600 s` TTL) live in Redis. On restart with empty Redis: API ingestion and worker delivery **fail open**; `POST /auth/login` and OTP verification **fail closed (`HTTP 503`)** until Redis is reachable; previously open circuit breakers reset to `closed`. |

---

## 2. Taking a Consistent PostgreSQL Backup

Use `pg_dump` in custom format (`-Fc`), which creates an MVCC repeatable-read snapshot without blocking concurrent readers or writers (`--no-owner --no-acl` keeps restores portable across environments):

```bash
# 1. Record current Alembic revision & DB size before dumping
docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "SELECT version_num FROM alembic_version; SELECT pg_database_size(current_database());"

# 2. Create custom-format dump on host with timestamp & checksum
BACKUP_FILE="relay_backup_$(date -u +%Y%m%dT%H%M%SZ).dump"
docker compose exec -T postgres pg_dump \
  --format=custom --no-owner --no-acl \
  -U "${POSTGRES_USER:-relay}" -d "${POSTGRES_DB:-relay}" > "$BACKUP_FILE"

sha256sum "$BACKUP_FILE"
```

* Ensure no schema migration (`alembic upgrade`) is running while `pg_dump` runs, as DDL acquires stronger locks.
* Store `$BACKUP_FILE` **outside** the repository alongside a securely encrypted backup of `FERNET_KEY`.

---

## 3. Restoring into a Clean Database

Always restore into a fresh `template0` database first, verify schema and data integrity, and only then attach API/worker processes:

```bash
# 1. Stop writers (API & workers) targeting the destination DB before cutover
docker compose stop api worker

# 2. Create a clean destination database from template0
docker compose exec -T postgres createdb --template=template0 -U "${POSTGRES_USER:-relay}" relay_restored

# 3. Restore atomically inside a single transaction
docker compose exec -T postgres pg_restore \
  --exit-on-error --single-transaction --no-owner --no-acl \
  -U "${POSTGRES_USER:-relay}" -d relay_restored < "$BACKUP_FILE"
```

### Post-Restore Integrity Verification

Run these read-only checks before starting workers:

```sql
-- 1. Confirm Alembic head matches application release
SELECT version_num FROM alembic_version;

-- 2. Verify table row counts
SELECT 'accounts' AS tbl, count(*) FROM accounts
UNION ALL SELECT 'api_keys', count(*) FROM api_keys
UNION ALL SELECT 'endpoints', count(*) FROM endpoints
UNION ALL SELECT 'events', count(*) FROM events
UNION ALL SELECT 'deliveries', count(*) FROM deliveries
UNION ALL SELECT 'delivery_attempts', count(*) FROM delivery_attempts;

-- 3. Check for orphaned or cross-tenant delivery references (must return 0)
SELECT count(*) AS invalid_deliveries
FROM deliveries d
LEFT JOIN endpoints p ON d.endpoint_id = p.id
LEFT JOIN events e ON d.event_id = e.id
WHERE p.id IS NULL OR e.id IS NULL OR e.account_id <> p.account_id;
```

Also verify that `FERNET_KEY` matches by starting a single read-only check or API health probe (`GET /health`) and confirming active endpoints decrypt without `InvalidToken` errors before scaling workers back up.

---

## 4. Disaster Recovery Limitation: Older-Snapshot Duplicate Delivery

Restoring an older PostgreSQL backup **can re-transmit already completed webhooks**:

1. Event `E` is accepted and queued (`deliveries.status = 'pending'`).
2. Backup `B` captures `deliveries.status = 'pending'`.
3. Before the failure/cutover, the live relay delivers `E` with `X-Webhook-Id: D`, and the subscriber commits its business effect.
4. Backup `B` is restored. In the restored DB, delivery `D` is once again `pending` (the relay has no knowledge of deliveries committed after snapshot `B`).
5. Resumed workers transmit `X-Webhook-Id: D` again.

**Why lease fencing & producer idempotency cannot stop this:** Claim tokens (`deliveries.claim_token`) and idempotency keys (`events(account_id, idempotency_key)`) govern state known inside PostgreSQL. Rewinding PostgreSQL rewinds its durable state.

**Mitigation:** Subscribers must maintain a transactional idempotent inbox keyed on verified `X-Webhook-Id` across at least the maximum backup/RPO window (see [SIGNATURE_PROTOCOL.md](SIGNATURE_PROTOCOL.md)).

*(Note: Local test runs in isolated fixtures are functional rehearsals, not production RTO or RPO guarantees. Always rehearse restore duration against representative production dataset sizes.)*
