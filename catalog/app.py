"""Bazar.com catalog microservice: books, stock and prices (SQLite)."""
import logging
import os
import sqlite3
import sys
from contextlib import closing

import requests
from flask import Flask, jsonify, request

DB_PATH = os.environ.get("DB_PATH", "data/catalog.db")
PORT = int(os.environ.get("PORT", 8081))
REPLICA_ID = os.environ.get("REPLICA_ID", "1")
PEER_URL = os.environ.get("PEER_URL", "").rstrip("/")
FRONTEND_URL = os.environ.get("FRONTEND_URL", "").rstrip("/")
INVALIDATE_TIMEOUT = float(os.environ.get("INVALIDATE_TIMEOUT", 2))

# (id, title, topic, quantity, price)
SEED_BOOKS = [
    (1, "How to get a good grade in DOS in 40 minutes a day", "distributed systems", 10, 40.0),
    (2, "RPCs for Noobs", "distributed systems", 5, 50.0),
    (3, "Xen and the Art of Surviving Undergraduate School", "undergraduate school", 8, 30.0),
    (4, "Cooking for the Impatient Undergrad", "undergraduate school", 12, 25.0),
    (5, "How to finish Project 3 on time", "course projects", 10, 35.0),
    (6, "Why theory classes are so hard.", "theory classes", 10, 28.0),
    (7, "Spring in the Pioneer Valley", "spring break", 10, 45.0),
]

logging.basicConfig(stream=sys.stdout, level=logging.INFO,
                    format="%(asctime)s [catalog] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("catalog")
logging.getLogger("werkzeug").setLevel(logging.WARNING)

app = Flask(__name__)


def get_db():
    """One connection per request: sqlite3 connections can't be shared between threads."""
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn

def row_to_dict(row):
    return {"id": row["id"], "title": row["title"], "topic": row["topic"],
            "quantity": row["quantity"], "price": row["price"]}


def invalidate_frontend(item_id, when):
    """Tell the front-end to drop its cached copy of a book. A failure is logged, not fatal."""
    if not FRONTEND_URL:
        return
    try:
        requests.delete(f"{FRONTEND_URL}/cache/{item_id}", timeout=INVALIDATE_TIMEOUT)
    except requests.RequestException as exc:
        log.warning("cache invalidation of book %d (%s write) failed: %s", item_id, when, exc)


@app.get("/search/<path:topic>")
def search(topic):
    topic = topic.strip()
    with closing(get_db()) as conn:
        rows = conn.execute("SELECT id, title FROM books WHERE LOWER(topic) = LOWER(?) ORDER BY id",
                            (topic,)).fetchall()
    result = [{"id": r["id"], "title": r["title"]} for r in rows]
    log.info("QUERY-BY-SUBJECT topic=%r -> %d match(es)", topic, len(result))
    for b in result:
        log.info("    %d  %s", b["id"], b["title"])
    return jsonify(result)


@app.get("/info/<int:item_id>")
def info(item_id):
    with closing(get_db()) as conn:
        row = conn.execute("SELECT * FROM books WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        log.info("QUERY-BY-ITEM id=%d -> not found", item_id)
        return jsonify({"error": f"no book with id {item_id}"}), 404
    data = row_to_dict(row)
    log.info("QUERY-BY-ITEM id=%d -> %r quantity=%d price=%s",
             item_id, data["title"], data["quantity"], data["price"])
    return jsonify(data)

@app.route("/update/<int:item_id>", methods=["PUT", "POST"])
def update(item_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not ({"price", "quantity_delta"} & body.keys()):
        return jsonify({"error": "JSON body needs 'price' and/or 'quantity_delta'"}), 400
    price = body.get("price")
    delta = body.get("quantity_delta", 0)
    if (price is not None and (isinstance(price, bool) or not isinstance(price, (int, float)) or price < 0)) \
            or isinstance(delta, bool) or not isinstance(delta, int):
        return jsonify({"error": "'price' must be a number >= 0, 'quantity_delta' an integer"}), 400

    invalidate_frontend(item_id, "before")
    with closing(get_db()) as conn, conn:
        cur = conn.execute(
            "UPDATE books SET price = COALESCE(?, price), quantity = quantity + ? "
            "WHERE id = ? AND quantity + ? >= 0", (price, delta, item_id, delta))
        if cur.rowcount == 0:
            exists = conn.execute("SELECT 1 FROM books WHERE id = ?", (item_id,)).fetchone()
            if exists is None:
                return jsonify({"error": f"no book with id {item_id}"}), 404
            log.info("UPDATE id=%d delta=%d REJECTED (would make stock negative)", item_id, delta)
            return jsonify({"error": "insufficient stock"}), 409
        row = conn.execute("SELECT * FROM books WHERE id = ?", (item_id,)).fetchone()
    invalidate_frontend(item_id, "after")
    data = row_to_dict(row)
    log.info("UPDATE id=%d -> quantity=%d price=%s", item_id, data["quantity"], data["price"])
    return jsonify(data)

def init_db():
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    with closing(get_db()) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS books (
                            id INTEGER PRIMARY KEY,
                            title TEXT NOT NULL,
                            topic TEXT NOT NULL,
                            quantity INTEGER NOT NULL CHECK (quantity >= 0),
                            price REAL NOT NULL CHECK (price >= 0))""")
        added = conn.executemany("INSERT OR IGNORE INTO books VALUES (?,?,?,?,?)", SEED_BOOKS).rowcount
        if added:
            log.info("seeded %d missing book(s)", added)


@app.get("/health")
def health():
    return jsonify({"status": "ok", "replica": REPLICA_ID})


init_db()

if __name__ == "__main__":
    log.info("catalog replica %s listening on 0.0.0.0:%d (db=%s, peer=%s, front-end=%s)",
             REPLICA_ID, PORT, DB_PATH, PEER_URL or "none", FRONTEND_URL or "none")
    app.run(host="0.0.0.0", port=PORT, threaded=True)