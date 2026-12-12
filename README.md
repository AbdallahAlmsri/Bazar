# Bazar.com - multi-tier online book store

Bazar.com is a small online book store with four books, built as three microservices that talk over HTTP/REST and run in separate Docker containers.

| Service   | Port | What it does                                              |
|-----------|------|-----------------------------------------------------------|
| front-end | 8080 | The only service clients use; forwards to the back-ends   |
| catalog   | 8081 | Books, stock and prices (SQLite)                          |
| order     | 8082 | Runs purchases through the catalog, keeps the order log (SQLite) |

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
| `CATALOG_URLS`    | `http://catalog:8081`   | Comma-separated catalog replicas                     |
| `ORDER_URLS`      | `http://order:8082`     | Comma-separated order replicas                       |
| `CACHE_ENABLED`   | `true`                  | `false` turns the cache off (for the experiments)    |
| `CACHE_MAX_ITEMS` | `128`                   | Cache size; the least recently used entry is evicted |

```
CACHE_ENABLED=false docker compose up --build         # run without the cache
curl -i http://localhost:8080/info/1                  # X-Cache: MISS, then HIT
curl http://localhost:8080/cache/stats                # hits, misses, hit rate, evictions
curl -X POST http://localhost:8080/cache/clear        # empty the cache
```

Catalog replicas call `DELETE /cache/<id>` on the front-end before they change a book, so a cached entry is never served after a write (see [docs/api.md](docs/api.md)).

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
```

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
