# Experiment 1: response time with and without the cache

**Question.** What is the average response time of queries and purchases, with and without the front-end cache, and how much does the cache help?

## Setup

- Stack: `docker compose` with the front-end, one catalog and one order container (SQLite). Cache size 128 entries.
- Workload (one sequential client): 500 `GET /info/<id>` over books 1-4, 100 `GET /search/<topic>` alternating between the two topics, 50 `PUT /purchase/1`. A 20-request warm-up runs first and the cache is cleared before the measurement.
- Two vantage points, because the answer depends on where the client is:
  - **net**: the benchmark runs inside the front-end container, on the Docker network.
  - **host**: the benchmark runs on the developer's Windows machine and reaches the front-end through Docker Desktop's port forwarding.
- Run with `bash scripts/run_experiment1.sh`. Raw per-request data and summaries are in `docs/results/`, the chart is made by `python scripts/plot_results.py`.

## Results (mean response time, ms)

| Vantage | Operation | Without cache | With cache | Change |
|---|---|---:|---:|---:|
| net  | query by item (`/info`)   | 5.15  | 2.24  | -56% (2.3x faster) |
| net  | search by topic           | 4.51  | 2.79  | -38% |
| net  | purchase                  | 49.11 | 51.75 | +5% |
| host | query by item (`/info`)   | 20.18 | 15.89 | -21% |
| host | search by topic           | 18.78 | 19.29 | +3% |
| host | purchase                  | 60.69 | 63.15 | +4% |

Cache hit rate in the with-cache runs: 496 of 500 `/info` and 98 of 100 `/search` requests (99%). The 6 misses are the first request for each of the 4 books and 2 topics. Inside the network, a hit took 2.2 ms on average and a miss 5.9 ms (4 misses only, so treat that figure as indicative).

![Mean response time](results/experiment1_latency.png)

## Reading the results

- **The cache works where the client can see it.** From inside the network, cached reads are 2.3x (info) and 1.6x (search) faster. A hit never leaves the front-end, a miss costs a round trip to the catalog and a SQLite read.
- **Purchases are not helped, by design.** Writes always go to the order service, which calls the catalog and writes two databases, so they take about 50 ms with or without the cache. The 4-5% difference is within run-to-run variation (single run each).
- **From the host the gain is mostly hidden.** The host-vs-net gap (about 14-15 ms per request, with or without the cache) comes from the client side: the Windows client plus Docker Desktop's port forwarding. That fixed cost is larger than the 3 ms the cache saves, so the host-side means barely move. This is an inference from comparing the two vantage points, we did not profile Docker Desktop itself.

## Limits

One run per configuration, one sequential client, four books, and a single catalog and order container. Invalidation overhead and the latency of a miss after an invalidation are measured in Experiment 2. Every purchase here also invalidates in the replicated system, so purchase latency with the cache is expected to rise by one extra request once the catalog replicas push invalidations.

## Replicated stack

The same experiment, repeated after adding two catalog replicas (primary and backup), two order replicas and cache invalidation (`LABEL_PREFIX=repl- bash scripts/run_experiment1.sh`; data in `docs/results/*repl-*`).

| Vantage | Operation | Without cache | With cache | Change |
|---|---|---:|---:|---:|
| net  | query by item (`/info`)   | 5.32  | 2.77  | -48% |
| net  | search by topic           | 5.66  | 2.81  | -50% |
| net  | purchase                  | 89.65 | 85.43 | -5% (noise) |
| host | query by item (`/info`)   | 17.52 | 13.65 | -22% |
| host | search by topic           | 19.23 | 13.24 | -31% |
| host | purchase                  | 89.60 | 99.94 | +12% (noise) |

![Mean response time, replicated stack](results/repl-experiment1_latency.png)

- **The cache helps as much as before** (about 2x on reads, same 99% hit rate), and reads cost the same with replicas as without (5.3 ms vs 5.2 ms uncached from inside the network), because the front-end only has to pick a replica.
- **Purchases are slower with replicas**: 89.7 ms against 49.1 ms uncached from inside the network. A purchase now also copies the stock change to the backup, copies the order to the other order replica, makes two invalidation calls (Experiment 2 measures about 6 ms for those), and goes through an extra hop whenever the order service picked the backup catalog. We measured the invalidations separately but not the other parts, so we cannot say how the remaining difference splits between them.
- **Purchases are not helped by the cache**, as before; the host-side +12% is within the spread of the single runs.
