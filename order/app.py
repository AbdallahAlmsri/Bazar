"""Bazar.com order microservice: buys books through the catalog and keeps the order log (SQLite)."""
import logging
import os
import sqlite3
import sys
from contextlib import closing

from flask import Flask, jsonify

DB_PATH = os.environ.get("DB_PATH", "data/orders.db")
CATALOG_URL = os.environ.get("CATALOG_URL", "http://localhost:8081").rstrip("/")
PORT = int(os.environ.get("PORT", 8082))

logging.basicConfig(stream=sys.stdout, level=logging.INFO,
                    format="%(asctime)s [order] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("order")
logging.getLogger("werkzeug").setLevel(logging.WARNING)

app = Flask(__name__)


def get_db():
    """One connection per request: sqlite3 connections can't be shared between threads."""
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn

def row_to_dict(row):
    return {"order_id": row["order_id"], "book_id": row["book_id"], "title": row["title"],
            "price": row["price"], "timestamp": row["timestamp"]}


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
    log.info("order listening on 0.0.0.0:%d (db=%s, catalog=%s)", PORT, DB_PATH, CATALOG_URL)
    app.run(host="0.0.0.0", port=PORT, threaded=True)
