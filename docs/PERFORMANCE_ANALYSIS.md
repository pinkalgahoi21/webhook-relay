# Webhook delivery performance

On this fixture, two warmed workers kept up with 36 expected deliveries/s for one minute. At 60/s for 12 seconds, they completed 43.92/s and accumulated 199 outstanding deliveries. Reducing the offer to 8/s cleared the queue in 5.45 seconds. All 4,380 measured deliveries committed exactly one subscriber operation. These are local observations for a 40 ms receiver, two subscriptions per event and a 192-second profile. Use them to interpret the queue and size a follow-up capacity test. Profile (benchmarks/results/phase5d/profile-analysis.json in engineering archive) · Durable records (benchmarks/results/phase5d/load-ledger.json in engineering archive)

## Replica scaling

Three historical batches per configuration each produced 240 successful deliveries. The measurement window begins at the first producer request and ends at the later of final ingress response and final delivery commit. End-to-end latency below begins at the event commit. Throughput is the median of the three batch rates. Each latency quantile is the median of that quantile across the three batches. The 2,880 delivery records all matched their subscriber effects. Original reconciliation (benchmarks/results/recovery.json in engineering archive) · Per-run windows and aggregates (benchmarks/results/phase5d/scaling-resources.json in engineering archive)

| Workers | Deliveries/s | Speedup | Efficiency | Gain over preceding configuration, deliveries/s | Deliveries/s per worker | End-to-end p50 / p95 / p99, seconds |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 22.73 | 1.00× | 100% | — | 22.73 | 4.95 / 9.19 / 9.62 |
| 2 | 41.68 | 1.83× | 91.7% | 18.94 | 20.84 | 2.49 / 4.46 / 4.65 |
| 4 | 67.19 | 2.96× | 73.9% | 25.51 | 16.80 | 1.26 / 2.23 / 2.36 |
| 8 | 108.47 | 4.77× | 59.6% | 41.28 | 13.56 | 0.61 / 0.95 / 1.00 |

Adding the second worker yielded 18.94 deliveries/s. Each additional worker from four to eight yielded 10.32 deliveries/s on average. Eight workers still drained these batches faster. The experiment establishes declining efficiency through eight replicas. The replica count at which total throughput stops increasing remains unknown.

![Worker throughput, completion latency, RSS and efficiency by replica count](assets/worker-scaling.png)

### Worker memory and CPU

| Workers | Summed RSS mean / median / p95 / peak, MiB | Parent / other processes mean, MiB | Peak other processes | Mean RSS growth | CPU cores used | DB connections median / peak |
|---:|---|---|---:|---:|---:|---:|
| 1 | 267.49 / 267.59 / 267.59 / 271.64 | 81.97 / 185.52 | 3 | 1.00× | 0.67 | 9 / 16 |
| 2 | 533.53 / 533.44 / 535.19 / 537.37 | 163.55 / 369.98 | 5 | 1.99× | 1.41 | 11 / 18 |
| 4 | 1,068.31 / 1,069.77 / 1,073.57 / 1,079.14 | 327.32 / 740.99 | 9 | 3.99× | 3.01 | 15 / 22 |
| 8 | 2,128.78 / 2,131.82 / 2,135.32 / 2,135.32 | 652.60 / 1,476.18 | 17 | 7.96× | 5.35 | 23 / 30 |

| Workers | Worker CPU ms per success | Summed RSS MiB·s per success | Deliveries per worker CPU-second | Deliveries/s per mean GiB of summed RSS |
|---:|---:|---:|---:|---:|
| 1 | 29.19 | 11.73 | 34.26 | 87.30 |
| 2 | 34.03 | 12.84 | 29.39 | 79.76 |
| 4 | 44.02 | 15.60 | 22.71 | 65.62 |
| 8 | 49.69 | 19.77 | 20.12 | 51.78 |

The historical collector sampled Linux worker containers approximately every 250 ms. For each window, the analysis holds a replica's most recent RSS until its next sample, sums replicas at the union of their timestamps, and pools intervals by elapsed time. This gives time-weighted mean, median and p95 and a sampled peak. All 12 windows were bracketed. CPU uses interpolated cumulative cgroup CPU counter differences at the window boundaries. One used core is one CPU-second per elapsed second. Resource-per-delivery ratios use pooled counts and elapsed resource consumption across the three batches. Database counts are separate in-window activity snapshots and include idle and monitoring connections. Each worker had a 1.5-core limit. Docker reported 12 logical CPUs and 7.46 GiB of RAM. Aggregation source (archived historical tooling, `benchmarks/phase5d_resources.py`) · Fixture environment (benchmarks/results/environment.json in engineering archive)

RSS counts shared pages in each process. Parent means cover PID 1. The remaining processes include children and intermittent helpers such as health checks. The historical peak count is an upper bound on simultaneous AnyIO children. Those samples contain neither per-child identities, proportional set size (PSS), cgroup memory charges, Python allocations, nor historical host memory pressure. The pinned profile below measures PSS and cgroup memory separately. PSS apportions shared pages, while cgroup memory includes memory charged to the container, including its sampler and cache.

## Continuous two-worker profile

The producer distributed events across 32 tenants, with a roughly 1 KiB payload, two subscriptions per event and a 40 ms controlled subscriber delay. Twenty warm-up events produced 40 effects before measurement. The unchanged per-key admission limit applied. Offered and accepted event rates matched in every stage. The expected delivery rate is twice the accepted event rate. The completion rate counts all PostgreSQL delivery commits during the wall-clock stage, including work accepted earlier. Latencies follow the cohort accepted in the named stage through its final commit. Producer and SQL samples (benchmarks/results/phase5d/load-raw.json in engineering archive) · Resource samples (benchmarks/results/phase5d/load-resources.json in engineering archive)

| Stage | Seconds | Offered = accepted events/s | Expected / completed deliveries/s | Events / effects | Outstanding peak / end | Queue p50 / p95 / p99, ms | End-to-end p50 / p95 / p99, ms |
|---|---:|---:|---|---|---|---|---|
| Low | 35 | 4 | 8 / 8.00 | 140 / 280 | 2 / 0 | 44 / 93 / 154 | 107 / 156 / 224 |
| Moderate | 45 | 10 | 20 / 19.91 | 450 / 900 | 6 / 4 | 68 / 160 / 175 | 130 / 223 / 237 |
| Near capacity | 60 | 18 | 36 / 35.97 | 1,080 / 2,160 | 12 / 6 | 105 / 183 / 208 | 168 / 246 / 273 |
| Overload | 12 | 30 | 60 / 43.92 | 360 / 720 | 200 / 199 | 2,404 / 4,184 / 4,392 | 2,467 / 4,246 / 4,458 |
| Recovery | 40 | 4 | 8 / 12.98 | 160 / 320 | 200 / 0 | 51 / 2,854 / 4,225 | 113 / 2,916 / 4,291 |

Outstanding work is reconstructed from event and delivery commit timestamps, including both unclaimed and in-flight deliveries. Queue latency measures event commit to recorded attempt start and includes claim and dispatch preparation. End-to-end measures event commit to durable delivery completion. The last overload-cohort delivery committed 4.477 s after the reduction. The whole queue first reached zero after 5.454 s while new events continued to arrive. This explains the recovery cohort's long tail despite its 113 ms median. Reconciliation matched accepted event and account IDs, two distinct endpoints per event, one successful attempt, one verified receipt and one committed business effect per delivery. Zero rate-limit rejections, retries, duplicate receipts, duplicate effects, terminal failures or eligible pending deliveries remained in this profile. Cohort reconciliation (benchmarks/results/phase5d/load-summary.json in engineering archive)

![Outstanding deliveries over time and latency quantiles by stage](assets/queue-recovery.png)

| Stage | Worker cores used | Peak summed worker RSS / PSS / cgroup memory, MiB | Peak named AnyIO children | Peak DB connections |
|---|---:|---|---:|---:|
| Low | 0.32 | 561 / 414 / 419 | 4 | 11 |
| Moderate | 0.65 | 573 / 416 / 423 | 4 | 11 |
| Near capacity | 1.14 | 574 / 420 / 426 | 4 | 12 |
| Overload | 1.41 | 566 / 420 / 426 | 4 | 11 |
| Recovery | 0.47 | 577 / 420 / 426 | 4 | 11 |

Pinned resource samples were taken about every half-second. Complete PSS was available for 98.7% and 99.2% of samples from the two workers. PSS summaries hold the previous complete snapshot over intermittent gaps. Across both workers, sampled identified child RSS reached about 375 MiB. There were no sampled zombies, cgroup OOM kills or increments to worker throttled CPU time. Host available physical memory stayed above 2.60 GiB. Sampling can miss short-lived processes or waits.

## Subprocess and connection costs

In the earlier targeted Linux comparison, the first isolated call took 1,618 ms on pinned AnyIO 4.15.1 and 1,288 ms on historical 4.16.0. Warm median round trips were about 0.53 ms on both. They include scheduling, IPC and returning the result. Explicit cancellation and join took 10.84 and 10.25 ms respectively. Both 250 ms timeout probes completed in about 261 ms, reaped the child and admitted a replacement. These single cold starts cannot distinguish version effects from startup variance. Child reuse amortizes startup, while a kill may make the next call cold. The full deadline and claim-token checks remain part of the measured worker path. Version and cleanup evidence (benchmarks/results/phase5c/dependency.json in engineering archive) · Original 40-call subprocess probe (benchmarks/results/subprocess.json in engineering archive)

Twelve fresh pinned local probes gave median costs of 7.85 ms for a new PostgreSQL connection, 0.63 ms for the first query, 0.57 ms for DNS plus TCP to the subscriber and 12.14 ms to construct the application's webhook transport. Worker dispatch creates the HTTP transport per delivery. The isolated DB process can reuse its SQLAlchemy pool. The steady-state timings therefore do not support assigning a database connection or interpreter startup to every delivery. The load fixture used HTTP. Production TLS was checked functionally in the loaded topology, and a separate TLS handshake cost distribution is unavailable. Raw connection timings (benchmarks/results/phase5d/micro.json in engineering archive)

A separate 16-way direct subscriber calibration verified and committed 160 signed requests at 135.84/s with the same 40 ms delay. This exceeded the 108.47/s maximum measured relay batch rate. The bypass removes relay scheduling, claim and completion writes and changes client behavior. It gives a reference for receiver capacity, without identifying which relay component limits throughput.

## PostgreSQL

| Path | Observed plan or statistic |
|---|---|
| Idempotency / active subscriptions | Tenant–key unique index lookup took 0.060 ms. Selecting two active recipients used the account index and took 0.074 ms. |
| Atomic fan-out | In a rolled-back transaction, an event insert took 0.903 ms and a two-delivery insert 0.705 ms. In the application profile every accepted event had both delivery rows. |
| Pending / claim | Simple due-pending selection used the queue index and took 0.048 ms. The eligibility-aware claim used ordered index access, endpoint checks and row locks with SKIP LOCKED. It took 3.591 ms and found two eligible rows amid 3,480 disabled-endpoint rows. |
| Retry scheduling / history | A representative two-delivery retry timestamp update used the event index and took 0.893 ms. Actual fenced completion uses the delivery identity and row lock. History for one delivery used its attempt index plus sorting and took 0.103 ms. Retry traffic was zero during the sustained profile. |
| Dashboard summary | The tenant-scoped event join and status aggregate used a hash join and sequential delivery scan on about 11.5k rows, taking 1.876 ms. A sequential scan at this size alone provides little basis for an index change. |

The workload's 2,796 claim statements consumed 7.54 s cumulatively, 2.697 ms per call on average. There were 4,380 delivery inserts at 0.170 ms per call and 4,380 claim-token updates at 0.104 ms. Snapshots found zero lock waiters and the deadlock counter stayed at zero. The pinned peak was 12 of 100 database sessions. Neither samples nor server execution time measure application-side pool checkout time. Sampler queries also appear in the statistics. Execution plans and relation sizes (benchmarks/results/phase5d/plans.json in engineering archive) · Statement deltas (benchmarks/results/phase5d/statement-deltas.json in engineering archive)

Event transaction age from the server transaction timestamp to commit had stage medians of 6.45–6.93 ms and p95s of 9.13–10.49 ms. These include application time within the transaction. Database size grew from 16,210,967 to 21,888,023 bytes over the measured profile (+5.41 MiB). This includes heap, index and other database storage. The post-run delivery relation including indexes occupied 4,456,448 bytes and the attempts relation 1,851,392 bytes. Retained data from earlier experiments contributes to both sizes. Transaction durations (benchmarks/results/phase5d/transaction-age.json in engineering archive) · Before and after database counters (benchmarks/results/phase5d/load-db-stats.json in engineering archive)

## What limited performance

**Queue service capacity was exceeded during the overload window.** The queue contributed 4.18 s of a 4.25 s end-to-end p95. CPU use, connection counts and sampled memory do not establish a hardware limit. Longer per-replica batch service times, per-delivery transport setup, and scanning due work for disabled endpoints are measurable costs. The attributable share of sublinear scaling for each remains open. In particular, short-lived row contention, pool waits, log I/O and connection reuse were not separately instrumented. No measured plateau establishes a universal maximum delivery rate.

**Tenants share delivery capacity.** In the retained interference experiment, one quiet request took 0.186 s in isolation. Three quiet requests during noisy traffic took 2.39–3.30 s, a 12.8–17.7× increase. All completed against the correct tenant. The noisy tenant had 100 accepted requests and 10 rate-limit rejections. Six pending and four in-flight deliveries were recorded at the quiet submission. Global due-time ordering and shared workers explain why an admitted tenant can still wait. Data isolation held in this case. The measured degradation establishes neither starvation nor a latency guarantee. Shared database and receiver contributions remain unseparated. Tenant fairness drill (benchmarks/results/phase5c/J.json in engineering archive)

**Next optimization experiments.** Measure eligible queue age and wait by tenant, and time pool checkout, transport construction and claim work independently. Compare the same claim at controlled disabled-to-active ratios before proposing an index or changing eligibility handling. Compare client/context reuse with the current path while retaining per-request destination validation, deadlines and claim fencing. If tenant tail latency is a requirement, compare per-tenant in-flight limits and round-robin or weighted scheduling against the existing order. Measure the effect on small tenants and total throughput. Longer runs, realistic receiver latency distributions and a freshly built release image would be needed for a deployment capacity estimate.

## Environment and loaded Compose

The historical matrix used AnyIO 4.16.0 from a cached image. New load used Python 3.12.16 in that Linux image with read-only pinned AnyIO 4.15.1 source and package metadata mounted. The runner verified all 16 direct requirement versions, the AnyIO import path and the image ID. No pin was changed. Workload shape also differs between the historical batches and the continuous profile, so their rates cannot measure a version effect. Runtime fingerprints (benchmarks/results/phase5d/load-runtime.json in engineering archive)

A separate root production Compose project used two workers, a private TLS subscriber with a disposable CA, production destination validation and loopback metrics. The normal event API accepted 48 events. All 48 delivery IDs matched the verified receiver inbox and 48 business operations. Success counters advanced by 16 and 32. Both published ports were reachable and both workers exited 0 without OOM after the queue drained, in 2.84 s total. This exercises the production worker topology under work and post-drain shutdown. Public ingress, TLS throughput and a shutdown with active deliveries fall outside this check. Loaded Compose evidence (benchmarks/results/phase5d/production.json in engineering archive) · Run record and handoff (remediation/PHASE_5D.md in engineering archive)
