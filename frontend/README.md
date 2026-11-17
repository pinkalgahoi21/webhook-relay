# Dashboard workspace

React 18 and TypeScript implement the Webhook Relay dashboard. Vite serves development builds; Nginx serves the Docker build and proxies API traffic. The design uses a neutral palette, compact panels and tables, responsive navigation, semantic status colors, and light/dark themes.

## Guides

- [Project guide](../docs/PROJECT_GUIDE.md#dashboard): routing, state, sessions, and UI behavior.
- [File reference](../docs/FILE_REFERENCE.md#frontend): every page, component, context, and configuration file.
- [Development and testing](../docs/DEVELOPMENT.md#frontend-development): local commands and Playwright configuration.
- [API guide](../docs/API.md): the backend contracts used by the typed client.

## Local development

From this directory, with the API running on port 8000:

```bash
npm ci
npm run dev
```

Open `http://localhost:5173`. The default API base is `/api`. `vite.config.ts` proxies `/api/*` to the backend and strips the prefix. Its matcher deliberately excludes the dashboard route `/api-keys`. `/docs`, `/redoc`, and `/openapi.json` are also proxied to the backend.

Optional settings are documented in `.env.example`. Keep `VITE_API_URL=/api` for same-origin browser requests; configure `BACKEND_PROXY_URL` if the API runs on another host/port. A separate frontend origin without a proxy requires backend CORS configuration, which this project does not provide by default.

## Checks

```bash
npm run lint
npm test
npm run build
```

`lint` currently performs TypeScript checking, not an ESLint rule set. `build` type-checks and produces `dist/`. `npm run preview` serves compiled static files for inspection; use Vite development or Docker for a working API proxy.

For a running Docker stack, PowerShell can run the real browser smoke test with:

```powershell
$env:PLAYWRIGHT_BASE_URL = 'http://localhost:3000'
$env:PLAYWRIGHT_CHANNEL = 'chrome'
npm run test:e2e
```

An explicit `PLAYWRIGHT_BASE_URL` prevents Playwright from starting another web server. Without it, Playwright manages the Vite server on port 5173. The signup smoke test requires a development API with Redis and a visible development OTP; it should not target production.

Build/run the complete Docker stack from the repository root. It already contains the `frontend` service; no additional Compose service definition is needed.
