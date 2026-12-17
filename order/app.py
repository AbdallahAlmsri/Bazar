"""Bazar.com order microservice: buys books through the catalog and keeps the order log (SQLite)."""
import logging
import os
import sqlite3
import sys
import threading
import time
from contextlib import closing
from datetime import datetime, timezone

import requests
from flask import Flask, jsonify, request

from balancer import Balancer, parse_urls

DB_PATH = os.environ.get("DB_PATH", "data/orders.db")
CATALOG_URLS = parse_urls(os.environ.get("CATALOG_URLS") or os.environ.get("CATALOG_URL", "http://localhost:8081"))
PORT = int(os.environ.get("PORT", 8082))
HTTP_TIMEOUT = float(os.environ.get("HTTP_TIMEOUT", 10))
REPLICA_ID = os.environ.get("REPLICA_ID", "1")
# REPLICA_ID and REPLICA_COUNT decide which order ids this replica may issue (see next_order_id).
REPLICA_COUNT = int(os.environ.get("REPLICA_COUNT", 1))
PEER_URL = os.environ.get("PEER_URL", "").rstrip("/")
PEER_TIMEOUT = float(os.environ.get("PEER_TIMEOUT", 3))
SYNC_INTERVAL = float(os.environ.get("SYNC_INTERVAL", 5))

logging.basicConfig(stream=sys.stdout, level=logging.INFO,
                    format="%(asctime)s [order] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("order")
logging.getLogger("werkzeug").setLevel(logging.WARNING)

app = Flask(__name__)
catalog = Balancer("catalog", CATALOG_URLS)


def get_db():
    """One connection per request: sqlite3 connections can't be shared between threads."""
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn

def row_to_dict(row):
    return {"order_id": row["order_id"], "book_id": row["book_id"], "title": row["title"],
            "price": row["price"], "timestamp": row["timestamp"]}


def fail(status, message):
    return jsonify({"success": False, "message": message}), status


def next_order_id(conn):
    """Replica k of N only hands out ids that are k mod N (1, 3, 5... and 2, 4, 6... for two
    replicas), so the replicas never create the same order id, whatever the order they work in."""
    top = conn.execute("SELECT COALESCE(MAX(order_id), 0) FROM orders").fetchone()[0]
    candidate = top + 1
    # Skip ahead to the next id that belongs to this replica.
    while candidate % REPLICA_COUNT != int(REPLICA_ID) % REPLICA_COUNT:
        candidate += 1
    return candidate


def replicate_order(order):
    """Send a new order to the peer. Failure is not fatal: the periodic pull copies it later."""
    if not PEER_URL:
        return
    # One retry, then give up; the peer pulls the order later.
    for attempt in (1, 2):
        try:
            r = requests.post(f"{PEER_URL}/internal/replicate-order", json=order, timeout=PEER_TIMEOUT)
            if r.status_code == 200:
                return
        except requests.RequestException as exc:
            log.warning("replicating order %d (attempt %d) failed: %s", order["order_id"], attempt, exc)
    log.warning("order %d not replicated, the peer will pull it later", order["order_id"])


def insert_missing(conn, orders):
    """Add orders we do not have yet (orders never change, so merging two logs is a union)."""
    added = 0
    for o in orders:
        # INSERT OR IGNORE on order_id makes merging repeatable and safe.
        added += conn.execute("INSERT OR IGNORE INTO orders (order_id, book_id, title, price, timestamp) "
                              "VALUES (?,?,?,?,?)",
                              (o["order_id"], o["book_id"], o["title"], o["price"], o["timestamp"])).rowcount
    return added


def reconcile_once():
    # Pull the peer's order log and add the orders we lack.
    r = requests.get(f"{PEER_URL}/internal/orders", timeout=PEER_TIMEOUT)
    r.raise_for_status()
    with closing(get_db()) as conn, conn:
        added = insert_missing(conn, r.json())
    if added:
        log.info("SYNC pulled %d order(s) from the peer", added)


def reconcile_loop():
    # Periodic pull from the peer: repairs anything a missed push or a downtime left behind.
    while True:
        try:
            reconcile_once()
        except (requests.RequestException, ValueError, KeyError) as exc:
            log.debug("sync with peer failed: %s", exc)
        time.sleep(SYNC_INTERVAL)


@app.route("/purchase/<int:item_id>", methods=["PUT", "POST"])
def purchase(item_id):
    try:
        # step 1: ask the catalog whether the book exists and is in stock
        r, replica = catalog.request("GET", f"/info/{item_id}", timeout=HTTP_TIMEOUT)
        if r.status_code == 404:
            log.info("PURCHASE id=%d -> unknown book", item_id)
            return fail(404, f"no book with id {item_id}")
        book = r.json()
        if book["quantity"] <= 0:
            log.info("PURCHASE id=%d -> %r out of stock", item_id, book["title"])
            return fail(409, f"book {book['title']} is out of stock")

        # step 2: take one copy. The catalog's update is atomic, so if another buyer took the
        # last copy since step 1 it answers 409 instead of letting the stock go negative.
        r, _ = catalog.request("PUT", f"/update/{item_id}", prefer=replica, json={"quantity_delta": -1}, timeout=HTTP_TIMEOUT)
        if r.status_code == 409:
            log.info("PURCHASE id=%d -> %r sold out by another buyer", item_id, book["title"])
            return fail(409, f"book {book['title']} is out of stock")
        if r.status_code == 404:
            return fail(404, f"no book with id {item_id}")
        sold = r.json()
        left = sold["quantity"]
        book = {"title": sold["title"], "price": sold["price"]}
    except requests.RequestException as exc:
        log.error("PURCHASE id=%d -> catalog unreachable: %s", item_id, exc)
        return fail(503, "catalog service unavailable")

    # step 3: the copy is ours, record the order
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with closing(get_db()) as conn, conn:
        # Take the write lock first, so two purchases cannot compute the same order id.
        conn.execute("BEGIN IMMEDIATE")
        order_id = next_order_id(conn)
        conn.execute("INSERT INTO orders (order_id, book_id, title, price, timestamp) VALUES (?,?,?,?,?)",
                     (order_id, item_id, book["title"], book["price"], timestamp))
    # Push the saved order to the peer.
    replicate_order({"order_id": order_id, "book_id": item_id, "title": book["title"],
                     "price": book["price"], "timestamp": timestamp})
    print(f"bought book {book['title']}", flush=True)
    log.info("PURCHASE id=%d -> order %d, %d left", item_id, order_id, left)
    return jsonify({"success": True, "message": f"bought book {book['title']}",
                    "order_id": order_id, "book_id": item_id})


@app.get("/orders")
def orders():
    with closing(get_db()) as conn:
        rows = conn.execute("SELECT * FROM orders ORDER BY order_id").fetchall()
    log.info("ORDERS -> %d order(s)", len(rows))
    return jsonify([row_to_dict(r) for r in rows])


@app.post("/internal/replicate-order")
def replicate_order_in():
    o = request.get_json(silent=True)
    if not isinstance(o, dict) or not {"order_id", "book_id", "title", "price", "timestamp"} <= o.keys():
        return jsonify({"error": "JSON body needs order_id, book_id, title, price and timestamp"}), 400
    with closing(get_db()) as conn, conn:
        added = insert_missing(conn, [o])
    log.info("REPLICATE order %d -> %s", o["order_id"], "stored" if added else "already had it")
    return jsonify({"stored": bool(added)})


@app.get("/internal/orders")
def all_orders():
    with closing(get_db()) as conn:
        rows = conn.execute("SELECT * FROM orders ORDER BY order_id").fetchall()
    return jsonify([row_to_dict(r) for r in rows])


def init_db():
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    with closing(get_db()) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS orders (
                            order_id INTEGER PRIMARY KEY AUTOINCREMENT,
                            book_id INTEGER NOT NULL,
                            title TEXT NOT NULL,
                            price REAL NOT NULL,
                            timestamp TEXT NOT NULL)""")


@app.get("/health")
def health():
    return jsonify({"status": "ok", "replica": REPLICA_ID})


init_db()

if __name__ == "__main__":
    log.info("order replica %s of %d listening on 0.0.0.0:%d (db=%s, catalog=%s, peer=%s)",
             REPLICA_ID, REPLICA_COUNT, PORT, DB_PATH, CATALOG_URLS, PEER_URL or "none")
    # Background thread keeps the two replicas in sync.
    if PEER_URL:
        threading.Thread(target=reconcile_loop, daemon=True).start()
    app.run(host="0.0.0.0", port=PORT, threaded=True)
