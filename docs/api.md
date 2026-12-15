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
| 5  | How to finish Project 3 on time                    | course projects        |
| 6  | Why theory classes are so hard.                    | theory classes         |
| 7  | Spring in the Pioneer Valley                       | spring break           |

Books 5-7 were added in Lab 2. They are inserted into an existing database on startup if
they are missing, so volumes created in Lab 1 pick them up without being wiped. Stock and
price of books that already exist are never overwritten.

## Catalog service (port 8081)

Environment: `PORT`, `DB_PATH`, and for replicas `REPLICA_ID` (name shown in `/health`),
`PEER_URL` (the other catalog replica) and `FRONTEND_URL` (where invalidations are sent).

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

### Catalog replication (Lab 2)

Two catalog replicas keep identical copies of the books, each with its own database file.
One is the **primary** (`PRIMARY=true`, the default) and the other the **backup**
(`PRIMARY=false`, with `PEER_URL` pointing at the primary).

- Reads (`/search`, `/info`) are answered by whichever replica receives them.
- Writes (`/update`) can be sent to either replica. A backup forwards them to the primary
  and relays its answer (503 if the primary is down), so all writes are ordered by one
  replica and two buyers can never take the same last copy on different replicas.
- The primary, for each successful write: asks the front-end to drop the book (before),
  writes, bumps the book's `version`, pushes the new state to the backup, then asks the
  front-end to drop the book again (after).
- Every `SYNC_INTERVAL` seconds (default 5) each replica pulls the other's books and takes
  any with a higher `version`. A replica that was down catches up by itself.

Internal routes, used only between the replicas:

| Route                            | Meaning                                                                  |
|----------------------------------|--------------------------------------------------------------------------|
| `POST /internal/replicate/<id>`  | Body `{"price", "quantity", "version"}`. Applied only if `version` is newer than the stored one; replies `{"applied": true/false}`. Never forwarded onward, so there are no loops. |
| `GET /internal/state`            | `[{"id", "price", "quantity", "version"}, ...]` for every book.          |

Extra environment variables: `PRIMARY`, `PEER_TIMEOUT` (seconds, default 3),
`FORWARD_TIMEOUT` (default 10), `SYNC_INTERVAL`. `/health` also shows `replica` and `primary`.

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

### Order replication (Lab 2)

Two order replicas each keep a full copy of the order log in their own database, so
`GET /orders` gives the same answer from either one. They are symmetric: any replica takes
any purchase. Environment: `REPLICA_ID` (1, 2, ...), `REPLICA_COUNT` (default 1), `PEER_URL`,
`PEER_TIMEOUT`, `SYNC_INTERVAL`, and `CATALOG_URLS` (comma-separated catalog replicas; a
purchase keeps both of its catalog calls on the same replica and fails over if it is down).

- **Order ids.** Replica `k` of `N` only creates ids with `id % N == k % N`, so with two
  replicas one issues 1, 3, 5... and the other 2, 4, 6... and the ids never collide. Ids are
  unique and increasing, but not consecutive: a replica skips ahead past the ids it received
  from its peer.
- **Replication.** After recording an order the replica sends it to its peer and then
  answers the client. If the peer is down, it pulls what it missed (`GET /internal/orders`,
  union by `order_id`) every `SYNC_INTERVAL` seconds once it is back. Orders never change,
  so merging two logs is a plain union.

| Route                              | Meaning                                                              |
|------------------------------------|----------------------------------------------------------------------|
| `POST /internal/replicate-order`   | Body is one order (`order_id`, `book_id`, `title`, `price`, `timestamp`). Stored if new; replies `{"stored": true/false}`. Never forwarded onward. |
| `GET /internal/orders`             | Every order, as in `GET /orders`.                                    |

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

### Replication and load balancing (Lab 2)

The catalog and the order service each run as two replicas. The front-end is not replicated.
It reads the replica lists from environment variables (comma-separated; the single
`CATALOG_URL` / `ORDER_URL` of Lab 1 still work):

```
CATALOG_URLS=http://catalog1:8081,http://catalog2:8081
ORDER_URLS=http://order1:8082,http://order2:8082
```

Requests are spread round-robin, one request at a time. If a replica is down, a read is
retried on the next replica. A write (purchase) is retried only if it provably never reached
the replica, so an order is never placed twice. If every replica is down the answer is 503.

### Cache invalidation (Lab 2)

The front-end keeps an in-memory LRU cache of `GET /info/<id>` and `GET /search/<topic>`
answers (`CACHE_ENABLED`, `CACHE_MAX_ITEMS`). Before a catalog replica changes a book in its
database it must tell the front-end to forget that book:

| Route                      | Meaning                                                        |
|----------------------------|----------------------------------------------------------------|
| `DELETE /cache/<id>`       | Drop book `<id>` from the cache. Reply `200 {"invalidated": true}` if it was cached, `{"invalidated": false}` if not. Always 200. |
| `POST /cache/clear`        | Empty the cache (used between experiments).                    |
| `GET /cache/stats`         | Hits, misses, hit rate, size, evictions, invalidations.        |

Catalog replicas find the front-end through the `FRONTEND_URL` environment variable.


## Test stubs

`stubs/fake_catalog.py` is an in-memory catalog that follows this contract, so the
order service can be developed and tested without the real catalog:

```
python stubs/fake_catalog.py          # listens on 8081
PORT=9081 python stubs/fake_catalog.py
```
