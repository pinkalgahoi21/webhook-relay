# API integration guide

The generated OpenAPI document is the authoritative field/status schema for the running version. This guide explains the integration sequence and the service's important semantics.

## Base URLs

- Direct local API: `http://localhost:8000`.
- Browser/Nginx API: `http://localhost:3000/api`.
- Public production API: `https://YOUR_DOMAIN/api`.
- Interactive reference: `/docs`; alternative reference: `/redoc`; machine-readable specification: `/openapi.json`.

The paths below are router-relative. Add them to the chosen API base. A production dashboard path such as `/events` serves the SPA; the API path is `/api/events`.

## Authentication

Two credentials have separate roles:

- **Dashboard JWT:** `Authorization: Bearer <access_token>` for management and reads. Obtain it by logging in with email/password. Default expiry is 24 hours.
- **Ingestion key:** `X-API-Key: whr_live_...` for `POST /events`. `Authorization: Bearer whr_live_...` is also accepted there. Create a key using a JWT and save the raw response immediately.

An endpoint signing secret beginning `whsec_` is a third kind of secret. It is used by a receiver to verify outgoing webhooks, not to call the management API.

## Account endpoints

- `POST /auth/request-otp` — body contains `email` and `password`; requests a six-digit verification code. Passwords must be at least eight characters. Existing email returns 409; verification-store/email failure returns 503; send limit returns 429.
- `POST /auth/verify-otp` — body contains `email`, `password`, and `otp`; creates the account after code verification. Returns 201. Incorrect/expired/unrequested code returns 400, existing email 409, exhausted verification budget 429.
- `POST /auth/login` — body contains `email` and `password`; returns `access_token` and `token_type`. Invalid credentials return 401.
- `POST /auth/signup` — development/test shortcut only. Returns 201 when successful and 403 when called in production.

Emails are normalized to lowercase. Codes expire after ten minutes. The current fixed-window budgets are three sends and five verification requests per email per ten minutes. A development-only `dev_otp` response can support local signup; production users receive the code through SMTP.

## Endpoint management

All these operations use a JWT and only access the current tenant's resources:

- `POST /endpoints` — create a destination. Body: `url` plus optional `event_types` array. Returns 201 with its one-time plaintext `secret`.
- `GET /endpoints` — list destinations, with live Redis breaker fields when available.
- `GET /endpoints/{id}` — retrieve one destination.
- `PATCH /endpoints/{id}` — change `url`, `event_types`, and/or `status` (`active` or `disabled`). A changed URL is revalidated.
- `DELETE /endpoints/{id}` — delete a destination and dependent delivery history; returns 204.

An empty event-type list matches all event types. Nonempty lists match exact names. URLs are bounded to 2048 characters, subscription entries to 255 characters, and subscription lists to 100 items. Production requires permitted HTTPS/public destinations and refuses URL-embedded credentials or malformed ports.

Disabling is preferable to deleting when you need to retain history. Disabling prevents future matching/claims but cannot recall already-sent or already-claimed work.

## API key management

These routes require a JWT:

- `POST /api-keys` — body `{"name":"my application"}`; returns 201 and the one-time raw `key`.
- `GET /api-keys` — list active key metadata/prefixes, without recoverable raw values.
- `DELETE /api-keys/{id}` — revoke a key, returning 204. Accepted events/deliveries are not undone.

Save creation responses in a secret store rather than logs. A lost raw key must be replaced; the stored SHA-256 digest cannot recover it.

## Submit an event

`POST /events` requires an ingestion key and `Idempotency-Key` header:

```json
{
  "type": "order.created",
  "payload": {
    "order_id": "ord_123",
    "amount_cents": 4900,
    "currency": "usd"
  }
}
```

Example Bash request using a saved key in an environment variable:

```bash
curl -i http://localhost:3000/api/events \
  -H "X-API-Key: $RELAY_API_KEY" \
  -H 'Idempotency-Key: order-ord_123-created' \
  -H 'Content-Type: application/json' \
  --data '{"type":"order.created","payload":{"order_id":"ord_123","amount_cents":4900,"currency":"usd"}}'
```

For PowerShell, use a structured request body:

```powershell
$headers = @{ 'X-API-Key' = $env:RELAY_API_KEY; 'Idempotency-Key' = 'order-ord_123-created' }
$body = @{ type = 'order.created'; payload = @{ order_id = 'ord_123'; amount_cents = 4900; currency = 'usd' } } | ConvertTo-Json -Depth 5
Invoke-RestMethod -Method Post -Uri 'http://localhost:3000/api/events' -Headers $headers -ContentType 'application/json' -Body $body
```

Responses:

- **202:** event and fan-out work were committed. Delivery is asynchronous.
- **200:** the same tenant/idempotency key already exists with equal type and payload. The existing event is returned; no additional fan-out is created.
- **409:** the key was reused with a different type or payload.
- **401:** the ingestion key is missing, invalid, or revoked.
- **413:** the compact serialized payload exceeds the configured limit (256 KiB by default).
- **422:** malformed/missing input, empty or overlong idempotency key, invalid event type, or invalid field values.
- **429:** the verified key exhausted the ingestion budget; inspect the `Retry-After` header.

Type must be one to 255 printable ASCII characters without spaces. Payload must be a JSON object. Idempotency key is trimmed and must be one to 255 characters. Idempotency is per account, not per endpoint or API key, and has no automatic time-based expiry.

Payload comparison on reused idempotency keys is recursive and JSON-type-aware:
- JSON booleans (`true`/`false`) are strictly distinct from numbers (`1`/`0`), so replaying `{"flag": 1}` against `{"flag": true}` returns `409 Conflict`.
- Numbers follow RFC 8259 and PostgreSQL JSONB numeric equality (`1` equals `1.0`, `0` equals `0.0`), while strings and numbers (`"1"` vs `1`) conflict (`409`).
- Object key order is ignored; array element order is significant; a missing key differs from an explicit `null` value.

The fixed-window limit defaults to 100 requests per 60 seconds per ingestion key. A boundary burst is possible by design. Redis outage allows ingestion through rather than losing accepted work; rate-limit enforcement is then degraded.

## Inspect events and deliveries

JWT-protected reads:

- `GET /events?type=order.created&limit=50&offset=0` — newest events, optionally filtered by exact type.
- `GET /events/{id}` — event details, including its delivery count.
- `GET /deliveries?status=pending&event_id=<uuid>&limit=50&offset=0` — newest tenant deliveries with optional filters.
- `GET /deliveries/summary` — full tenant counts for `pending`, `in_flight`, `succeeded`, and `dead`; independent of list pagination.
- `GET /deliveries/{id}/attempts` — timestamp-ordered audit attempts for one delivery.
- `POST /deliveries/{id}/replay` — reset a dead delivery to pending immediately. Non-dead deliveries return 400.

List limits are one to 100 (default 50), and offset is nonnegative. Event/delivery list responses are arrays, not objects containing page totals. A nonexistent or foreign-tenant resource returns 404.

Delivery statuses mean:

- `pending`: waiting until due, or intentionally deferred/held by a disabled endpoint.
- `in_flight`: claimed under a lease; the worker is responsible for an attempt.
- `succeeded`: a receiver returned 2xx and the outcome was recorded.
- `dead`: the automatic retry budget was exhausted; inspect attempts, fix the destination, and replay if appropriate.

An audit attempt contains start time, attempt number, duration, optional response status, and error. Circuit-breaker skips are deferrals rather than real HTTP attempts. Replaying retains history and restarts the counter, so attempt numbers alone are not unique history identifiers.

## Verify an incoming webhook

The worker serializes the stored event payload as compact JSON. V2 authenticates the exact bytes of that serialization, the stable delivery ID, original event ID, event type and timestamp. Require exactly one of each signed header, verify before parsing JSON, and deduplicate the verified ID in the same transaction as the business effect. See the [complete wire specification, test vectors, Python and Node examples, and v1 migration instructions](SIGNATURE_PROTOCOL.md).

## Health, metrics, and errors

`GET /health` is public. Database failure returns 503 with sanitized details. Redis failure can return HTTP 200 with `redis: degraded` while the database remains healthy; monitor that field separately.

Direct internal `GET /metrics` exposes Prometheus metrics. Nginx denies `/api/metrics`, and production Caddy denies both root/proxied metrics paths. Worker dispatch metrics are exposed by the worker process, on container port 9100 with a dynamically assigned host loopback port. Do not scrape API counters expecting them to include a separate worker's in-memory registry.

FastAPI errors usually use a `detail` field. Validation errors can contain a list with field locations/messages. Clients should handle non-2xx responses and transport failures explicitly, reuse the same idempotency key when retrying an uncertain ingestion result, and avoid retrying a 409 with unchanged conflicting data.

There is no websocket/subscription API; dashboard updates use polling. See [the project guide](PROJECT_GUIDE.md#10-current-limits-and-honest-guarantees) for the full reliability boundary.

### Request admission

Send identity-encoded JSON. By default the raw envelope may be up to 512 KiB, or 16 KiB on auth routes. The existing event-payload limit is separate. Invalid framing, upload timeout, excessive size and unsupported encoding return 400, 408, 413 and 415 respectively. Login may return 429 for repeated attempts or 503 when admission is full or Redis is unavailable. Honor Retry-After.
