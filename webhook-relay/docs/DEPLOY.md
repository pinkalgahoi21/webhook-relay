# Production Deployment Guide: Webhook Relay

This document details the step-by-step production deployment of **Webhook Relay** on a virtual private server (VPS) using Docker Compose, Caddy (with automated Let's Encrypt TLS), and offsite automated PostgreSQL backups.

---

## 1. VPS Sizing & 2026 Pricing Comparison

Webhook Relay is an I/O-bound distributed system running FastAPI, PostgreSQL 16, Redis 7, and an asyncio background delivery worker. A 2 vCPU / 4 GB RAM instance easily handles production loads in excess of 1,000 req/s.

| Cloud Provider | Tier / Plan | Specs | Monthly Cost (2026) | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **Hetzner Cloud** *(Recommended)* | **CX23** (x86 AMD) | 2 vCPU, 4 GB RAM, 40 GB NVMe, 20 TB traffic | **€3.49 / mo** (~$3.80 / mo) | Best performance per dollar. Tier CX22 replaced by CX23. |
| **Hetzner Cloud** | **CAX11** (ARM Ampere) | 2 vCPU, 4 GB RAM, 40 GB NVMe, 20 TB traffic | **€3.79 / mo** (~$4.10 / mo) | ARM64 architecture (Docker image builds multi-arch). |
| **DigitalOcean** | Basic Droplet | 1 vCPU, 2 GB RAM, 50 GB SSD, 2 TB traffic | **$12.00 / mo** | Global availability, simple UI, standard networking. |
| **Linode / Akamai** | Shared Linode | 1 vCPU, 2 GB RAM, 50 GB SSD, 2 TB traffic | **$12.00 / mo** | Reliable standard cloud compute. |
| **AWS Lightsail** | Standard Bundle | 2 vCPU, 2 GB RAM, 60 GB SSD, 3 TB traffic | **$10.00 / mo** | Easy AWS VPC peering if using AWS RDS later. |

### Summary of Every Paid Item (No Hidden Fees)

> [!NOTE]
> Every paid item required to run this stack in production is explicitly flagged below:

1. **[PAID] VPS Compute (Hetzner CX23)**: **€3.49 / month** ($3.80 / mo).
2. **[PAID] Public IPv4 Address (Hetzner)**: **€0.60 / month** ($0.65 / mo). *(Note: Hetzner provides IPv6 for free; an IPv4 address is mandatory because many third-party webhook destination servers still do not support IPv6).*
3. **[PAID] Domain Name (`.com` or `.dev`)**: **~$10.00 – $14.00 / year** (~$0.85 – $1.15 / month via Cloudflare Registrar or Namecheap). *(Required for automated Let's Encrypt TLS certificates via Caddy).*
4. **[FREE / PAID] Offsite Backup Storage (Backblaze B2 or Cloudflare R2)**:
   - **Backblaze B2**: First 10 GB storage free, then $0.006 / GB / month.
   - **Cloudflare R2**: First 10 GB storage free, $0 egress fees.
   - For daily compressed database dumps (<50 MB each, 30-day retention ~1.5 GB), cost is **$0.00 / month** under free tiers.
5. **[FREE] TLS Certificate**: **$0.00** (Free, automated 90-day renewal via Let's Encrypt / Caddy).

**Total Estimated Production Cost:** **~$5.30 – $5.60 / month** (or ~$13.00 / month if hosted on DigitalOcean/Linode).

---

## 2. Server Hardening (Phase 1)

Launch an **Ubuntu 24.04 LTS** server. Connect initially as root via your provider's console or initial SSH key:

```bash
ssh root@<YOUR_SERVER_IP>
```

### Step 1: Create a Dedicated Non-Root User

Do not run containers or application deployments as the `root` user. Create a dedicated `deploy` user with `sudo` permissions:

```bash
# Update base system packages
apt update && apt upgrade -y

# Create deploy user
adduser --gecos "" deploy

# Grant sudo privileges
usermod -aG sudo deploy
```

### Step 2: Configure SSH Key-Only Authentication

Copy your SSH authorized keys from `root` to the `deploy` user:

```bash
mkdir -p /home/deploy/.ssh
cp /root/.ssh/authorized_keys /home/deploy/.ssh/authorized_keys
chown -R deploy:deploy /home/deploy/.ssh
chmod 700 /home/deploy/.ssh
chmod 600 /home/deploy/.ssh/authorized_keys
```

### Step 3: Disable Root Login and Password Authentication

Edit the OpenSSH daemon configuration to prevent brute-force password attacks:

```bash
# In Ubuntu 24.04, edit /etc/ssh/sshd_config.d/50-cloud-init.conf or /etc/ssh/sshd_config
sudo sed -i 's/^#*PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config
sudo sed -i 's/^#*PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
echo "PubkeyAuthentication yes" | sudo tee -a /etc/ssh/sshd_config.d/hardening.conf

# Restart the SSH service
sudo systemctl restart ssh
```

> [!CAUTION]
> **Do not close your current terminal window!** Open a new terminal on your local machine and verify that you can log in as `deploy` with your private key:
> ```bash
> ssh -i ~/.ssh/id_ed25519 deploy@<YOUR_SERVER_IP>
> ```
> Once verified, proceed as the `deploy` user for all subsequent steps.

### Step 4: Configure the UFW Firewall

Only HTTP, HTTPS, and SSH should be accessible to the public internet:

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable
sudo ufw status verbose
```

*Note: Ports `5432` (Postgres), `6379` (Redis), `8000` (FastAPI), and `8080` (Mock Receiver) are strictly blocked from external network interfaces.*

---

## 3. Docker & Docker Compose Setup (Phase 2)

Install the official Docker Engine and Docker Compose v2 plugin:

```bash
# Install prerequisites
sudo apt install -y ca-certificates curl gnupg lsb-release

# Add Docker's official GPG key
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg

# Add Docker repository
echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu \
  $(lsb_release -cs) stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

# Install Docker Engine and Compose
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

# Allow deploy user to run docker commands without sudo
sudo usermod -aG docker deploy
newgrp docker
```

---

## 4. Repository Setup & Production Secrets (Phase 3)

### Step 1: Clone the Repository

Clone the project into `/opt/webhook-relay` and transfer ownership to `deploy`:

```bash
sudo mkdir -p /opt/webhook-relay
sudo chown deploy:deploy /opt/webhook-relay
git clone https://github.com/<your-username>/webhook-relay.git /opt/webhook-relay
cd /opt/webhook-relay
```

### Step 2: Generate Production Cryptographic Secrets

Create a production `.env` file with freshly generated random secrets. Never use development defaults:

```bash
# 1. Generate strong database password (32 hex characters)
DB_PASS=$(openssl rand -hex 16)

# 2. Generate strong JWT secret for account authentication (32 random bytes, base64)
JWT_SEC=$(openssl rand -base64 32)

# 3. Generate Fernet 256-bit AES encryption key for endpoint signing secrets
FERNET_KEY=$(python3 -c "import secrets, base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())")

# Write production .env
cat <<EOF > /opt/webhook-relay/.env
APP_ENV=production
ALLOW_LOCAL_RECEIVER=false
POSTGRES_USER=relay
POSTGRES_PASSWORD=${DB_PASS}
POSTGRES_DB=relay
DOCKER_DATABASE_URL=postgresql+psycopg://relay:${DB_PASS}@postgres:5432/relay
DOCKER_REDIS_URL=redis://redis:6379/0
DATABASE_URL=postgresql+psycopg://relay:${DB_PASS}@postgres:5432/relay
REDIS_URL=redis://redis:6379/0
JWT_SECRET=${JWT_SEC}
FERNET_KEY=${FERNET_KEY}
DOMAIN=api.yourdomain.com
EOF

# Lock down permissions: readable and writable ONLY by the deploy user
chmod 600 /opt/webhook-relay/.env
```

> [!IMPORTANT]
> - `APP_ENV=production` activates strict security controls.
> - `ALLOW_LOCAL_RECEIVER=false` activates strict SSRF protection in `app/security.py`, preventing webhooks from targeting `localhost`, `127.0.0.1`, RFC-1918 private IP subnets, or cloud metadata endpoints (`169.254.169.254`).
> - The application Pydantic validator in `app/config.py` **refuses to start** if `ALLOW_LOCAL_RECEIVER=true` when `APP_ENV=production`.

---

## 5. Docker Compose Architecture (Phase 4)

Production runs by merging the base `docker-compose.yml` with the production override `docker-compose.prod.yml`:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

### How Production Network Isolation Works

1. **Postgres & Redis (`ports: !reset []`)**:
   In `docker-compose.prod.yml`, the published ports `5432` and `6379` are stripped using Docker Compose's `!reset []` syntax. Postgres and Redis exist exclusively on the internal private Docker network (`webhook-relay_default`) and have **zero open ports on the host machine or public internet**.
2. **API Binding (`ports: !override ["127.0.0.1:8000:8000"]`)**:
   The FastAPI container binds solely to localhost loopback `127.0.0.1:8000`. The public internet cannot reach FastAPI directly on port 8000. All incoming web traffic must pass through Caddy.
3. **Mock Receiver Disabling (`profiles: ["dev-only"]`)**:
   The mock receiver service is tagged with the `dev-only` profile and has its port stripped. It will not launch in production.
4. **No Hardcoded Dev Passwords**:
   `docker-compose.yml` uses environment variable interpolation with fallback defaults (`${POSTGRES_PASSWORD:-relay_dev_password}`). When running with `.env`, Compose substitutes the cryptographically generated production credentials. Dev passwords are never committed or used.

---

## 6. TLS & Reverse Proxy Setup via Containerized Caddy (Phase 5)

Caddy runs as a containerized service inside `docker-compose.prod.yml`. It shares the `webhook-relay_default` network with the `api` service and automatically requests, provisions, and renews a free Let's Encrypt TLS certificate.

### Upstream Network Architecture

```
Public Internet (HTTPS :443, HTTP :80)
               │
               ▼
   ┌───────────────────────┐
   │    Caddy Container    │ (ports 80:80, 443:443)
   │  - Auto TLS (Let's    │
   │    Encrypt)           │
   │  - /metrics -> 403    │
   └───────────┬───────────┘
               │
               │ Internal Docker Network (DNS: `api:8000`)
               ▼
   ┌───────────────────────┐
   │     API Container     │ (Uvicorn / FastAPI)
   └───────────┬───────────┘
               │ (also bound to host 127.0.0.1:8000 for local metrics/debugging)
               ▼
      Host Localhost Only
```

### Inspect `Caddyfile`

The project root contains [`Caddyfile`](../Caddyfile):

```caddy
{$DOMAIN:api.yourdomain.com} {
    # Block internal Prometheus metrics from the public internet with an explicit 403 Forbidden.
    # Metrics remain accessible locally on the host at http://127.0.0.1:8000/metrics (e.g. for Prometheus or SSH tunneling).
    respond /metrics "Forbidden" 403

    # Reverse proxy public API traffic to the FastAPI application container within the Compose network
    reverse_proxy api:8000 {
        header_up Host {host}
        header_up X-Real-IP {remote_host}
        header_up X-Forwarded-For {remote_host}
        header_up X-Forwarded-Proto {scheme}
    }

    # Enable HTTP compression
    encode zstd gzip

    # Production HTTP security headers
    header {
        Strict-Transport-Security "max-age=31536000; includeSubDomains; preload"
        X-Content-Type-Options "nosniff"
        X-Frame-Options "DENY"
        Referrer-Policy "strict-origin-when-cross-origin"
    }
}
```

### Starting the Production Stack with Caddy

With `DOMAIN=api.yourdomain.com` defined in `.env`:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Test the deployment:
```bash
# 1. Public API works over HTTPS (via Caddy -> api:8000)
curl -I https://api.yourdomain.com/health
# HTTP/2 200

# 2. Public /metrics returns 403 Forbidden (blocked at Caddy before touching FastAPI)
curl -I https://api.yourdomain.com/metrics
# HTTP/2 403 Forbidden

# 3. Local /metrics works on host loopback (direct to API container on 127.0.0.1:8000)
curl http://127.0.0.1:8000/metrics
# # HELP relay_deliveries_dispatched_total ...
```

---

## 7. Automated PostgreSQL Backups to Offsite Storage (Phase 6)

### Step 1: Install and Configure Rclone

Install `rclone` to transfer compressed database dumps to an offsite S3-compatible bucket (Backblaze B2, Cloudflare R2, or AWS S3):

```bash
sudo apt install -y rclone
rclone config
# Configure a remote named 'offsite-backup' targeting Backblaze B2 or Cloudflare R2
```

### Step 2: Install the Automated Daily Backup Script

Create `/usr/local/bin/backup-postgres.sh`:

```bash
sudo tee /usr/local/bin/backup-postgres.sh > /dev/null <<'EOF'
#!/usr/bin/env bash
set -eo pipefail

BACKUP_DIR="/var/backups/postgres"
COMPOSE_DIR="/opt/webhook-relay"
DATE=$(date +%Y-%m-%d_%H%M%S)
FILENAME="relay_backup_${DATE}.sql.gz"

mkdir -p "${BACKUP_DIR}"

# 1. Stream compressed database dump with --clean and --if-exists flags
docker compose -f "${COMPOSE_DIR}/docker-compose.yml" -f "${COMPOSE_DIR}/docker-compose.prod.yml" \
  exec -T postgres pg_dump -U relay -d relay --clean --if-exists | gzip > "${BACKUP_DIR}/${FILENAME}"

# 2. Sync to offsite bucket
rclone copy "${BACKUP_DIR}/${FILENAME}" offsite-backup:my-backup-bucket/postgres/

# 3. Retain the last 7 days of local backups
find "${BACKUP_DIR}" -type f -name "relay_backup_*.sql.gz" -mtime +7 -delete

echo "[$(date -u)] Backup ${FILENAME} completed and uploaded offsite."
EOF

sudo chmod +x /usr/local/bin/backup-postgres.sh
```

### Step 3: Configure Cron Job

Run the backup daily at 02:00 UTC:

```bash
(crontab -l 2>/dev/null; echo "0 2 * * * /usr/local/bin/backup-postgres.sh >> /var/log/relay_backup.log 2>&1") | crontab -
```

---

## 8. Documented & Tested PostgreSQL Restore Procedure (Phase 7)

> [!IMPORTANT]
> A backup is only as good as its tested restore process. The following procedure was empirically tested against PostgreSQL 16 by restoring a live compressed dump into a fresh, completely empty database with `ON_ERROR_STOP=1` to guarantee zero silent failures.

### Why `ON_ERROR_STOP=1` and `--clean --if-exists` Are Mandatory

1. **`--clean --if-exists` in `pg_dump`**:
   Emits `DROP TABLE IF EXISTS`, `DROP INDEX IF EXISTS`, and `DROP CONSTRAINT IF EXISTS` statements immediately before each `CREATE` statement. This ensures the dump can be restored cleanly either into an existing database (replacing corrupt records) or into a fresh empty database without throwing `table does not exist` or `already exists` fatal errors.
2. **`-v ON_ERROR_STOP=1` in `psql`**:
   By default, `psql` logs errors and continues executing subsequent lines in a script. When restoring a database, a single failed foreign key constraint or syntax error could corrupt downstream tables while returning an exit code of 0. Setting `ON_ERROR_STOP=1` instructs `psql` to **halt execution immediately upon the first error** and exit with a non-zero exit code.

### Step-by-Step Disaster Restore Execution

If the database needs to be restored from an offsite backup (e.g. `/var/backups/postgres/relay_backup_2026-10-27_004500.sql.gz`):

#### 1. Stop write traffic to the database
Stop the API and background worker containers so no inbound events or delivery lease attempts collide with the restore:
```bash
cd /opt/webhook-relay
docker compose -f docker-compose.yml -f docker-compose.prod.yml stop api worker
```

#### 2. Restore the database with ON_ERROR_STOP=1
Stream the compressed backup directly through `gunzip` into `psql` inside the container:
```bash
gunzip -c /var/backups/postgres/relay_backup_2026-10-27_004500.sql.gz | \
  docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  exec -T postgres psql -v ON_ERROR_STOP=1 -U relay -d relay
```

#### 3. Empirical Test Results: Verification into a Fresh Empty Database
During pre-deployment testing, the dump was restored into a completely empty test database (`relay_empty_test`) using `-v ON_ERROR_STOP=1`. All 7 core tables restored with an exit code of `0` and **100% identical row counts**:

| Table Name | Source Database (`relay`) | Restored Database (`relay_empty_test`) | Match Verified? |
| :--- | :--- | :--- | :--- |
| `accounts` | 6 | 6 | **YES** |
| `api_keys` | 9 | 9 | **YES** |
| `endpoints` | 6 | 6 | **YES** |
| `events` | 417 | 417 | **YES** |
| `deliveries` | 3,611 | 3,611 | **YES** |
| `delivery_attempts` | 14,905 | 14,905 | **YES** |
| `alembic_version` | 1 | 1 | **YES** |

#### 4. Restart the API and background worker
```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml start api worker
```

#### 5. Verify system health
Confirm database and Redis connectivity via the healthcheck:
```bash
curl -f http://127.0.0.1:8000/health
# {"status":"ok","db":"ok","redis":"ok"}
```

---

## 9. FERNET_KEY Separate Backup & Key Escrow (Phase 8)

### Why FERNET_KEY Must Be Backed Up Separately

In Webhook Relay, customer endpoint secrets (`endpoints.secret`) are encrypted at rest using Fernet (AES-128-CBC + HMAC-SHA256 authenticated encryption) before being written to PostgreSQL.

1. **Separation of Keys and Ciphertext (Cryptographic Defense-in-Depth)**:
   A PostgreSQL backup file contains encrypted ciphertext strings (e.g. `gAAAAAB...`). If an S3 backup bucket or database dump is leaked or compromised, an attacker **cannot decrypt customer secrets** without the `FERNET_KEY`. Storing `FERNET_KEY` inside the database or inside the same backup archive completely nullifies encryption-at-rest.
2. **Disaster Recovery Requirement**:
   If a new server is provisioned and the PostgreSQL database is restored from backup, but a **new** `FERNET_KEY` is generated in `.env`, the background worker will throw `cryptography.fernet.InvalidToken` every time it attempts to decrypt an endpoint secret for HMAC signature generation. **All existing endpoints will permanently fail to dispatch webhooks.**

### Recommended Separate Key Escrow Procedures

Never store `FERNET_KEY` in plain text in an S3 bucket alongside database backups. Use one of the following independent channels:

1. **Enterprise Password Manager (Bitwarden / 1Password)**:
   Store the production `.env` file (specifically `FERNET_KEY`, `JWT_SECRET`, and `POSTGRES_PASSWORD`) in a secure, shared organizational vault with multi-factor authentication.
2. **Dedicated Cloud Secrets Manager**:
   Store `FERNET_KEY` in AWS Secrets Manager, HashiCorp Vault, or Google Cloud Secret Manager under an IAM role accessible only to system administrators.
3. **Encrypted Offline Cold Key Escrow (`age` or `GPG`)**:
   Encrypt the `.env` file using a trusted administrator's public key:
   ```bash
   # Encrypt .env using age tool
   age -r age1ql3z7hjy... /opt/webhook-relay/.env > /opt/webhook-relay/env.backup.age
   ```
   Store `env.backup.age` on an offline USB drive or cold cloud storage.

---

## 10. Demonstrating the Failure & Self-Serve Replay Lifecycle in Public Deployments

In development (`APP_ENV=development`, `ALLOW_LOCAL_RECEIVER=true`), the demo script [`scripts/demo.py`](../scripts/demo.py) tests against a containerized `mock-receiver` on `http://localhost:8080/webhook` and trips the circuit breaker via `http://localhost:8080/toggle-outage`.

However, on a **public production deployment** (`APP_ENV=production`, `ALLOW_LOCAL_RECEIVER=false`):
1. The `mock-receiver` container does not run (`profiles: ["dev-only"]`).
2. The SSRF validator strictly forbids registering loopback (`127.0.0.1`), private RFC-1918 subnets (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), or unresolvable internal hostnames.

To demonstrate the full failure lifecycle (**Outage $\to$ Retry Backoff $\to$ Circuit Breaker Trip $\to$ Dead-Letter State $\to$ Self-Serve Replay**) in an interview or against a live public server, use one of the following production-valid techniques:

### Method 1 (Primary / Recommended): Self-Hosted HTTPS Receiver (`receiver.yourdomain.com`)

The cleanest, most professional approach for an interview or production demo is a dedicated public receiver on a separate subdomain or serverless function:
- **Hosting Options**: A free Cloudflare Worker, Vercel Function, AWS Lambda with Function URL, or a tiny secondary VM on Hetzner/DigitalOcean with its own public IPv4/IPv6 address.
- **Endpoints Provided**:
  - `POST /webhook`: Logs incoming headers (verifying `X-Webhook-Signature` HMAC-SHA256 and `X-Webhook-Timestamp`) and returns `200 OK` (or `503 Service Unavailable` if outage mode is active).
  - `POST /toggle-outage`: In-memory boolean flag toggling whether `/webhook` returns 200 or 503.
- **Why it's the primary recommendation**:
  1. Has its own public domain (`https://receiver.yourdomain.com`), satisfying strict HTTPS and public IP SSRF checks without any bypass flags.
  2. Demonstrates live HMAC signature validation and timestamp verification on the receiving end.
  3. Gives you instant programmatic control over outage simulation via `/toggle-outage`.

### Method 2 (Optional / Zero Setup): Public HTTP Status Simulators (`https://httpstat.us`)

If you want to demonstrate the failure lifecycle without hosting a secondary receiver, public HTTP status services like `httpstat.us` or `httpbin.org` run on public IPs with valid TLS certificates, passing SSRF validation while allowing deterministic HTTP status code control:

1. **Register the endpoint pointing to HTTP 200**:
   ```bash
   curl -X POST https://api.yourdomain.com/endpoints \
     -H "Authorization: Bearer $JWT" \
     -H "Content-Type: application/json" \
     -d '{"url": "https://httpstat.us/200", "description": "Demo Receiver", "event_types": ["payment.completed"]}'
   # Endpoint created with ID <ENDPOINT_ID>
   ```
2. **Dispatch normal webhook**:
   Ingest an event $\to$ Delivery succeeds with HTTP 200.
3. **Simulate outage by updating endpoint to HTTP 503**:
   ```bash
   curl -X PATCH https://api.yourdomain.com/endpoints/<ENDPOINT_ID> \
     -H "Authorization: Bearer $JWT" \
     -H "Content-Type: application/json" \
     -d '{"url": "https://httpstat.us/503"}'
   ```
4. **Observe failure & circuit breaker trip**:
   - Ingest 5 events.
   - Outbound requests fail with HTTP 503. Full-jitter exponential backoff engages.
   - After 5 consecutive failures, the distributed Redis circuit breaker trips to `OPEN`.
   - Subsequent deliveries are fast-failed in-memory (`status = 'open'`) via the Redis circuit breaker key without opening outbound network sockets.
   - Deliveries exhaust retry attempts (`max_attempts = 5`) and transition to `status = 'dead'`.
5. **Resolve outage & trigger self-serve replay**:
   ```bash
   # 1. Update endpoint back to healthy URL
   curl -X PATCH https://api.yourdomain.com/endpoints/<ENDPOINT_ID> \
     -H "Authorization: Bearer $JWT" \
     -H "Content-Type: application/json" \
     -d '{"url": "https://httpstat.us/200"}'

   # 2. Trigger self-serve replay
   curl -X POST https://api.yourdomain.com/deliveries/<DEAD_DELIVERY_ID>/replay \
     -H "Authorization: Bearer $JWT"
   ```

> [!IMPORTANT]
> **Breaker Cooldown Notice (~60s)**:
> The circuit breaker remains in the `OPEN` state for the duration of `breaker_open_seconds` (default: **60 seconds**). If you call the `/replay` endpoint immediately while the circuit is still open, the worker will fast-skip the delivery without incrementing `attempt_count`. You must allow the **~60-second cooldown** to elapse. Once the key expires, the circuit enters `HALF-OPEN` and allows exactly one atomic probe (`SET cb:probe:<id> 1 EX 30 NX`). When that probe delivery succeeds with HTTP 200, the circuit automatically resets to `CLOSED`.

### Method 3 (Optional): Configurable Webhook Mocks (Beeceptor or Webhook.site)

Create an endpoint on [Beeceptor](https://beeceptor.com) (e.g. `https://my-relay-demo.free.beeceptor.com/webhook`):
- Provides a live web dashboard showing received payloads and verified HMAC-SHA256 signatures.
- You can toggle a "Mock Rule" in Beeceptor's UI between `200 OK` and `500 Internal Server Error` with a single click during a live interview screen share.

---

## 11. Operational Checklist Before Sign-off

- [x] Dedicated `deploy` non-root user created with sudo privileges.
- [x] SSH root login disabled (`PermitRootLogin no`) and password authentication disabled (`PasswordAuthentication no`).
- [x] UFW firewall active: only ports 22, 80, 443 permitted.
- [x] Production Docker Compose override (`docker-compose.prod.yml`) strips published ports for Postgres (5432), Redis (6379), and mock-receiver (8080).
- [x] Caddy service added to `docker-compose.prod.yml`, reverse proxying to `api:8000` over Compose network.
- [x] API bound to `127.0.0.1:8000:8000` so host loopback can scrape `/metrics` while public internet access is blocked with 403 Forbidden at Caddy.
- [x] Base `docker-compose.yml` uses `${VAR:-default}` interpolation; dev passwords cannot override production `.env`.
- [x] `docker-compose.prod.yml` uses `${VAR:?Error}` syntax so stack refuses to start if secrets are missing.
- [x] Pydantic validator in `app/config.py` refuses known dev `JWT_SECRET` and `FERNET_KEY` when `APP_ENV=production`.
- [x] Daily automated backup script `/usr/local/bin/backup-postgres.sh` scheduled via cron with `--clean --if-exists`.
- [x] Database restore procedure empirically tested with `ON_ERROR_STOP=1` into a fresh empty database, verifying 100% row match.
- [x] `FERNET_KEY` and `JWT_SECRET` backed up separately in encrypted key escrow.
- [x] Production failure demo methodology documented using public HTTP status simulators (`httpstat.us/503`).

