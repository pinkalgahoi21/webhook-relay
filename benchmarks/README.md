# Local webhook benchmark fixture

From the repository root, use Docker Compose and a Python environment with the backend development requirements installed. Use a fresh synthetic project whose alphanumeric name starts with `relayp5`. The host driver uses fixed loopback ports 18525 (API), 55485 (PostgreSQL) and 56385 (Redis). Confirm all three are free. A different project name does not isolate occupied host ports. Workers and the signed subscriber communicate over the internal lab network.

Example in PowerShell, with the Python environment activated:

```powershell
$env:PHASE5_PROJECT = 'relayp5fresh01'
docker build -t webhook-relay-api:latest ./webhook-relay
docker compose -p $env:PHASE5_PROJECT -f benchmarks/compose.yml up -d --wait postgres redis api mock-receiver worker
docker compose -p $env:PHASE5_PROJECT -f benchmarks/compose.yml exec -T postgres psql -U phase5 -d phase5 -c 'SHOW track_commit_timestamp'
python benchmarks/environment.py
Push-Location benchmarks
python -c "import httpx,measure; from common import connect; c=connect(); client=httpx.Client(trust_env=False); r=measure.case(c,client,'smoke',1,1024,2,5,workers=1); assert r['accepted']==5 and r['commits']==10 and r['duplicate_requests']==0; client.close(); c.close()"
Pop-Location
docker compose -p $env:PHASE5_PROJECT -f benchmarks/compose.yml stop
```

Check that PostgreSQL reports `on` before collecting timestamps. The dedicated Compose configuration enables this at server startup. The API applies migrations; the driver creates synthetic tenants and endpoints. Docker workers run the resource monitor and the subscriber records signed receipts and unique business effects in SQLite. Use a dedicated development Docker environment where the local image tag is available for this fixture.

The short check exercises two recipients per event. The driver compares accepted event IDs, tenant ownership, delivery rows, attempts and signed receipts before saving a result under ignored `benchmarks/results/`. Use the check for correctness. Five events do not establish throughput. For larger experiments inspect the workload and [invariants](INVARIANTS.md) first. Ingestion-only runs require workers stopped. Scaling changes replica counts. The failure driver deliberately interrupts fixture services; pass a specific scenario in a disposable project. Stop the fixture when finished and retain any evidence you need.

The performance and failure reports document earlier measurements. Their phase-specific scripts, overlays and raw inputs are private engineering evidence. The original public tooling revision is `156247b41f9a8a2a18d8dd6b723e01e0c7ec693c`. Four original Phase 5D logs are unavailable. Normal development and fresh fixture checks require no private inputs.
