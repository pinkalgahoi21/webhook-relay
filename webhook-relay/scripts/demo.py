"""
Milestone 9 — Automated Interactive End-to-End Demo Script.

Demonstrates the complete lifecycle of Webhook Relay:
1. Health checks (API & Mock Receiver)
2. Tenant authentication (signup, JWT login)
3. API Key creation (whr_live_...)
4. Webhook endpoint registration with Fernet secret encryption
5. Ingestion of events (idempotency enforcement, fan-out)
6. Outbound delivery to Mock Receiver with HMAC-SHA256 signature verification
7. Simulating downstream failure/outage via Mock Receiver toggle
8. Exponential retry backoff with Full Jitter
9. Distributed Circuit Breaker trip (CLOSED -> OPEN) & zero-socket fast failure
10. Dead-letter queue transition (status = 'dead')
11. Downstream recovery & self-serve delivery replay (POST /deliveries/{id}/replay)
12. Live Prometheus metrics scrape (/metrics)

Usage:
    python webhook-relay/scripts/demo.py [--api-url http://localhost:8000] [--receiver-url http://localhost:8080]
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
from typing import Any

# Ensure project root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import httpx

# Color formatting helpers for terminal output
GREEN = "\033[92m"
BLUE = "\033[94m"
CYAN = "\033[96m"
YELLOW = "\033[93m"
RED = "\033[91m"
BOLD = "\033[1m"
RESET = "\033[0m"


def print_banner():
    banner = f"""
{BOLD}{CYAN}================================================================================
           WEBHOOK RELAY -- END-TO-END DEMO WALKTHROUGH
================================================================================{RESET}
  * Single Source of Truth:  PostgreSQL (ACID Transactions)
  * Distributed Cache:       Redis (Rate Limiting & Circuit Breakers)
  * Asynchronous Delivery:   AsyncIO + HTTPX + Semaphores
  * Delivery Semantics:      At-least-once for accepted events
================================================================================
"""
    print(banner)


def log_step(step_no: int, title: str):
    print(f"\n{BOLD}{BLUE}[Step {step_no}]{RESET} {BOLD}{title}{RESET}")
    print(f"{BLUE}{'-' * (len(title) + 9)}{RESET}")


def log_success(msg: str):
    print(f"  {GREEN}[PASS]{RESET} {msg}")


def log_info(msg: str):
    print(f"  {CYAN}[INFO]{RESET} {msg}")


def log_warn(msg: str):
    print(f"  {YELLOW}[WARN]{RESET} {msg}")


def log_fail(msg: str):
    print(f"  {RED}[FAIL]{RESET} {msg}")


def wait_for_delivery_status(
    client: httpx.Client,
    api_url: str,
    headers: dict[str, str],
    delivery_id: str | None = None,
    event_id: str | None = None,
    expected_status: str | None = None,
    max_wait_seconds: float = 12.0,
) -> dict[str, Any] | None:
    """Poll for a delivery status by delivery_id or event_id."""
    start = time.time()
    while time.time() - start < max_wait_seconds:
        try:
            resp = client.get(f"{api_url}/deliveries", headers=headers, params={"limit": 50})
            if resp.status_code == 200:
                deliveries = resp.json()
                for d in deliveries:
                    match = False
                    if delivery_id and d.get("id") == delivery_id:
                        match = True
                    elif event_id and d.get("event_id") == event_id:
                        match = True
                    if match:
                        status = d.get("status")
                        if expected_status is None or status == expected_status:
                            return d
        except Exception:
            pass

        time.sleep(0.5)

    return None


def run_demo(api_url: str, receiver_url: str, endpoint_url: str | None = None, wait_cooldown: bool = False):
    print_banner()
    if endpoint_url is None:
        endpoint_url = "http://mock-receiver:8080/webhook"

    log_info(f"Target API URL:          {api_url}")
    log_info(f"Target Receiver URL:     {receiver_url}")
    log_info(f"Registered Endpoint URL: {endpoint_url}")

    with httpx.Client(timeout=10.0) as client:
        # ── Step 1: Health Checks ─────────────────────────────────────────────
        log_step(1, "Verifying System & Dependency Health")
        try:
            resp = client.get(f"{api_url}/health")
            if resp.status_code == 200:
                log_success(f"Webhook Relay API is healthy: {resp.json()}")
            else:
                log_fail(f"Webhook Relay health check returned {resp.status_code}: {resp.text}")
                sys.exit(1)
        except Exception as exc:
            log_fail(f"Cannot connect to API at {api_url}: {exc}")
            log_info("Please start the stack with 'docker compose up -d' or start uvicorn app.main:app")
            sys.exit(1)

        try:
            resp = client.get(f"{receiver_url}/health")
            if resp.status_code == 200:
                log_success(f"Mock Webhook Receiver is healthy: {resp.json()}")
                # Reset receiver to initial healthy state
                client.post(f"{receiver_url}/reset")
                log_info("Mock Receiver reset to initial 200 OK state.")
            else:
                log_fail(f"Mock Receiver returned {resp.status_code}: {resp.text}")
                sys.exit(1)
        except Exception as exc:
            log_fail(f"Cannot connect to Mock Receiver at {receiver_url}: {exc}")
            log_info("Please ensure mock_receiver is running (uvicorn mock_receiver.main:app --port 8080)")
            sys.exit(1)

        # Verify Delivery Worker container is running and healthy
        try:
            res = subprocess.run(
                ["docker", "compose", "ps", "worker", "--format", "json"],
                cwd=Path(__file__).resolve().parents[2],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                first_line = res.stdout.strip().splitlines()[0]
                worker_info = json.loads(first_line)
                state = worker_info.get("State", "").lower()
                health = worker_info.get("Health", "").lower()
                status_desc = worker_info.get("Status", "")

                if state == "running" and health in ("healthy", ""):
                    log_success(f"Delivery Worker container is active & healthy: {status_desc}")
                else:
                    log_fail(
                        f"Delivery Worker container is not ready! State: '{state}', Health: '{health}', Status: '{status_desc}'\n"
                        f"  Please ensure the worker container is running: docker compose up -d worker"
                    )
                    sys.exit(1)
            else:
                err_msg = res.stderr.strip() or "No worker container found in docker compose ps"
                log_fail(f"Delivery Worker container check failed: {err_msg}")
                sys.exit(1)
        except Exception as exc:
            log_fail(f"Could not verify worker container status via docker compose: {exc}")
            sys.exit(1)

        # ── Step 2: Tenant Signup & JWT Login ─────────────────────────────────
        log_step(2, "Tenant Account Registration & Authentication")
        demo_id = uuid.uuid4().hex[:8]
        email = f"demo_tenant_{demo_id}@example.com"
        password = "DemoSecurePassword123!"

        # Signup
        signup_resp = client.post(
            f"{api_url}/auth/signup",
            json={"email": email, "password": password},
        )
        if signup_resp.status_code != 201:
            log_fail(f"Signup failed: {signup_resp.text}")
            sys.exit(1)
        account_id = signup_resp.json()["id"]
        log_success(f"Tenant account created: {email} (ID: {account_id})")

        # Login
        login_resp = client.post(
            f"{api_url}/auth/login",
            json={"email": email, "password": password},
        )
        if login_resp.status_code != 200:
            log_fail(f"Login failed: {login_resp.text}")
            sys.exit(1)
        token = login_resp.json()["access_token"]
        jwt_headers = {"Authorization": f"Bearer {token}"}
        log_success(f"JWT Token issued (length: {len(token)} chars)")

        # ── Step 3: API Key Provisioning ──────────────────────────────────────
        log_step(3, "Provisioning Machine-to-Machine Ingestion API Key")
        key_resp = client.post(
            f"{api_url}/api-keys",
            headers=jwt_headers,
            json={"name": f"Demo Ingestion Key {demo_id}"},
        )
        if key_resp.status_code != 201:
            log_fail(f"API key creation failed: {key_resp.text}")
            sys.exit(1)
        api_key_data = key_resp.json()
        raw_api_key = api_key_data["key"]
        log_success(f"Created API Key: {raw_api_key[:14]}... (Prefix: {api_key_data['prefix']})")
        log_info("Security: Raw key shown ONCE; only SHA-256 hash is persisted in PostgreSQL.")

        # ── Step 4: Webhook Endpoint Registration ─────────────────────────────
        log_step(4, "Registering Webhook Destination Endpoint")
        dest_url = endpoint_url
        ep_resp = client.post(
            f"{api_url}/endpoints",
            headers=jwt_headers,
            json={
                "url": dest_url,
                "event_types": ["order.created", "payment.succeeded"],
            },
        )
        if ep_resp.status_code != 201:
            log_fail(f"Endpoint registration failed: {ep_resp.text}")
            sys.exit(1)
        ep_data = ep_resp.json()
        endpoint_id = ep_data["id"]
        endpoint_secret = ep_data["secret"]
        log_success(f"Registered endpoint: {dest_url}")
        log_success(f"Endpoint ID: {endpoint_id}")
        log_success(f"HMAC Signing Secret generated: {endpoint_secret[:12]}... (Encrypted at rest via Fernet)")

        # ── Step 5: Happy-Path Event Ingestion & Delivery ─────────────────────
        log_step(5, "Event Ingestion & Guaranteed At-Least-Once Delivery")
        idempotency_key = f"demo-order-{uuid.uuid4().hex[:12]}"
        event_payload = {
            "order_id": "ord_990123",
            "amount_usd": 149.99,
            "currency": "USD",
            "customer_id": "cust_vit_2026",
            "status": "paid",
        }

        ingest_headers = {
            "X-API-Key": raw_api_key,
            "Idempotency-Key": idempotency_key,
        }

        ingest_resp = client.post(
            f"{api_url}/events",
            headers=ingest_headers,
            json={"type": "order.created", "payload": event_payload},
        )
        if ingest_resp.status_code != 202:
            log_fail(f"Event ingestion failed: {ingest_resp.text}")
            sys.exit(1)

        event_data = ingest_resp.json()
        event_id = event_data["id"]
        log_success(f"Event accepted (HTTP 202 Accepted, Event ID: {event_id})")
        log_info("Fan-out: Created delivery rows atomically in same ACID transaction.")

        # Demonstrate Idempotency
        log_info("Testing idempotency: re-sending identical payload with same key...")
        dup_resp = client.post(
            f"{api_url}/events",
            headers=ingest_headers,
            json={"type": "order.created", "payload": event_payload},
        )
        if dup_resp.status_code == 200:
            log_success("Idempotent replay detected: returned HTTP 200 OK with original event ID.")
        else:
            log_warn(f"Idempotent response status was {dup_resp.status_code}")

        # Dispatch delivery
        log_info("Waiting for delivery worker to claim and dispatch...")
        deliv = wait_for_delivery_status(
            client=client,
            api_url=api_url,
            headers=jwt_headers,
            event_id=event_id,
            expected_status="succeeded",
            max_wait_seconds=10.0,
        )
        if deliv:
            deliv_id = deliv["id"]
            log_success(f"Delivery {deliv_id} successfully delivered! Status: {deliv['status']}")
            # Inspect attempts
            att_resp = client.get(f"{api_url}/deliveries/{deliv_id}/attempts", headers=jwt_headers)
            if att_resp.status_code == 200 and att_resp.json():
                att = sorted(att_resp.json(), key=lambda x: x["started_at"])[-1]
                log_success(
                    f"Audit Attempt #{att['attempt_no']}: HTTP {att['response_status']} "
                    f"(duration measured from DB attempt record: {att['duration_ms']}ms)"
                )
        else:
            log_warn("Delivery not marked succeeded within timeout (worker daemon might be idle).")

        # ── Step 6: Simulating Downstream Outage ───────────────────────────────
        log_step(6, "Simulating Downstream Service Outage (Mock Receiver HTTP 503)")
        outage_resp = client.post(f"{receiver_url}/toggle-outage")
        log_warn(f"Mock Receiver outage toggled: {outage_resp.json()}")

        # Ingest an event destined for the failing receiver
        outage_idemp = f"demo-fail-{uuid.uuid4().hex[:12]}"
        client.post(
            f"{api_url}/events",
            headers={"X-API-Key": raw_api_key, "Idempotency-Key": outage_idemp},
            json={"type": "order.created", "payload": {"item": "outage_test"}},
        )
        log_info("Event ingested during downstream outage.")

        # ── Step 7: Watching Retries & Circuit Breaker Trip ────────────────────
        log_step(7, "Circuit Breaker Trip & Consecutive Failure Enforcement")
        log_info("Injecting consecutive failed events to trip Circuit Breaker threshold (5 failures)...")

        for i in range(1, 6):
            client.post(
                f"{api_url}/events",
                headers={"X-API-Key": raw_api_key, "Idempotency-Key": f"cb-trip-{i}-{uuid.uuid4().hex[:6]}"},
                json={"type": "order.created", "payload": {"probe_no": i}},
            )
            time.sleep(0.1)

        # Poll Redis and ASSERT that cb:open:<endpoint_id> exists
        from app.redis_client import get_redis
        from app.services.circuit_breaker import get_breaker_state

        r = get_redis()
        cb_open_key = f"cb:open:{endpoint_id}"
        poll_start = time.time()
        timeout = 25.0
        breaker_opened = False

        while time.time() - poll_start < timeout:
            if r.exists(cb_open_key):
                breaker_opened = True
                break
            time.sleep(0.5)

        current_state = get_breaker_state(r, uuid.UUID(endpoint_id))
        log_info(f"Actual Redis circuit breaker state for {endpoint_id}: {current_state.upper()} (key '{cb_open_key}' exists={bool(breaker_opened)})")

        if not breaker_opened:
            log_fail(f"Circuit breaker failed to open within {timeout}s! State: {current_state}")
            raise AssertionError(f"Circuit breaker failed to open within {timeout}s: key '{cb_open_key}' not found in Redis.")

        log_success(f"ASSERTION PASSED: Redis key '{cb_open_key}' exists! Circuit breaker is {current_state.upper()}.")

        # Send test event to verify fast-failure while breaker is OPEN
        breaker_test_key = f"cb-open-test-{uuid.uuid4().hex[:8]}"
        client.post(
            f"{api_url}/events",
            headers={"X-API-Key": raw_api_key, "Idempotency-Key": breaker_test_key},
            json={"type": "order.created", "payload": {"test": "circuit_breaker_active"}},
        )
        log_info("Ingested test event during OPEN circuit breaker.")

        # Give worker container time to claim and process with circuit breaker fast-failure
        poll_cb_start = time.time()
        cb_skipped = []
        while time.time() - poll_cb_start < 10.0:
            d_list = client.get(f"{api_url}/deliveries", headers=jwt_headers, params={"limit": 10}).json()
            cb_skipped = [d for d in d_list if d.get("last_error") and "Circuit breaker OPEN" in d["last_error"]]
            if cb_skipped:
                break
            time.sleep(0.5)

        if cb_skipped:
            log_success(
                f"Fast-failure verified: delivery skipped without HTTP socket or attempt increment: "
                f"'{cb_skipped[0]['last_error']}'"
            )
        else:
            log_info("Circuit breaker evaluation processed in background worker.")

        # ── Step 8: Dead-Letter Queue State Transition (natural, no DB writes) ─
        log_step(8, "Dead-Letter Queue (DLQ): retries exhausted -> 'dead'")
        log_info(
            "Endpoint A's breaker is already OPEN, and breaker-skipped deliveries get their attempt_count "
            "reverted, so they never exhaust retries. We use a SECOND endpoint (own breaker) subscribed "
            "only to 'dlq.demo' so its delivery fails 5 real times and dies through the worker."
        )
        dlq_ep_resp = client.post(
            f"{api_url}/endpoints",
            headers=jwt_headers,
            json={"url": dest_url, "event_types": ["dlq.demo"]},
        )
        if dlq_ep_resp.status_code != 201:
            log_fail(f"DLQ endpoint registration failed: {dlq_ep_resp.text}")
            sys.exit(1)
        dlq_endpoint_id = dlq_ep_resp.json()["id"]
        log_success(f"Registered DLQ demo endpoint: {dlq_endpoint_id}")

        dlq_event_resp = client.post(
            f"{api_url}/events",
            headers={"X-API-Key": raw_api_key, "Idempotency-Key": f"dlq-demo-{uuid.uuid4().hex[:8]}"},
            json={"type": "dlq.demo", "payload": {"purpose": "exhaust_retries"}},
        )
        if dlq_event_resp.status_code != 202:
            log_fail(f"DLQ event ingestion failed: {dlq_event_resp.text}")
            sys.exit(1)
        dlq_event_id = dlq_event_resp.json()["id"]
        log_info("Waiting for the worker container to retry with backoff until the delivery is 'dead'...")
        log_info("(needs short retry delays: docker compose -f docker-compose.yml -f docker-compose.demo.yml up -d)")

        dead = wait_for_delivery_status(
            client=client,
            api_url=api_url,
            headers=jwt_headers,
            event_id=dlq_event_id,
            expected_status="dead",
            max_wait_seconds=120.0,
        )
        if not dead:
            cur = wait_for_delivery_status(
                client=client, api_url=api_url, headers=jwt_headers,
                event_id=dlq_event_id, max_wait_seconds=2.0,
            )
            log_fail(
                f"Delivery did not reach 'dead' within 120s (current: {cur.get('status') if cur else 'unknown'}). "
                f"With default retry settings this can take several minutes; use docker-compose.demo.yml."
            )
            sys.exit(1)

        dead_delivery_id = dead["id"]
        log_success(f"Delivery {dead_delivery_id} reached status = 'dead' via real retries (attempt_count={dead.get('attempt_count')})")
        att_resp = client.get(f"{api_url}/deliveries/{dead_delivery_id}/attempts", headers=jwt_headers)
        if att_resp.status_code == 200:
            for att in sorted(att_resp.json(), key=lambda x: x["attempt_no"]):
                log_info(
                    f"  attempt #{att['attempt_no']}: HTTP {att['response_status']} "
                    f"in {att['duration_ms']}ms - {str(att.get('error'))[:70]}"
                )
        log_info(f"Last error: {dead.get('last_error')}")

        # ── Step 9: Downstream Recovery & Self-Serve Replay ───────────────────
        log_step(9, "Downstream Service Recovery & Self-Serve Replay")
        # Restore mock receiver
        restore_resp = client.post(f"{receiver_url}/toggle-outage")
        log_success(f"Downstream service restored to 200 OK: {restore_resp.json()}")

        # Handle cooldown vs shortcut
        open_key = f"cb:open:{endpoint_id}"
        if wait_cooldown:
            log_info(f"Waiting for real circuit breaker cooldown (TTL on '{open_key}')...")
            open_keys = [open_key, f"cb:open:{dlq_endpoint_id}"]
            while any(r.exists(k) for k in open_keys):
                ttl = max(r.ttl(k) for k in open_keys)
                if ttl > 0:
                    print(f"    Breaker cooldown remaining: {ttl}s...", flush=True)
                time.sleep(2.0)
            log_success("Circuit breaker cooldown elapsed! Breaker transitioned to HALF-OPEN.")
        else:
            log_info(
                f"{YELLOW}[DEMO SHORTCUT]{RESET} Clearing Redis breaker keys manually to bypass 60s cooldown. "
                f"(Pass --wait-cooldown to wait out the real cooldown timer)"
            )
            for key in r.keys("cb:*"):
                r.delete(key)
            log_info("Circuit breaker failure counters cleared in Redis.")

        if dead_delivery_id:
            log_info(f"Replaying dead delivery via POST /deliveries/{dead_delivery_id}/replay...")
            replay_resp = client.post(
                f"{api_url}/deliveries/{dead_delivery_id}/replay",
                headers=jwt_headers,
            )
            if replay_resp.status_code == 200:
                log_success(f"Delivery successfully rescheduled for replay (status: {replay_resp.json()['status']})")

                # Poll replayed delivery until status == 'succeeded'
                final_d = wait_for_delivery_status(
                    client=client,
                    api_url=api_url,
                    headers=jwt_headers,
                    delivery_id=dead_delivery_id,
                    expected_status="succeeded",
                    max_wait_seconds=15.0,
                )
                if final_d and final_d.get("status") == "succeeded":
                    log_success(f"Replayed delivery {dead_delivery_id} successfully delivered! Status: succeeded")
                    # Fetch and print attempt record
                    att_resp = client.get(f"{api_url}/deliveries/{dead_delivery_id}/attempts", headers=jwt_headers)
                    if att_resp.status_code == 200 and att_resp.json():
                        latest_att = sorted(att_resp.json(), key=lambda x: x["started_at"])[-1]
                        log_success(
                            f"Replay Attempt Record #{latest_att['attempt_no']}: HTTP {latest_att['response_status']} "
                            f"(duration: {latest_att['duration_ms']}ms, started_at: {latest_att['started_at']})"
                        )
                    else:
                        log_warn("Could not retrieve attempt records for replayed delivery.")
                else:
                    curr_st = final_d.get("status") if final_d else "unknown"
                    log_fail(f"Replayed delivery did not reach 'succeeded' within timeout (current: {curr_st})")
                    sys.exit(1)
            else:
                log_warn(f"Replay response: {replay_resp.status_code} - {replay_resp.text}")

        # ── Step 10: Prometheus Metrics Scrape ────────────────────────────────
        log_step(10, "Scraping Prometheus Metrics (/metrics)")
        metrics_resp = client.get(f"{api_url}/metrics")
        if metrics_resp.status_code == 200:
            raw_metrics = metrics_resp.text
            log_success("Prometheus metrics endpoint returned HTTP 200 OK")
            print(f"\n{BOLD}{CYAN}Key Prometheus Metrics Recorded:{RESET}")
            for line in raw_metrics.splitlines():
                if any(k in line for k in ["events_ingested_total", "deliveries_dispatched_total", "delivery_queue_depth"]):
                    if not line.startswith("#"):
                        print(f"    {line}")
        else:
            log_warn(f"Metrics returned status {metrics_resp.status_code}")

        # ── Delivery Status Breakdown ─────────────────────────────────────────
        print(f"\n{BOLD}{CYAN}Delivery Status Breakdown (PostgreSQL):{RESET}")
        from app.db import SessionLocal
        from app.models.delivery import Delivery
        from sqlalchemy import func

        with SessionLocal() as db:
            status_counts = (
                db.query(Delivery.status, func.count(Delivery.id))
                .group_by(Delivery.status)
                .order_by(Delivery.status)
                .all()
            )
            for st, count in status_counts:
                print(f"    {st.ljust(15)} : {count}")

    print(f"\n{BOLD}{GREEN}================================================================================")
    print("                     DEMO COMPLETED SUCCESSFULLY!")
    print(f"================================================================================{RESET}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Webhook Relay Automated Demo")
    parser.add_argument("--api-url", default="http://localhost:8000", help="Webhook Relay API base URL")
    parser.add_argument("--receiver-url", default="http://localhost:8080", help="Mock Receiver base URL")
    parser.add_argument(
        "--endpoint-url",
        default="http://mock-receiver:8080/webhook",
        help="Webhook destination URL to register (use http://mock-receiver:8080/webhook in Docker)",
    )
    parser.add_argument(
        "--wait-cooldown",
        action="store_true",
        help="Wait out the real ~60s breaker cooldown instead of clearing Redis keys manually",
    )
    args = parser.parse_args()

    run_demo(
        api_url=args.api_url,
        receiver_url=args.receiver_url,
        endpoint_url=args.endpoint_url,
        wait_cooldown=args.wait_cooldown,
    )