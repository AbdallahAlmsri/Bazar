# Bazar.com - multi-tier online book store

Bazar.com is a small online book store with seven books, built as microservices that talk over HTTP/REST and run in separate Docker containers. The catalog and the order service each run as two replicas behind the front-end, which caches reads.

| Container | Host port | What it does                                                          |
|-----------|-----------|-----------------------------------------------------------------------|
| frontend  | 8080      | The only service clients use; LRU cache and round-robin load balancer |
| catalog1  | 8081      | Catalog replica 1, the primary: books, stock, prices (SQLite)         |
| catalog2  | 8083      | Catalog replica 2, the backup; forwards writes to the primary         |
| order1    | 8082      | Order replica 1: runs purchases through the catalog, order log (SQLite) |
| order2    | 8084      | Order replica 2: same, the two logs are kept identical                |

You can search books by topic, see a book's stock and price, and buy a book. A purchase fails if the book is out of stock.

## Run it

```
docker compose up --build
```

Then, in another terminal:

```
pip install requests
python client/client.py demo                          # scripted run: success, out of stock, errors
python client/client.py search "distributed systems"
python client/client.py info 2
python client/client.py purchase 2
python client/client.py orders
python client/client.py restock 2 5
```

### Front-end cache and replicas

The front-end keeps an LRU cache of `/info` and `/search` answers and spreads requests over the replicas of the catalog and order services (round-robin). It is configured with environment variables, which `docker-compose.yml` passes through:

| Variable          | Default                 | Meaning                                              |
|-------------------|-------------------------|------------------------------------------------------|
| `CATALOG_URLS`    | `http://catalog1:8081,http://catalog2:8081` | Comma-separated catalog replicas |
| `ORDER_URLS`      | `http://order1:8082,http://order2:8082`     | Comma-separated order replicas   |
| `CACHE_ENABLED`   | `true`                  | `false` turns the cache off (for the experiments)    |
| `CACHE_MAX_ITEMS` | `128`                   | Cache size; the least recently used entry is evicted |

```
CACHE_ENABLED=false docker compose up --build         # run without the cache
curl -i http://localhost:8080/info/1                  # X-Cache: MISS, then HIT
curl http://localhost:8080/cache/stats                # hits, misses, hit rate, evictions
curl -X POST http://localhost:8080/cache/clear        # empty the cache
```

Catalog replicas call `DELETE /cache/<id>` on the front-end before they change a book (and again after the write), so a cached entry is not served after a write. How the replicas stay in sync, and how order ids are kept unique, is described in [docs/api.md](docs/api.md).

`docker compose down -v` stops everything and wipes the databases (the catalog re-seeds the four books on the next start).

Without Docker: `pip install flask requests`, then `bash scripts/run_local.sh`.

## Tests

With the system running:

```
python -m unittest tests.test_catalog_frontend tests.test_concurrency -v
```

The order service tests start their own fake catalog, so they need nothing else running:

```
python -m unittest tests.test_order -v
```

The load balancer, the cache and the cache consistency checks start their own processes and need nothing else running:

```
python -m unittest tests.test_balancer tests.test_cache_unit tests.test_cache_consistency -v
python -m unittest tests.test_catalog_invalidation tests.test_order_failover tests.test_replication -v
```

`tests.test_replication` runs two catalog and two order replicas itself and checks sync, catch-up after a restart, failover and the last-copy race across replicas. `tests.test_concurrency` (needs `docker compose up`) also checks that the replicas agree after the race.

A full run is saved in [docs/test_results.txt](docs/test_results.txt).

## Repository layout

```
catalog/     catalog service (Flask + SQLite) and Dockerfile
order/       order service (Flask + SQLite) and Dockerfile
frontend/    front-end gateway and Dockerfile
client/      command-line client and scripted demo
stubs/       fake catalog and fake order service for testing each side alone
tests/       catalog/front-end tests, order tests, concurrency test
scripts/     run_local.sh
docs/        api.md (API contract), design.md (design document), test_results.txt
```

## Team

- Abdullah Almasri: catalog service, front-end, catalog and front-end tests, design document (overview to concurrency)
- Imad Araman: order service, docker-compose, client, order and concurrency tests, design document (trade-offs to how to run)
