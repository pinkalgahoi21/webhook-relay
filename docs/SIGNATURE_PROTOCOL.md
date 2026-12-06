# Verifying Webhook Relay v2

Use the signing secret issued when you created **this endpoint**. Configure it at the receiver through a trusted channel. Never select a secret supplied by the incoming request. The request body is still the original event payload serialized as JSON. Read the transmitted bytes once within a size limit. Verify before parsing, routing, recording an inbox entry or applying an effect.

## Wire contract

Header names are case-insensitive. Require exactly one occurrence of each field, using raw header pairs before a framework converts them to a dictionary. Preserve values exactly as delivered by the HTTP parser; do not trim again, change case or split the event type. Configure proxies to reject or preserve duplicate signed fields. An application cannot recover duplicate occurrences already collapsed upstream.

| Header | Value |
|---|---|
| X-Webhook-Id | Stable delivery UUID. Lowercase hexadecimal, canonical 8-4-4-4-12 hyphenation. |
| X-Webhook-Event-Id | Original event UUID, same syntax. Shared by every recipient of a single publish. |
| X-Webhook-Event | Exact subscription/routing type. 1–255 visible ASCII characters (0x21 through 0x7e). No whitespace or control characters. |
| X-Webhook-Signature | `t=<seconds>,v2=<digest>`. During an explicit migration only, an additional `,v1=<legacy digest>` may follow. |

Seconds are unsigned ASCII decimal Unix epoch seconds, 1–11 digits, no leading zeros except literal zero. Digest is exactly 64 lowercase hexadecimal characters. The v2 parser rejects unknown versions, additional parameters, repeated parameters, extra separators and alternate orderings. The optional legacy MAC is for existing v1 integrations only. A v2 receiver must require and verify v2 regardless of its presence.

The HMAC key is the UTF-8 bytes of the **entire issued secret string**, including its prefix. Do not base64-decode the suffix. The authenticated input is the following byte sequence. Each LF is exactly one byte (0x0a).

```text
ASCII("whr.v2") || LF ||
ASCII(t) || LF ||
ASCII(X-Webhook-Id) || LF ||
ASCII(X-Webhook-Event-Id) || LF ||
ASCII(X-Webhook-Event) || LF ||
exact_request_body_bytes
```

No trailing delimiter is added to the body. The five metadata lines have fixed roles and cannot contain LF. Everything remaining belongs to the body, including any newlines, Unicode bytes or JSON whitespace. HMAC-SHA256 covers the protocol version via the fixed first line. Encoding the digest as lowercase hex affects only its representation. Method, URL, host, transport headers, content type and user agent are outside the MAC; use the configured endpoint and verified metadata for security decisions.

Check freshness with `abs(now_epoch_seconds - t) <= 300` and compare the supplied and expected digest in constant time. Both old and future timestamps outside that window fail. Synchronize receiver clocks. A successful MAC establishes that a holder of the endpoint secret authenticated these particular values. It does not establish non-repudiation or prevent repeated use of a fresh signed message.

## Reproducible example

Use this **synthetic** key: `example-only-not-a-live-key`. With verification time set to 1700000000, authenticate these exact input bytes (the last byte is the closing brace, with no final newline):

```text
whr.v2
1700000000
11111111-1111-4111-8111-111111111111
22222222-2222-4222-8222-222222222222
order.created
{"amount":7}
```

Expected header:

```text
t=1700000000,v2=86fc98e31c6652a4b98db80c86f846c5e1abb2cc7bff4bfa6bbf60c06a89610c
```

The [three independent Node-generated vectors](../webhook-relay/tests/signature_vectors.json) include input hex, body hex and expected HMAC for ordinary JSON, literal UTF-8 with punctuation in the event type, and an empty byte string. Empty bytes are valid cryptographic input. The example application's JSON-object contract separately rejects an empty payload.

## Receiver workflow

The [standalone Python verifier](../webhook-relay/app/services/signature_v2.py) uses only the standard library. The [Node verifier](../frontend/src/components/endpoints/verifyWebhook.mjs) takes a Buffer and Node's rawHeaders array. Both return verified metadata or a rejection. Use that returned metadata instead of reading a second, differently normalized set of headers.

```python
from app.services.signature_v2 import verify_v2

# In an ASGI endpoint, after a bounded read of the exact bytes:
message = verify_v2(endpoint_secret, raw_body, request.scope["headers"])
if message is None:
    return Response(status_code=401)
# Parse and validate your payload for message.event_type here.
# Commit your inbox row AND the corresponding business write before returning 2xx.
```

The [runnable reference receiver](../webhook-relay/examples/verified_receiver.py) reads at most 512 KiB, validates the signature and JSON object, and increments a per-type counter exactly once per accepted delivery ID in its local SQLite database. From `webhook-relay/`, configure `WEBHOOK_SECRET` and a persistent writable `INBOX_DB` and run `python -m uvicorn examples.verified_receiver:from_env --factory --host 127.0.0.1 --port 8081`. It returns 401 for failed authentication, 400 for invalid application data, 413 for oversize, and 204 for a committed operation or an already-processed delivery. A failed business write rolls back the inbox insert; retries can finish it. SQLite is an example receiver store, not a new relay service or dependency.

Use delivery ID for one effect per endpoint delivery, including retry, lease recovery or operator replay. For one business effect across several subscriptions, use the verified event ID **scoped to the configured producer/tenant and operation**. Two independently published events may still describe the same business operation; enforce your business key when appropriate. In a multi-tenant receiver scope inbox keys by trusted integration identity. Keep inbox entries long enough to cover manual replay as well as normal retries. A fresh signed timestamp is generated on each send; two sends in one second may have identical signatures.

If the business effect calls an external system, a local SQL transaction cannot atomically commit both systems. Persist the inbox and an outbox command together, pass a stable idempotency key downstream, and reconcile ambiguous outcomes. HTTP requests may be duplicated, even when the first request succeeds.

## Migration and secrets

Workers default to v2 only (`WEBHOOK_V1_UNTIL=0`). Check who consumes your webhooks **before** changing workers. Existing external adoption could not be established from the repository. For known v1 users:

1. Confirm that their v1 parser accepts an additional version component. The previously documented key/value parser does. Coordinate a cutover with strict consumers before upgrading a sender.
2. Configure all upgraded workers with the same short, absolute `WEBHOOK_V1_UNTIL` Unix epoch deadline. It must be no later than **2027-02-01 00:00 UTC (1801440000)**. Before that instant workers send both MACs. At or after it they send only v2, including on retries of older events.
3. After every sender emits v2, switch receivers to require v2. Reject an absent or invalid v2 even if v1 is valid. Keep v1-only consumers isolated during transition; their ID and type are still unauthenticated.
4. Remove the compatibility setting once all consumers confirm v2. Rolling a sender back to v1-only causes v2 receivers to reject requests; coordinate recovery without enabling automatic fallback.

No new secret is required for v2. One per-endpoint secret signs both versions during migration. This is protocol migration, not key rotation. The service has no in-place rotation/revocation API or keyring. Protect the Fernet master key, avoid logging the one-time signing secret, and scope receiver access to it. For a compromised key, stop trusting it at the receiver immediately, disable the endpoint, provision a replacement and reconcile outstanding deliveries. Endpoint deletion cascades history. A disabled endpoint can still have an already-claimed request in flight.
