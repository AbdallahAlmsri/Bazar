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