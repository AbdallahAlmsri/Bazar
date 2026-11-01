# Bazar.com API contract

Three services talk to each other over HTTP/REST. Every reply is JSON, and every
error reply has the shape `{"error": "<what went wrong>"}`. Both of us code
against this file, so change it only after agreeing on the change.

| Service   | Port | Data                         |
|-----------|------|------------------------------|
| front-end | 8080 | none (forwards to back-ends) |
| catalog   | 8081 | `catalog.db` (SQLite)        |
| order     | 8082 | `orders.db` (SQLite)         |

All three also answer `GET /health` with `{"status": "ok"}` (used by the Docker healthchecks).

## Books

| id | title                                              | topic                  |
|----|----------------------------------------------------|------------------------|
| 1  | How to get a good grade in DOS in 40 minutes a day | distributed systems    |
| 2  | RPCs for Noobs                                     | distributed systems    |
| 3  | Xen and the Art of Surviving Undergraduate School  | undergraduate school   |
| 4  | Cooking for the Impatient Undergrad                | undergraduate school   |

## Catalog service (port 8081)

### `GET /search/<topic>`

Books on a topic (case-insensitive). An unknown topic is not an error.

```
GET /search/distributed%20systems
200 [{"id": 1, "title": "How to get a good grade in DOS in 40 minutes a day"},
     {"id": 2, "title": "RPCs for Noobs"}]

GET /search/cooking
200 []
```

### `GET /info/<id>`

Details of one book.

```
GET /info/2
200 {"id": 2, "title": "RPCs for Noobs", "topic": "distributed systems", "quantity": 5, "price": 50.0}

GET /info/99
404 {"error": "no book with id 99"}
```

### `PUT /update/<id>`

Change the price and/or add or remove stock. The body holds `price` (a number
>= 0), `quantity_delta` (an integer, negative to remove stock), or both. The
stock change is a single atomic UPDATE, so two buyers can never take the same
last copy. Replies with the updated book.

```
PUT /update/2   {"quantity_delta": -1}
200 {"id": 2, "title": "RPCs for Noobs", "topic": "distributed systems", "quantity": 4, "price": 50.0}

PUT /update/2   {"price": 55}
200 {"id": 2, ..., "price": 55.0}
```

| Status | When                                              |
|--------|---------------------------------------------------|
| 400    | body is missing, not JSON, or has wrong types     |
| 404    | unknown book id                                   |
| 409    | `quantity_delta` would make the stock negative    |

## Order service (port 8082)

### `PUT` or `POST /purchase/<id>`

Buy one copy. The order service asks the catalog for the book (`GET /info/<id>`),
then takes one copy with `PUT /update/<id> {"quantity_delta": -1}`. If someone
else bought the last copy between those two calls the catalog answers 409 and
the purchase fails with 409 too. Only a successful purchase is recorded.

```
POST /purchase/2
200 {"success": true, "message": "bought book RPCs for Noobs", "order_id": 1}
```

| Status | When                                   |
|--------|----------------------------------------|
| 404    | unknown book id                        |
| 409    | out of stock                           |
| 503    | the catalog service cannot be reached  |

### `GET /orders`

The order log, oldest first. Empty list if nothing was bought yet.

```
GET /orders
200 [{"order_id": 1, "book_id": 2, "title": "RPCs for Noobs", "price": 50.0,
      "timestamp": "2026-10-31T12:00:00Z"}]
```

## Front-end (port 8080)

The only service clients talk to. It exposes the same routes and forwards each
one to the right back-end, relaying the back-end's JSON body and status code.

| Route                         | Forwarded to |
|-------------------------------|--------------|
| `GET /search/<topic>`         | catalog      |
| `GET /info/<id>`              | catalog      |
| `POST` or `PUT /purchase/<id>`| order        |
| `GET /orders`                 | order        |

If the back-end cannot be reached the front-end answers
`503 {"error": "back-end service unavailable"}`.

## Test stubs

`stubs/fake_catalog.py` is an in-memory catalog that follows this contract, so the
order service can be developed and tested without the real catalog:

```
python stubs/fake_catalog.py          # listens on 8081
PORT=9081 python stubs/fake_catalog.py
```
