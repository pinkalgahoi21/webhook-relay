# Webhook Relay — Production Deployment Guide

This guide details how to build, tag, push, and deploy **Webhook Relay** (both the FastAPI Ingestion API + AsyncIO Delivery Worker and the React + Vite Dashboard) using Docker container images.

---

## 🏗 Architecture & Container Topology

```mermaid
flowchart TD
    Internet([Internet / Browsers & API Clients]) -->|HTTPS 443 / HTTP 80| Caddy[Caddy Reverse Proxy & Auto Let's Encrypt]

    subgraph Internal Docker Network
        Caddy -->|/api/* & Backend Routes| API[FastAPI Ingestion API :8000]
        Caddy -->|/* Web Dashboard| UI[Frontend Nginx SPA :80]

        API -->|Atomic Event & Delivery Commits| Postgres[(PostgreSQL 16)]
        API -->|Rate Limiting Fixed-Window| Redis[(Redis 7)]

        Worker[AsyncIO Delivery Worker] -->|SELECT FOR UPDATE SKIP LOCKED| Postgres
        Worker -->|Circuit Breaker State| Redis
        Worker -->|Signed HMAC-SHA256 Webhooks| Destinations[Customer Endpoints]
    end
```

### Security Properties
1. **Zero Database / Cache Exposure**: PostgreSQL and Redis bind only to internal Docker networks; their ports (5432 and 6379) are completely unexposed to the public internet.
2. **Reverse Proxy Isolation**: Caddy exposes only standard ports 80 and 443 with automated Let's Encrypt SSL/TLS.
3. **Internal Metrics Protection**: Public requests to `/metrics` receive an explicit `403 Forbidden`. Internal metrics remain accessible on `127.0.0.1:8000/metrics` or `127.0.0.1:9100` for Prometheus scraping over SSH tunnels.
4. **Non-Root Execution**: Backend containers run under an unprivileged `appuser:appgroup` system user (UID 10001).

---

## 📋 Prerequisites

Before deploying to production, ensure you have:
1. **A Linux Server / VPS** (Ubuntu 22.04 LTS or 24.04 LTS recommended, 2 vCPU, 2-4 GB RAM).
2. **Docker Engine & Docker Compose v2** installed on the server.
3. **A Domain or Subdomain** (e.g. `relay.yourdomain.com`) with a DNS **A record** pointing to your server's public IP address.
4. **An SMTP Provider** (Gmail App Password, SendGrid, Amazon SES, or Brevo) for sending 6-digit OTP account verification emails.

---

## 🚀 Option 1: Single-Server VPS Deployment (Recommended)

This is the fastest, cleanest way to run the entire stack on any VPS or cloud server.

### Step 1: Clone Repository on Server
```bash
git clone https://github.com/your-org/webhook-relay.git /opt/webhook-relay
cd /opt/webhook-relay
```

### Step 2: Configure Production `.env`
Copy the template:
```bash
cp .env.example .env
```

Generate secure production secrets:
```bash
# Generate 32-character hex JWT Secret:
python3 -c "import secrets; print(secrets.token_hex(32))"

# Generate 32-byte Fernet Encryption Key:
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

# Generate strong Postgres Password:
python3 -c "import secrets; print(secrets.token_urlsafe(24))"
```

Edit your `.env` file (`nano .env`):
```env
# Database
POSTGRES_USER=relay
POSTGRES_PASSWORD=your_generated_postgres_password
POSTGRES_DB=relay

# Security Credentials
JWT_SECRET=your_generated_jwt_secret_min_32_chars
FERNET_KEY=your_generated_fernet_key_base64

# Production Environment
APP_ENV=production
ALLOW_LOCAL_RECEIVER=false

# Domain pointed to server IP (Caddy automatically fetches Let's Encrypt TLS)
DOMAIN=relay.yourdomain.com

# SMTP Email Configuration (for OTP verification)
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=you@example.com
SMTP_PASSWORD=your-app-password
SMTP_FROM_EMAIL=you@example.com
SMTP_TLS=true
```

### Step 3: Launch Production Stack
Run Docker Compose with the production override:
```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

That's it!
* Caddy automatically provisions a valid SSL certificate for `relay.yourdomain.com`.
* Database migrations run automatically via Alembic.
* Your web dashboard is live at `https://relay.yourdomain.com`.
* API endpoints are live at `https://relay.yourdomain.com/events`, `/health`, etc.

---

## 📦 Option 2: Docker Image Registry Deployment (Push & Pull)

If you use CI/CD (GitHub Actions, GitLab CI) or want to deploy pre-built Docker images without compiling on the server:

### Step 1: Build & Push Images from Local Machine
Using the included build script:

**On Windows (PowerShell):**
```powershell
.\scripts\build-and-push.ps1 -RegistryUser "yourdockerhubusername" -Tag "v1.0.0"
```

**On Linux / macOS (Bash):**
```bash
chmod +x ./scripts/build-and-push.sh
./scripts/build-and-push.sh yourdockerhubusername v1.0.0
```

Or manually with standard Docker commands:
```bash
# 1. Login to Docker Hub or GHCR
docker login

# 2. Build and push backend image (FastAPI + Worker)
docker build -t yourdockerhub/webhook-relay-api:v1.0.0 ./webhook-relay
docker push yourdockerhub/webhook-relay-api:v1.0.0

# 3. Build and push frontend image (React Dashboard + Nginx)
docker build -t yourdockerhub/webhook-relay-frontend:v1.0.0 ./frontend
docker push yourdockerhub/webhook-relay-frontend:v1.0.0
```

### Step 2: Deploy on Server Using Image Overrides
On your production server, download just `docker-compose.yml`, `docker-compose.prod.yml`, and `Caddyfile`.

In your `.env` file, specify your images:
```env
API_IMAGE=yourdockerhub/webhook-relay-api:v1.0.0
WORKER_IMAGE=yourdockerhub/webhook-relay-api:v1.0.0
FRONTEND_IMAGE=yourdockerhub/webhook-relay-frontend:v1.0.0
```

Then launch without rebuilding:
```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml pull
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

---

## ☁️ Option 3: Managed Cloud Platforms

You can also deploy Webhook Relay across managed container platforms:

| Platform | Recommended Services Setup |
|---|---|
| **Render** | 1 Web Service (`webhook-relay-api`, port 8000), 1 Background Worker (`python -m app.worker`), 1 Static Site (`frontend/dist`), Managed Postgres + Managed Redis. |
| **Railway** | Deploy via Dockerfile: 1 API service, 1 Worker service, 1 Frontend service, connected to Railway Redis & Postgres plugins. |
| **Fly.io** | Deploy `fly.toml` with multi-process support (`api` and `worker`), attach Fly Postgres & Redis. |
| **Coolify / CapRover** | Deploy directly via the included `docker-compose.prod.yml` with 1-click self-hosting. |

---

## 🔍 Verification & Health Checks

Verify your deployment once running:

1. **Check Container Status**:
   ```bash
   docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
   ```
   All services (`postgres`, `redis`, `api`, `worker`, `frontend`, `caddy`) should display `healthy` or `running`.

2. **Verify Public Health Probe**:
   ```bash
   curl -i https://relay.yourdomain.com/health
   ```
   Expected response:
   ```json
   HTTP/2 200
   {"status":"ok","db":"ok","redis":"ok"}
   ```

3. **Verify Protected Metrics**:
   ```bash
   curl -i https://relay.yourdomain.com/metrics
   ```
   Expected response:
   ```
   HTTP/2 403 Forbidden
   ```

4. **View Real-Time Logs**:
   ```bash
   # All containers
   docker compose -f docker-compose.yml -f docker-compose.prod.yml logs -f

   # Ingestion API only
   docker compose logs -f api

   # Async Delivery Worker only
   docker compose logs -f worker
   ```

---

## 🛠 Maintenance & Disaster Recovery

### Database Backup
Perform an online backup without downtime:
```bash
docker compose exec -t postgres pg_dump -U relay relay > backup_$(date +%F_%T).sql
```

### Database Restore
```bash
cat backup_2026-11-02.sql | docker compose exec -T postgres psql -U relay relay
```

### Rolling Updates
When deploying a new version with zero downtime:
```bash
# Pull new images or rebuild
docker compose -f docker-compose.yml -f docker-compose.prod.yml pull

# Recreate containers in place
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --no-deps api worker frontend
```

