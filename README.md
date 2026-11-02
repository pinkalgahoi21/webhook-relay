# Webhook Relay — Complete Delivery Platform & Dashboard

A production-ready, distributed webhook delivery platform and modern management dashboard. Built with **FastAPI**, **PostgreSQL 16**, **Redis 7**, **AsyncIO workers**, and **React 18 + Vite + Tailwind CSS**.

Provides guaranteed **at-least-once delivery**, exponential backoff with Full Jitter, distributed circuit breaking, HMAC-SHA256 payload signing, fixed-window rate limiting, and dead-letter replay.

---

## ⚡ 1-Minute Local Quickstart

Clone the repository and launch the full local development stack (API, Worker, Redis, Postgres, and Web Dashboard) in one command:

```bash
# 1. Start all services
docker compose up -d

# 2. Open Web Dashboard in your browser:
#    http://localhost:3000
```

* **Web Dashboard**: [http://localhost:3000](http://localhost:3000)
* **Ingestion API**: [http://localhost:8000](http://localhost:8000)
* **Interactive API Docs (Swagger UI)**: [http://localhost:8000/docs](http://localhost:8000/docs)
* **Health Check Probe**: [http://localhost:8000/health](http://localhost:8000/health)
* **Mock Receiver**: [http://localhost:8080](http://localhost:8080)

---

## 🚀 Production Deployment

Deploy to any Linux VPS (Ubuntu/Debian, AWS EC2, DigitalOcean, Hetzner) with automated Let's Encrypt SSL/TLS:

```bash
# 1. Configure environment variables
cp .env.example .env
nano .env   # Set DOMAIN, JWT_SECRET, FERNET_KEY, POSTGRES_PASSWORD

# 2. Launch production stack with Caddy reverse proxy
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

For complete instructions, pre-built Docker image publishing, cloud hosting (Render/Railway), and backup guides, refer to [DEPLOYMENT.md](DEPLOYMENT.md).

---

## 🛠 Project Structure

```
webhook-relay-final/
├── docker-compose.yml          # Unified multi-service compose file
├── docker-compose.prod.yml     # Production override (Caddy TLS, isolated DB/Redis)
├── .env.example                # Documented configuration template
├── DEPLOYMENT.md               # Step-by-step production deployment handbook
│
├── frontend/                   # React 18 + TypeScript + Tailwind Web Dashboard
│   ├── src/                    # Pages, components, contexts, and typed API client
│   ├── nginx.conf              # Production Nginx reverse proxy configuration
│   ├── Dockerfile              # Multi-stage optimized Docker build (Alpine)
│   └── package.json
│
├── webhook-relay/              # FastAPI Backend & AsyncIO Worker Engine
│   ├── app/                    # Routers, schemas, models, security & services
│   │   ├── routers/            # Auth, Endpoints, ApiKeys, Events, Deliveries
│   │   ├── security/           # Fernet encryption, Argon2, JWT, SSRF protection
│   │   ├── services/           # SMTP email service, delivery engine
│   │   └── worker.py           # Multi-worker async poll-and-dispatch loop
│   ├── migrations/             # Alembic database migrations
│   ├── Caddyfile               # Production HTTPS reverse proxy config
│   └── Dockerfile              # Production Python 3.12-slim non-root image
│
└── scripts/                    # Deployment & build automation scripts
    ├── build-and-push.sh       # Linux / macOS Docker build & push script
    └── build-and-push.ps1      # Windows PowerShell Docker build & push script
```

---

## 🔒 Security Highlights

* **SSRF Protection**: Delivery engine checks all destination IP addresses using `app.security.ssrf`, blocking loopback, link-local, private RFC 1918 addresses, and AWS/cloud metadata services (`169.254.169.254`) in production.
* **Fernet Encryption at Rest**: Endpoint HMAC secrets are encrypted at rest with Fernet (`AES-128-CBC` + `HMAC-SHA256`).
* **Argon2id Password Hashing**: State-of-the-art password hashing for tenant accounts.
* **Non-Root Execution**: Docker containers run under dedicated unprivileged system users (`UID 10001`).
* **Protected Internal Endpoints**: Caddy blocks public access to Prometheus `/metrics` with `403 Forbidden`.

