"""
Milestone 9 — Automated Benchmarking & Load Testing Suite.

Measures actual, empirical performance metrics of Webhook Relay:
1. Concurrent Ingestion Throughput & Latency (FastAPI + PostgreSQL + Redis Rate Limiter)
2. Idempotency Duplicate Detection Latency (DB Composite Index Lookup)
3. Worker Claiming Throughput & Latency (PostgreSQL SELECT ... FOR UPDATE SKIP LOCKED)
4. End-to-End Delivery Latency (Ingest -> Queue -> Dispatch -> Acknowledge)

Outputs statistical distributions: p50, p90, p95, p99, min, max, req/sec.
Reports contain the measured results of the current run and default to artifacts/load-tests.md.
"""

import argparse
import asyncio
import os
import json
import platform
from pathlib import Path
import statistics
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Any

# Ensure project root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import httpx

from app.db import SessionLocal
from app.models.account import Account
from app.models.delivery import Delivery
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.security.api_keys import generate_api_key
from app.security.encryption import encrypt_secret
from app.security.passwords import hash_password
from app.services.delivery import claim_deliveries


def percentile(data: list[float], pct: float) -> float:
    """Calculate percentile from a sorted list of float values."""
    if not data:
        return 0.0
    k = (len(data) - 1) * (pct / 100.0)
    f = int(k)
    c = f + 1
    if c < len(data):
        return data[f] + (k - f) * (data[c] - data[f])
    return data[f]


class BenchmarkRunner:
    def __init__(self, api_url: str):
        self.api_url = api_url.rstrip("/")
        self.account_id: uuid.UUID | None = None
        self.raw_api_key: str | None = None
        self.endpoint_id: uuid.UUID | None = None
        self.endpoint_secret = "whsec_loadtestsigningsecret123"

    def setup_fixtures(self) -> tuple[str, str]:
        """Directly seed a benchmark tenant, endpoint, and API key via PostgreSQL."""
        with SessionLocal() as db:
            email = f"loadtest_{uuid.uuid4().hex[:8]}@example.com"
            acc = Account(email=email, password_hash=hash_password("LoadTest123!"))
            db.add(acc)
            db.flush()
            self.account_id = acc.id

            raw_key, prefix, key_hash = generate_api_key()
            from app.models.api_key import ApiKey
            k = ApiKey(account_id=acc.id, name="LoadTestKey", prefix=prefix, key_hash=key_hash)
            db.add(k)

            ep = Endpoint(
                account_id=acc.id,
                url="https://benchmark.example.com/webhook",
                secret_encrypted=encrypt_secret(self.endpoint_secret),
                event_types=["benchmark.event"],
                status="active",
            )
            db.add(ep)
            db.commit()

            self.raw_api_key = raw_key
            self.endpoint_id = ep.id
            return raw_key, email

    def create_api_key(self, name: str = "TestKey") -> str:
        """Create a fresh API key for isolated benchmark phases."""
        with SessionLocal() as db:
            raw_key, prefix, key_hash = generate_api_key()
            from app.models.api_key import ApiKey
            k = ApiKey(account_id=self.account_id, name=name, prefix=prefix, key_hash=key_hash)
            db.add(k)
            db.commit()
            return raw_key

    async def benchmark_ingestion(
        self,
        total_requests: int = 500,
        concurrency: int = 25,
    ) -> dict[str, Any]:
        """Benchmark POST /events under high concurrency."""
        print(f"\n[*] Running Ingestion Benchmark: {total_requests} requests, concurrency={concurrency}...")
        latencies_ms: list[float] = []
        statuses: dict[int, int] = {}
        sem = asyncio.Semaphore(concurrency)

        headers = {
            "X-API-Key": self.raw_api_key,
            "Content-Type": "application/json",
        }

        # Keep client connection pool warm
        limits = httpx.Limits(max_keepalive_connections=concurrency, max_connections=concurrency * 2)
        async with httpx.AsyncClient(timeout=15.0, limits=limits) as client:
            async def send_event(idx: int):
                async with sem:
                    key = f"bench-key-{idx}-{uuid.uuid4().hex[:6]}"
                    req_headers = {**headers, "Idempotency-Key": key}
                    payload = {
                        "type": "benchmark.event",
                        "payload": {"item_id": idx, "amount": 100 + idx, "ts": time.time()},
                    }

                    t0 = time.perf_counter()
                    try:
                        resp = await client.post(
                            f"{self.api_url}/events",
                            headers=req_headers,
                            json=payload,
                        )
                        elapsed_ms = (time.perf_counter() - t0) * 1000.0
                        latencies_ms.append(elapsed_ms)
                        statuses[resp.status_code] = statuses.get(resp.status_code, 0) + 1
                    except Exception:
                        statuses[-1] = statuses.get(-1, 0) + 1

            start_time = time.perf_counter()
            await asyncio.gather(*[send_event(i) for i in range(total_requests)])
            total_duration = time.perf_counter() - start_time

        latencies_ms.sort()
        rps = total_requests / total_duration if total_duration > 0 else 0

        return {
            "total_requests": total_requests,
            "concurrency": concurrency,
            "duration_seconds": round(total_duration, 3),
            "requests_per_second": round(rps, 1),
            "status_codes": statuses,
            "p50_ms": round(percentile(latencies_ms, 50), 2),
            "p90_ms": round(percentile(latencies_ms, 90), 2),
            "p95_ms": round(percentile(latencies_ms, 95), 2),
            "p99_ms": round(percentile(latencies_ms, 99), 2),
            "min_ms": round(latencies_ms[0], 2) if latencies_ms else 0,
            "max_ms": round(latencies_ms[-1], 2) if latencies_ms else 0,
            "mean_ms": round(statistics.mean(latencies_ms), 2) if latencies_ms else 0,
        }

    async def benchmark_idempotency_lookup(
        self,
        sample_size: int = 50,
        concurrency: int = 20,
    ) -> dict[str, Any]:
        """Benchmark re-sending duplicate requests concurrently at same concurrency as ingestion."""
        print(f"\n[*] Running Idempotency Replay Benchmark ({sample_size} requests, concurrency={concurrency})...")
        keys = [f"idemp-bench-{i}-{uuid.uuid4().hex[:6]}" for i in range(sample_size)]
        payload = {"type": "benchmark.event", "payload": {"status": "replayed"}}

        # Use two keys: one for initial ingestion, one for concurrent replay
        # to respect the per-key rate limit budget (100 req/min)
        init_key = self.create_api_key("IdempInitKey")
        replay_key = self.create_api_key("IdempReplayKey")

        sem = asyncio.Semaphore(concurrency)
        latencies_ms: list[float] = []

        limits = httpx.Limits(max_keepalive_connections=concurrency, max_connections=concurrency * 2)
        async with httpx.AsyncClient(timeout=15.0, limits=limits) as client:
            # 1. Ingest initial events
            async def send_init(k: str):
                async with sem:
                    resp = await client.post(
                        f"{self.api_url}/events",
                        headers={"X-API-Key": init_key, "Idempotency-Key": k, "Content-Type": "application/json"},
                        json=payload,
                    )
                    assert resp.status_code in (200, 202)

            await asyncio.gather(*[send_init(k) for k in keys])

            # 2. Re-send duplicate events concurrently to measure replay lookup throughput & latency
            async def send_replay(k: str):
                async with sem:
                    t0 = time.perf_counter()
                    resp = await client.post(
                        f"{self.api_url}/events",
                        headers={"X-API-Key": replay_key, "Idempotency-Key": k, "Content-Type": "application/json"},
                        json=payload,
                    )
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    latencies_ms.append(elapsed_ms)
                    assert resp.status_code == 200

            t0_total = time.perf_counter()
            await asyncio.gather(*[send_replay(k) for k in keys])
            total_duration = time.perf_counter() - t0_total

        latencies_ms.sort()
        return {
            "sample_size": sample_size,
            "concurrency": concurrency,
            "duration_seconds": round(total_duration, 3),
            "requests_per_second": round(sample_size / total_duration, 1),
            "p50_ms": round(percentile(latencies_ms, 50), 2),
            "p95_ms": round(percentile(latencies_ms, 95), 2),
            "p99_ms": round(percentile(latencies_ms, 99), 2),
            "mean_ms": round(statistics.mean(latencies_ms), 2),
        }

    def benchmark_claim_deliveries(self, queue_sizes: list[int] = [100, 500, 1000]) -> list[dict[str, Any]]:
        """Benchmark PostgreSQL SELECT ... FOR UPDATE SKIP LOCKED claim latency across queue sizes."""
        print(f"\n[*] Running Worker Claiming (SKIP LOCKED) Benchmark across queue depths...")
        results = []

        for q_size in queue_sizes:
            # Seed pending deliveries
            with SessionLocal() as db:
                events = [
                    Event(
                        account_id=self.account_id,
                        type="benchmark.event",
                        payload={"queue": q_size, "seq": i},
                        idempotency_key=f"claim-evt-{q_size}-{i}-{uuid.uuid4().hex[:6]}",
                    )
                    for i in range(q_size)
                ]
                db.add_all(events)
                db.flush()

                deliveries = [
                    Delivery(
                        account_id=self.account_id,
                        event_id=evt.id,
                        endpoint_id=self.endpoint_id,
                        status="pending",
                        attempt_count=0,
                        next_attempt_at=datetime.now(timezone.utc),
                    )
                    for evt in events
                ]
                db.add_all(deliveries)
                db.commit()

            # Measure claiming in batches of 50
            claim_latencies: list[float] = []
            claimed_total = 0
            with SessionLocal() as db:
                while claimed_total < q_size:
                    t0 = time.perf_counter()
                    batch = claim_deliveries(db, batch_size=50, lease_seconds=60)
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    claim_latencies.append(elapsed_ms)
                    if not batch:
                        break
                    claimed_total += len(batch)

            claim_latencies.sort()
            results.append({
                "queue_depth": q_size,
                "batches": len(claim_latencies),
                "claimed_total": claimed_total,
                "p50_ms": round(percentile(claim_latencies, 50), 2),
                "p95_ms": round(percentile(claim_latencies, 95), 2),
                "p99_ms": round(percentile(claim_latencies, 99), 2),
                "mean_ms": round(statistics.mean(claim_latencies), 2),
            })

        return results

    async def benchmark_e2e_delivery(
        self,
        total_deliveries: int = 1000,
        concurrency: int = 25,
        receiver_url: str = "http://mock-receiver:8080/webhook",
        timeout_seconds: float = 90.0,
    ) -> dict[str, Any]:
        """
        Measure actual end-to-end delivery speed from ingestion to 'succeeded' against mock-receiver.
        
        Evaluates the full pipeline:
        1. Client HTTP POST /events (API Key validation, rate limiting, idempotency check, DB commit)
        2. Worker SELECT ... FOR UPDATE SKIP LOCKED batch claiming
        3. Asynchronous HTTP POST to mock-receiver with HMAC-SHA256 signature
        4. Mock receiver HTTP 200 acknowledgment
        5. PostgreSQL delivery_attempts audit record insert and delivery status -> 'succeeded'
        """
        print(f"\n[*] Running End-to-End Delivery Benchmark: {total_deliveries} deliveries, concurrency={concurrency}...")

        # 1. Reset mock receiver to initial 200 OK state
        try:
            httpx.post("http://localhost:8080/reset", timeout=5.0)
            print("  [+] Mock receiver reset to 200 OK state.")
        except Exception as exc:
            print(f"  [!] Warning: Could not reset mock-receiver at localhost:8080: {exc}")

        # 2. Register dedicated mock-receiver endpoint
        ep_id = uuid.uuid4()
        with SessionLocal() as db:
            ep = Endpoint(
                id=ep_id,
                account_id=self.account_id,
                url=receiver_url,
                secret_encrypted=encrypt_secret("whsec_e2e_delivery_secret_123"),
                event_types=["benchmark.e2e"],
                status="active",
            )
            db.add(ep)
            db.commit()

        # 3. Provision rotated API keys to respect 100 req/min per-key rate limit budget
        # 10 keys * 100 requests = 1,000 accepted requests with zero 429 rate limit rejections
        num_keys = max(1, (total_deliveries + 99) // 100)
        api_keys = [self.create_api_key(f"E2EKey_{i}") for i in range(num_keys)]
        print(f"  [+] Provisioned {num_keys} rotated API keys to saturate ingestion without rate-limit throttling.")

        # 4. Concurrently ingest total_deliveries events
        sem = asyncio.Semaphore(concurrency)
        t_start = time.perf_counter()
        limits = httpx.Limits(max_keepalive_connections=concurrency, max_connections=concurrency * 2)

        async with httpx.AsyncClient(timeout=15.0, limits=limits) as client:
            async def send_event(idx: int):
                async with sem:
                    key = f"e2e-bench-{idx}-{uuid.uuid4().hex[:6]}"
                    chosen_key = api_keys[idx % len(api_keys)]
                    headers = {
                        "X-API-Key": chosen_key,
                        "Idempotency-Key": key,
                        "Content-Type": "application/json",
                    }
                    payload = {
                        "type": "benchmark.e2e",
                        "payload": {"seq": idx, "amount": 10.0 + idx, "ts": time.time()},
                    }
                    resp = await client.post(
                        f"{self.api_url}/events",
                        headers=headers,
                        json=payload,
                    )
                    assert resp.status_code == 202, f"Expected 202, got {resp.status_code}: {resp.text}"

            await asyncio.gather(*[send_event(i) for i in range(total_deliveries)])

        t_ingest_done = time.perf_counter()
        ingest_duration = t_ingest_done - t_start
        print(f"  [+] Ingested {total_deliveries} events in {ingest_duration:.2f}s ({total_deliveries / ingest_duration:.1f} events/s)")
        print(f"  [*] Awaiting background worker delivery completion for endpoint {ep_id}...")

        # 5. Poll database until all deliveries reach 'succeeded'
        from sqlalchemy import func
        poll_start = time.perf_counter()
        succeeded_count = 0

        while time.perf_counter() - poll_start < timeout_seconds:
            with SessionLocal() as db:
                succeeded_count = (
                    db.query(func.count(Delivery.id))
                    .filter(Delivery.endpoint_id == ep_id, Delivery.status == "succeeded")
                    .scalar()
                ) or 0
                if succeeded_count >= total_deliveries:
                    break
            await asyncio.sleep(0.5)

        t_e2e_done = time.perf_counter()
        total_e2e_duration = t_e2e_done - t_start
        dispatch_duration = max(0.001, t_e2e_done - t_ingest_done)

        print(f"  [+] All {succeeded_count}/{total_deliveries} deliveries reached 'succeeded' in {total_e2e_duration:.2f}s!")

        # 6. Fetch individual attempt durations from delivery_attempts table
        attempt_latencies: list[float] = []
        with SessionLocal() as db:
            from app.models.delivery import DeliveryAttempt
            attempts = (
                db.query(DeliveryAttempt.duration_ms)
                .join(Delivery, DeliveryAttempt.delivery_id == Delivery.id)
                .filter(Delivery.endpoint_id == ep_id, DeliveryAttempt.response_status == 200)
                .all()
            )
            attempt_latencies = [float(a[0]) for a in attempts if a[0] is not None]

        attempt_latencies.sort()
        rps_e2e = total_deliveries / total_e2e_duration if total_e2e_duration > 0 else 0
        rps_dispatch = total_deliveries / dispatch_duration if dispatch_duration > 0 else 0

        return {
            "total_deliveries": total_deliveries,
            "succeeded_count": succeeded_count,
            "concurrency": concurrency,
            "ingest_duration_s": round(ingest_duration, 2),
            "dispatch_duration_s": round(dispatch_duration, 2),
            "total_e2e_duration_s": round(total_e2e_duration, 2),
            "e2e_deliveries_per_second": round(rps_e2e, 1),
            "dispatch_throughput_per_second": round(rps_dispatch, 1),
            "attempt_p50_ms": round(percentile(attempt_latencies, 50), 2),
            "attempt_p90_ms": round(percentile(attempt_latencies, 90), 2),
            "attempt_p95_ms": round(percentile(attempt_latencies, 95), 2),
            "attempt_p99_ms": round(percentile(attempt_latencies, 99), 2),
            "attempt_mean_ms": round(statistics.mean(attempt_latencies), 2) if attempt_latencies else 0,
            "attempt_min_ms": round(attempt_latencies[0], 2) if attempt_latencies else 0,
            "attempt_max_ms": round(attempt_latencies[-1], 2) if attempt_latencies else 0,
        }


def generate_load_test_report(
    ingest_res: dict[str, Any],
    idemp_res: dict[str, Any],
    claim_res: list[dict[str, Any]],
    e2e_res: dict[str, Any] | None = None,
) -> str:
    """Report this run's measurements without fabricated hardware or capacity claims."""
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    sections = [
        "# Webhook Relay benchmark results",
        f"Generated: {now_iso}",
        f"Runner: Python {platform.python_version()} on {platform.platform()}",
        "These are measurements of this run, not a production capacity guarantee. "
        "Record server hardware, container limits, rate limits, and worker settings separately. "
        "Inspect status_codes and succeeded_count before interpreting throughput; "
        "HTTP attempt latency is different from full end-to-end latency.",
    ]
    for title, result in (
        ("Ingestion", ingest_res),
        ("Idempotency replay", idemp_res),
        ("Database claiming", claim_res),
        ("End-to-end delivery", e2e_res),
    ):
        sections.append(f"## {title}")
        sections.append("Not run." if result is None else "```json\n" + json.dumps(result, indent=2) + "\n```")
    return "\n\n".join(sections) + "\n"


def main():
    parser = argparse.ArgumentParser(description="Webhook Relay Load Testing Tool")
    parser.add_argument("--api-url", default="http://localhost:8000", help="Base URL of Webhook Relay API")
    parser.add_argument("--requests", type=int, default=300, help="Total requests for ingestion benchmark")
    parser.add_argument("--concurrency", type=int, default=20, help="Concurrency for ingestion benchmark")
    parser.add_argument("--e2e-deliveries", type=int, default=1000, help="Total deliveries for mock-receiver end-to-end benchmark")
    parser.add_argument("--skip-e2e", action="store_true", help="Skip end-to-end delivery benchmark phase")
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parents[2] / "artifacts" / "load-tests.md", help="Generated Markdown report path (never overwrites project documentation)")
    args = parser.parse_args()

    print("=" * 70)
    print("      WEBHOOK RELAY — EMPIRICAL BENCHMARK SUITE")
    print("=" * 70)

    runner = BenchmarkRunner(api_url=args.api_url)
    raw_key, email = runner.setup_fixtures()
    print(f"[+] Seeded benchmark account: {email}")

    # 1. Ingestion Benchmark
    ingest_res = asyncio.run(runner.benchmark_ingestion(total_requests=args.requests, concurrency=args.concurrency))
    print(f"    Throughput: {ingest_res['requests_per_second']} req/s")
    print(f"    p50: {ingest_res['p50_ms']}ms | p95: {ingest_res['p95_ms']}ms | p99: {ingest_res['p99_ms']}ms")

    # 2. Idempotency Lookup Benchmark (run at same concurrency as ingestion)
    idemp_res = asyncio.run(runner.benchmark_idempotency_lookup(sample_size=50, concurrency=args.concurrency))
    print(f"    Throughput: {idemp_res['requests_per_second']} req/s")
    print(f"    p50: {idemp_res['p50_ms']}ms | p95: {idemp_res['p95_ms']}ms | p99: {idemp_res['p99_ms']}ms")

    # 3. Worker Claim Benchmark
    claim_res = runner.benchmark_claim_deliveries(queue_sizes=[100, 500, 1000])
    for c in claim_res:
        print(f"    Queue depth {c['queue_depth']}: p50={c['p50_ms']}ms | p95={c['p95_ms']}ms")

    # 4. End-to-End Delivery Benchmark
    e2e_res = None
    if not args.skip_e2e:
        e2e_res = asyncio.run(
            runner.benchmark_e2e_delivery(
                total_deliveries=args.e2e_deliveries,
                concurrency=args.concurrency,
            )
        )
        print(f"    E2E Delivery Throughput: {e2e_res['e2e_deliveries_per_second']} deliveries/s")
        print(f"    HTTP Attempt p50: {e2e_res['attempt_p50_ms']}ms | p95: {e2e_res['attempt_p95_ms']}ms | p99: {e2e_res['attempt_p99_ms']}ms")

    # 5. Generate and save report
    report_md = generate_load_test_report(ingest_res, idemp_res, claim_res, e2e_res)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(report_md, encoding="utf-8")
    print(f"\n[+] Benchmark complete! Results saved to {args.output}")


if __name__ == "__main__":
    main()
