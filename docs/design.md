# Bazar.com - Design Document

## 1. Overview

Bazar.com is a small online book store with four books. It is built as three microservices that talk to each other over HTTP/REST and exchange JSON:

```
client --> FRONT-END :8080 --search, info--> CATALOG :8081  (SQLite: books)
                |                                 ^
                +--purchase--> ORDER :8082 -------+   (SQLite: orders)
                                     check stock, update stock
```

| Service | Responsibility | Persistent state |
|---|---|---|
| Front-end | The only service clients talk to. Validates the request, forwards it to a back-end and relays the JSON answer and status code. | None |
| Catalog | Owns the books: id, title, topic, stock and price. Answers queries and applies updates. | SQLite file (books) |
| Order | Runs the purchase and keeps the order log. | SQLite file (orders) |

Each service is a separate Flask process running in its own Docker container. A service finds the others through environment variables (`CATALOG_URL`, `ORDER_URL`), so the three tiers can run on different machines without any code change.

## 2. REST interface

All services return JSON. Errors use standard status codes: 400 (bad request), 404 (unknown book), 409 (conflict, such as out of stock) and 503 (a back-end is unavailable).

| Service | Endpoint | Description | Success reply | Errors |
|---|---|---|---|---|
| Front-end | `GET /search/<topic>` | Books on a topic | `[{"id": 1, "title": "..."}]`, an empty list if none | 503 |
| Front-end | `GET /info/<id>` | Details of one book | `{"id", "title", "topic", "quantity", "price"}` | 404, 503 |
| Front-end | `POST` or `PUT /purchase/<id>` | Buy one copy | `{"success": true, "message": "bought book ...", "order_id": ...}` | 404, 409, 503 |
| Front-end | `GET /orders` | The order log | List of orders | 503 |
| Catalog | `GET /search/<topic>`, `GET /info/<id>` | Query by subject and by item | Same as the front-end | 404 |
| Catalog | `PUT /update/<id>` | Change the price and/or the stock. Body: `{"price": 55}` or `{"quantity_delta": -1}` | The updated book | 400, 404, 409 |
| Order | `PUT` or `POST /purchase/<id>`, `GET /orders` | Purchase and order log | Same as the front-end | 404, 409, 503 |

Both POST and PUT are accepted for purchase. Topic matching in search is case-insensitive.

## 3. How it works

**Search and info.** The front-end forwards the request to the catalog, which runs an SQL query on its database. The front-end returns the catalog's JSON and status code unchanged, so a 404 from the catalog is also a 404 for the client.

**Purchase.** The front-end forwards the request to the order service. The order service asks the catalog whether the book exists and is in stock, then decrements the stock through the catalog's update endpoint, and finally records the order and prints "bought book <name>". If the book is out of stock, the purchase fails with 409 and no order is recorded.

**Restock.** New stock arrives through the same update endpoint, with a positive `quantity_delta`. Using a change (delta) instead of an absolute number means two updates cannot overwrite each other.

**Failure handling.** If a back-end is down or too slow, the front-end does not crash. It returns 503 with a JSON error message, and logs the failure.

**Logging.** Every service logs each operation to the console, including the results of search and info queries. The client prints results as formatted tables.

## 4. Concurrency and persistence

The web framework handles each request in its own thread, so the services serve concurrent requests without any thread code of our own.

The real risk is a race on the last copy of a book. If two buyers both read "1 copy left" and both write "0", the store sells a book it does not have. We solve this in the catalog, which owns the data. The stock change is a single SQL statement with a guard:

`UPDATE books SET quantity = quantity + ? WHERE id = ? AND quantity + ? >= 0`

The check and the change happen together, so when two buyers race for the last copy only one succeeds. The other gets a 409 from the catalog, and the order service reports "out of stock" without recording an order. A `CHECK (quantity >= 0)` constraint on the table backs this up in case of a bug. The earlier stock check in the order service is only a fast path and a clearer error message. Correctness does not depend on it.

Data is stored on disk in SQLite files, so it survives restarts. SQLite is lightweight, needs no extra server, and gives us atomic statements and constraints, which a plain CSV file would not. Each request opens its own database connection, because SQLite connections cannot be shared between threads. In Docker, the database files live in volumes so they survive container restarts.

## 5. Design trade-offs

**Check stock, then decrement (two calls) instead of one.** The order service first asks the catalog for the book and only then sends the decrement. The first call is not needed for correctness, since the catalog's guarded UPDATE already refuses to oversell, but it gives a clean 404 for an unknown book and a clear "out of stock" message without touching the stock. The cost is one extra HTTP round trip per purchase.

**Stock changes as deltas.** `/update` takes `quantity_delta` rather than a new absolute quantity. A delta can be applied atomically inside one SQL statement, so two concurrent updates never overwrite each other. The trade-off is that a client cannot simply "set stock to 10"; it has to read the current value and send the difference (the client's demo does exactly that).

**The front-end only forwards.** It holds no state and does no business logic, so it can be restarted or duplicated freely. The trade-off is that every request costs one extra hop.

**SQLite, one file per service.** Each service owns its data and nobody else touches its file, which keeps the services independent. SQLite needs no extra server and gives us transactions and constraints. It serialises writers, which is fine for a store with four books but would become a bottleneck under heavy write load.

**Restock goes straight to the catalog.** The front-end has no admin route, so the client's `restock` command calls the catalog's `/update` directly. That keeps the public interface to the three operations the lab asks for, at the price of exposing the catalog's port to administrators.

## 6. Limitations

- **No distributed transaction.** If the order service crashes after the catalog decremented the stock but before the order row is written, one copy is lost from stock without an order. The window is small (one local SQLite insert) but it exists.
- **No retries.** If the catalog is down the purchase fails with 503 straight away; the client has to try again.
- **Single instance of each service.** There is no replication or load balancing, so each service is a single point of failure, and the catalog is a bottleneck for every operation.
- **No authentication.** Anyone who can reach the catalog's port can change prices and stock.
- **One copy per purchase.** Buying several copies means several requests, each of which can fail on its own.

## 7. Possible improvements

- Record the order as "pending" before decrementing the stock and mark it "done" afterwards, so a crash can be detected and repaired on restart.
- Retry calls to the catalog with a short back-off before giving up with 503.
- Cache catalog queries in the front-end and invalidate them on update, to take read load off the catalog.
- Replicate the catalog and order services behind the front-end, with a consistency protocol for the stock.
- Add an authenticated admin route on the front-end for restocking and price changes, and stop publishing the catalog's port.

## 8. How to run

**With Docker (recommended).**

```
docker compose up --build              # catalog :8081, order :8082, front-end :8080
python client/client.py demo           # scripted run of every case
python client/client.py search "distributed systems"
python client/client.py purchase 2
docker compose down -v                 # stop and wipe the databases
```

**Without Docker.** `bash scripts/run_local.sh` starts the three services as local Python processes (needs `pip install flask requests`) and stops them on Ctrl+C.

**Tests.** With the system running:

```
python -m unittest tests.test_catalog_frontend tests.test_concurrency -v
python -m unittest tests.test_order -v   # starts its own fake catalog, nothing else needed
```

The output of a full run is saved in `docs/test_results.txt`.
