# Lab 2 design: caching, replication and consistency

## Overview

Lab 2 adds a cache and a load balancer to the front-end, and replicates the catalog and the order service on two replicas each. The sections below cover the front-end (load balancing, cache), then the back-end (catalog replication, order replication, failures), then how to run and measure everything.

## What changed in the front-end

The front-end is still the only component clients talk to, and it is still not replicated. It gained two jobs: spreading requests over the replicas of the catalog and order services, and answering repeated reads from an in-memory cache.

```
client -> front-end [ LRU cache | round-robin balancers ] -> catalog replicas
                                                          -> order replicas
catalog replica --(DELETE /cache/<id>, before it writes)--> front-end
```

## Load balancing

`frontend/balancer.py` keeps one balancer per back-end (catalog, order). Each request goes to the next replica in turn (per-request round-robin), which spreads load evenly when replicas are identical and needs no state from the replicas. The replica lists come from `CATALOG_URLS` and `ORDER_URLS`.

Failover: if a replica cannot be reached, the request goes to the next one. A read is retried after any network error. A purchase is retried only if the request provably never reached the replica (connection refused or connect timeout), so an order cannot be placed twice. If every replica fails the client gets 503.

## Cache

`frontend/cache.py` is an in-memory LRU cache, bounded by `CACHE_MAX_ITEMS` (default 128) and protected by a lock because Flask serves requests from many threads. It holds the answers to `GET /info/<id>` and `GET /search/<topic>`. Only successful (200) answers are cached, so a 404 for a missing book is never stored. Writes (purchases) are never served from the cache. The cache is integrated in the front-end process, so a lookup is a function call, not a REST call; this keeps a hit free of any network hop. Responses carry an `X-Cache: HIT|MISS` header, and `GET /cache/stats` reports hits, misses, evictions and invalidations.

## Consistency

The catalog replicas push invalidations: before a replica changes a book it calls `DELETE /cache/<id>` on the front-end, which drops that book. A read after the write therefore misses and fetches the new value. Search answers contain only ids and titles, which no write changes, so they are not invalidated.

There is a race the invalidation alone does not close: a read misses, fetches the old value from a replica, the write and its invalidation happen, and then the read stores the old value, so stale data survives the invalidation. The cache prevents this with a ticket. A reader takes `ticket(key)` before it fetches and passes it to `put`; `put` refuses the value if the key was invalidated (or the cache cleared) since. This is tested in `tests/test_cache_consistency.py` with a catalog that answers slowly, and the test fails if the ticket check is removed.

## Trade-offs

- **Cache inside the front-end vs a separate service.** Inside is faster (no network hop, 2 ms vs 5 ms) and simpler to deploy, but the cache is lost when the front-end restarts and cannot be shared between several front-ends. Since the front-end is not replicated, we chose speed and simplicity.
- **Invalidate vs update.** Invalidation is simple and idempotent; the cost is one miss after every write. Pushing the new value would save that miss but the replica would need to know the full cached shape.
- **Round-robin vs least-loaded.** Round-robin needs no feedback and is fair for equal replicas, but it is blind to a slow replica.
- **Strong consistency depends on the replicas.** The guarantee holds only if every catalog write is preceded by an invalidation. If that call fails, a stale entry can be served until it is evicted.

## Possible improvements

- A time-to-live on entries, as a safety net when an invalidation is lost.
- Remember which replica just failed and skip it for a while. Today a dead replica is tried first on every other request, which adds a connect attempt to those requests.
- Least-loaded balancing based on in-flight requests.
- Move the cache to its own service (or Redis) so several front-ends can share it, with the same invalidation endpoint.
- Authenticate the invalidation endpoint; today any container on the network can call it.

## Catalog replication

Two replicas, each with its own SQLite file. `catalog1` is the **primary** and `catalog2` the **backup**. A read is answered by whichever replica gets it. A write sent to the backup is forwarded to the primary, so one replica orders all writes. That is what stops two buyers taking the last copy on different replicas: the primary's atomic `UPDATE` from Lab 1 decides, and the other buyer gets a 409. (With two writers, each would see one copy left, both would succeed, and the replicas would then disagree.)

The primary handles a write in this order: (1) tell the front-end to drop the book, (2) write the row and increase its `version`, (3) push the new state to the backup (`POST /internal/replicate/<id>`, which applies it only if its version is newer, and is never forwarded onward, so there are no loops), (4) tell the front-end again, (5) answer. The first invalidation is the one the handout asks for. The second closes a gap: a read arriving between the first invalidation and the commit would cache the old value. Pushing the state before the second invalidation means the backup is already up to date when readers come back.

If the backup is down, the write still succeeds. Each replica pulls the other's state every few seconds (`GET /internal/state`) and takes any book with a higher version, so a replica that was down catches up within seconds of restarting. Versions make the copy safe: an old state can never overwrite a newer one, whatever order messages arrive in.

## Order replication

Two symmetric replicas, each keeping the full order log. Any replica takes any purchase, calls a catalog replica (both calls of one purchase go to the same replica, with failover to the other), then stores the order and sends it to its peer before answering. Orders never change, so merging two logs is a union by `order_id`, and a replica that missed orders pulls them when it is back.

Order ids need care because the replicas create orders independently. Replica `k` of `N` only hands out ids with `id % N == k % N`: one issues 1, 3, 5... and the other 2, 4, 6... Ids never collide and keep their meaning as plain integers, at the price of gaps (a replica skips ahead past ids it received from its peer).

## Failure behaviour

| Failure | What happens |
|---|---|
| a catalog or order replica is down | the front-end and order service skip it; reads and purchases keep working on the other |
| the catalog backup is down | writes succeed on the primary; the backup catches up when it restarts |
| the catalog primary is down | reads still work; writes return 503 (no automatic fail-over) |
| the front-end is down | catalog writes still succeed (the invalidation failure is logged), but clients cannot reach the system |
| a purchase fails midway | a purchase is never retried on another replica unless the request provably never reached the first one, so an order is never placed twice |

## Trade-offs

- **Primary/backup vs write-anywhere.** Write-anywhere would spread writes, but needs conflict handling to avoid overselling. We chose correctness for stock, and pay with an extra hop for writes that reach the backup and with write unavailability if the primary dies.
- **Synchronous push plus periodic pull.** The push keeps replicas identical at the moment a write returns, the pull repairs whatever the push missed. The cost is one extra request per write (about 6 ms in our measurements for the two invalidations, more for the replication, see `docs/experiment2.md`).
- **Two invalidations per write** cost latency but make the consistency argument simple: a stale entry cannot survive a completed write.
- **Eventual replica agreement.** While a replica is down it is stale; the front-end may read from it after it returns, before it has caught up, for at most one sync interval (5 s). The cache cannot hide this, since a replica read is cached like any other. Reading only from the primary would remove it at the cost of losing read load balancing.

## Possible improvements

- Automatic fail-over: promote the backup when the primary stops answering (needs a failure detector and a rule against two primaries).
- Make the first read after a replica restarts wait until it has caught up (return 503 from `/health` until the first sync).
- Send the replication push asynchronously, and batch the two invalidations into one call, to cut write latency.
- A versioned read, so the front-end can refuse to cache a value older than the latest invalidation it has seen.
- More than two replicas: the sync is already symmetric pull, so adding replicas mostly needs a peer list instead of one `PEER_URL`.

## How to run

```
docker compose up --build        # front-end 8080, catalogs 8081/8083, order services 8082/8084
python client/client.py demo     # scripted run through the front-end
python -m unittest tests.test_balancer tests.test_cache_unit tests.test_cache_consistency \
    tests.test_catalog_invalidation tests.test_order_failover tests.test_replication -v
bash scripts/run_experiment1.sh  # response time with and without the cache
bash scripts/run_experiment2.sh  # cache consistency and invalidation cost
```

Without Docker, every service can be started by hand with the environment variables listed in `docs/api.md`.
