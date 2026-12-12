# Lab 2 design: front-end cache and load balancing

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
