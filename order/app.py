"""Bazar.com order microservice: buys books through the catalog and keeps the order log (SQLite)."""
import logging
import os
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone

import requests
from flask import Flask, jsonify

from balancer import Balancer, parse_urls

DB_PATH = os.environ.get("DB_PATH", "data/orders.db")
CATALOG_URLS = parse_urls(os.environ.get("CATALOG_URLS") or os.environ.get("CATALOG_URL", "http://localhost:8081"))
PORT = int(os.environ.get("PORT", 8082))
HTTP_TIMEOUT = float(os.environ.get("HTTP_TIMEOUT", 10))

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
        order_id = conn.execute("INSERT INTO orders (book_id, title, price, timestamp) VALUES (?,?,?,?)",
                                (item_id, book["title"], book["price"], timestamp)).lastrowid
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
    return jsonify({"status": "ok"})


init_db()

if __name__ == "__main__":
    log.info("order listening on 0.0.0.0:%d (db=%s, catalog=%s)", PORT, DB_PATH, CATALOG_URLS)
    app.run(host="0.0.0.0", port=PORT, threaded=True)
