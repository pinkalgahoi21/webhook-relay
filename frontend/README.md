# Webhook Relay — Web Dashboard (Frontend)

A modern, responsive, production-ready web dashboard for **Webhook Relay**, a distributed multi-tenant webhook delivery platform. Built with React, TypeScript, Vite, Tailwind CSS, React Router, and TanStack Query.

---

## ⚡ Tech Stack

- **Framework**: React 18 + TypeScript + Vite 6
- **Styling**: Tailwind CSS with custom slate/indigo design system, dark mode (`class` strategy), and custom scrollbars
- **Routing**: React Router v6 (SPA HTML5 history navigation, protected routes)
- **Data Fetching & State**: TanStack Query v5 (automatic query invalidation, 5-second polling on deliveries, window-focus awareness)
- **Icons**: Lucide React
- **Testing**:
  - **Unit & Component Tests**: Vitest + React Testing Library + JSDOM
  - **End-to-End Tests**: Playwright smoke tests (Signup -> Login -> Create Endpoint -> Reveal Secret)
- **Containerization**: Multi-stage Docker build with Nginx reverse proxy

---

## 🏗 Directory Structure

```text
frontend/
├── e2e/
│   └── smoke.spec.ts                   # Playwright end-to-end smoke test
├── public/
│   └── logo.svg                        # Brand vector logo
├── src/
│   ├── api/
│   │   ├── client.ts                   # Typed API client, 401 interceptor, error parser
│   │   ├── client.test.ts              # Unit tests for API client
│   │   └── types.ts                    # TypeScript data contracts & schemas
│   ├── components/
│   │   ├── common/
│   │   │   ├── Badge.tsx               # Status badges (succeeded, pending, in_flight, dead)
│   │   │   ├── Button.tsx              # Primary, secondary, danger, outline, ghost buttons
│   │   │   ├── CodeBlock.tsx           # Formatted code view with copy button
│   │   │   ├── ConfirmModal.tsx        # Danger/action confirmation modal
│   │   │   ├── EmptyState.tsx          # Clean empty state placeholders
│   │   │   ├── Input.tsx               # Accessible form input with error & helper text
│   │   │   ├── Modal.tsx               # Accessible backdrop modal with ESC listener
│   │   │   ├── Pagination.tsx          # Next/Previous array pagination
│   │   │   ├── SecretRevealModal.tsx   # One-time secret reveal dialog (copy + warning)
│   │   │   ├── SecretRevealModal.test.tsx # Unit tests for secret reveal modal
│   │   │   ├── Skeleton.tsx            # Loading skeletons for tables & stat cards
│   │   │   └── Toast.tsx               # Accessible toast system (success, error, warning)
│   │   ├── deliveries/
│   │   │   └── AttemptsTimelineDrawer.tsx # Attempt history timeline (status, duration, error)
│   │   ├── endpoints/
│   │   │   ├── AddEndpointModal.tsx    # Register endpoint with HTTPS & SSRF validation
│   │   │   ├── EditEndpointModal.tsx   # Update URL, topics, or active/disabled status
│   │   │   └── SignatureDocsModal.tsx  # HMAC-SHA256 receiver verification guide
│   │   ├── events/
│   │   │   ├── EventDetailDrawer.tsx   # Formatted JSON payload, ID, and related deliveries
│   │   │   └── SendTestEventModal.tsx  # Interactive test event sender with byte counter
│   │   └── layout/
│   │       ├── AppLayout.tsx           # Sidebar, mobile drawer, and topbar container
│   │       ├── ProtectedRoute.tsx      # Auth guard redirecting to /login
│   │       ├── Sidebar.tsx             # Navigation links, user email, theme toggle, logout
│   │       └── Topbar.tsx              # Mobile hamburger menu & page title
│   ├── context/
│   │   ├── AuthContext.tsx             # JWT session manager (sessionStorage + memory)
│   │   └── ThemeContext.tsx            # Light / Dark mode switcher with DOM class sync
│   ├── pages/
│   │   ├── ApiKeysPage.tsx             # API Key provisioning, prefix listing, revocation
│   │   ├── DeliveriesPage.tsx          # 5s live-refreshing delivery queue & dead-letter replay
│   │   ├── EndpointsPage.tsx           # Webhook destinations table, toggle, secret reveal
│   │   ├── EventsPage.tsx              # Paginated events with type filter & detail drawer
│   │   ├── LoginPage.tsx               # Tenant login with validation & session expiry notice
│   │   ├── OverviewPage.tsx            # Stat cards by status, degraded endpoints banner
│   │   ├── SettingsPage.tsx            # Theme preferences, logout, and live backend health check
│   │   ├── SignupPage.tsx              # Registration form with password confirmation
│   │   └── TestEventPage.tsx           # Dedicated full-page event injection tool
│   ├── test/
│   │   └── setup.ts                    # Vitest environment setup
│   ├── App.tsx                         # App routes & TanStack Query client
│   ├── index.css                       # Tailwind CSS directives & scrollbar styles
│   ├── main.tsx                        # DOM bootstrap
│   └── vite-env.d.ts                   # Environment variable types
├── .dockerignore
├── .env.example                        # Template for environment configuration
├── Dockerfile                          # Multi-stage production Docker build
├── nginx.conf                          # Nginx config with SPA routing & /api/ reverse proxy
├── package.json
├── playwright.config.ts
├── tailwind.config.js
├── tsconfig.json
├── vite.config.ts                      # Dev server with reverse proxy for /api
└── vitest.config.ts                    # Vitest configuration
```

---

## ⚠️ Important: Backend CORS Limitation & Reverse Proxy

> [!IMPORTANT]
> The Webhook Relay backend currently has **NO CORS middleware** configured. If the browser makes direct cross-origin requests to `http://localhost:8000`, browser security policies will block the calls.
> 
> **How this frontend solves it:**
> 1. **Local Development (Vite Dev Server)**: Requests are sent to `/api/*`. `vite.config.ts` proxies `/api/*` directly to `http://localhost:8000/*`, stripping the `/api` prefix so the backend sees standard root paths.
> 2. **Production / Docker**: `nginx.conf` proxies all `/api/*` traffic to the backend container (`http://api:8000/`), ensuring the browser always communicates with a single origin (`http://localhost/`).
> 3. **Standalone External Hosting**: If the frontend is hosted on a separate domain (e.g. Vercel, Netlify) without a reverse proxy, CORS middleware (`CORSMiddleware`) **must** be added to the FastAPI backend.

---

## 🔐 Auth & Security Model

1. **JWT Authentication**:
   - Tenants register via `POST /auth/signup` and authenticate via `POST /auth/login`.
   - The returned JWT is automatically attached to all authenticated dashboard calls as `Authorization: Bearer <token>`.
   - **Storage**: The token and user email are stored **strictly in memory and `sessionStorage`** (never in `localStorage`).
   - **Expiration & 401 Interception**: Tokens expire in 24 hours. The centralized API client catches any `401 Unauthorized` response, immediately purges stored tokens, and redirects the user to `/login` with an informative *"Session expired. Please log in again."* notice.

2. **Ingestion API Keys**:
   - Ingestion uses an API key (`X-API-Key: whr_live_...`) instead of the dashboard JWT.
   - When using the **Send Test Event** tool, the pasted API key is kept exclusively in temporary component React state. It is never logged or saved to any persistent browser storage.

3. **One-Time Secret Reveal**:
   - Signing secrets (`whsec_...`) and newly created API keys (`whr_live_...`) are returned by the backend only once upon creation.
   - The UI presents a dedicated, high-visibility **One-Time Secret Reveal Dialog** with a 1-click Copy button and a warning that the value cannot be retrieved again.

---

## 🚀 Running the Project

### 1. Local Development (Node.js)

#### Prerequisites
- Node.js 18+ (Node 22 recommended)
- Webhook Relay backend running (e.g. on port 8000)

```powershell
# Navigate to the frontend directory
cd frontend

# Install dependencies
npm install

# Start the Vite development server (proxies /api to http://localhost:8000)
npm run dev
```

Open [http://localhost:5173](http://localhost:5173) in your browser.

---

### 2. Running Unit & Integration Tests

```powershell
# Run Vitest test suite once
npm test

# Run tests in interactive watch mode
npm run test:watch
```

Test coverage includes:
- `client.test.ts`: Header attachment, token memory/session storage, FastAPI validation error normalization, 401 unauthorized handling, 429 `Retry-After` parsing.
- `SecretRevealModal.test.tsx`: Component mounting, sensitive data rendering, clipboard copying, and dismissal confirmation.

---

### 3. Running End-to-End Tests (Playwright)

Ensure the backend is running, then execute:

```powershell
# Run Playwright smoke tests
npm run test:e2e
```

The smoke test automates:
1. New tenant registration on `/signup`
2. Automated login and navigation to `/`
3. Webhook endpoint registration on `/endpoints`
4. Verification of the One-Time Secret Reveal Dialog
5. Validation that the endpoint appears in the active endpoints table.

---

### 4. Running via Docker

#### Build and run the frontend container:
```powershell
# Build Docker image
docker build -t webhook-relay-frontend .

# Run container on port 3000, linking to the Docker network where the backend runs
docker run -d -p 3000:80 --name webhook-relay-ui --network webhook-relay_default webhook-relay-frontend
```

Open [http://localhost:3000](http://localhost:3000) in your browser.

#### Optional: Add Frontend to `docker-compose.yml`
You can also add the frontend service directly to `webhook-relay/docker-compose.yml`:

```yaml
  frontend:
    build:
      context: ../frontend
      dockerfile: Dockerfile
    ports:
      - "3000:80"
    depends_on:
      api:
        condition: service_healthy
```

---

## 📄 Key Pages Overview

| Page | Route | Description |
| :--- | :--- | :--- |
| **Login / Signup** | `/login`, `/signup` | Form validation, password rules (>= 8 chars), 409 conflict detection, case-insensitive email handling. |
| **Overview** | `/` | Real-time counts of deliveries by status (`succeeded`, `pending`, `in_flight`, `dead`), degraded endpoints warning banner, and recent events. |
| **Endpoints** | `/endpoints` | Destination URLs table, subscribed topics chips, active/disabled status toggle, delete modal, one-time signing secret dialog, and HMAC verification guide. |
| **API Keys** | `/api-keys` | Machine-to-machine ingestion key management, prefix display, one-time raw key reveal dialog, and revocation with confirm. |
| **Events** | `/events` | Paginated event audit log with topic filter, event detail drawer with syntax-highlighted JSON payload viewer and related delivery links. |
| **Deliveries** | `/deliveries` | Paginated queue with colored status badges, **live 5-second polling**, attempt timeline drawer (HTTP status, duration ms, error), and 1-click **Dead-Letter Replay**. |
| **Send Test Event** | `/test-event` | Interactive tester with in-memory API key, live payload byte counter against 256 KB limit, Idempotency-Key generator, and status code explanations (200/202/409/413/429). |
| **Settings** | `/settings` | Signed-in email display, light/dark theme switch, logout, and live backend connection probe (`/health`). |

