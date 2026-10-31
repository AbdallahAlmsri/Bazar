# Bazar.com - multi-tier online book store (DOS Lab 1)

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
