"""Bazar.com catalog microservice: books, stock and prices (SQLite)."""
import logging
import os
import sqlite3
import sys
import threading
import time
from contextlib import closing

import requests
from flask import Flask, jsonify, request

DB_PATH = os.environ.get("DB_PATH", "data/catalog.db")
PORT = int(os.environ.get("PORT", 8081))
REPLICA_ID = os.environ.get("REPLICA_ID", "1")
PEER_URL = os.environ.get("PEER_URL", "").rstrip("/")
FRONTEND_URL = os.environ.get("FRONTEND_URL", "").rstrip("/")
INVALIDATE_TIMEOUT = float(os.environ.get("INVALIDATE_TIMEOUT", 2))
# PRIMARY=false makes this replica a backup that forwards its writes to the primary.
PRIMARY = os.environ.get("PRIMARY", "true").lower() not in ("0", "false", "no")
PEER_TIMEOUT = float(os.environ.get("PEER_TIMEOUT", 3))
FORWARD_TIMEOUT = float(os.environ.get("FORWARD_TIMEOUT", 10))
SYNC_INTERVAL = float(os.environ.get("SYNC_INTERVAL", 5))

if not PRIMARY and not PEER_URL:
    raise SystemExit("PRIMARY=false needs PEER_URL: a backup forwards its writes to the primary")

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


def forward_to_primary(item_id, body):
    """A backup does not write by itself: the primary orders all writes, so two replicas can
    never both sell the last copy."""
    try:
        r = requests.put(f"{PEER_URL}/update/{item_id}", json=body, timeout=FORWARD_TIMEOUT)
        return jsonify(r.json()), r.status_code
    except (requests.RequestException, ValueError) as exc:
        log.error("UPDATE id=%d -> primary unreachable: %s", item_id, exc)
        return jsonify({"error": "primary catalog replica unavailable"}), 503


def replicate_to_peer(row):
    """Push the new state of a book to the other replica. Failure is not fatal: the periodic
    pull (reconcile_once) brings the peer up to date when it is back."""
    if not PEER_URL:
        return
    payload = {"price": row["price"], "quantity": row["quantity"], "version": row["version"]}
    # One retry, then give up; reconcile_once repairs any gap later.
    for attempt in (1, 2):
        try:
            r = requests.post(f"{PEER_URL}/internal/replicate/{row['id']}", json=payload, timeout=PEER_TIMEOUT)
            if r.status_code == 200:
                return
        except requests.RequestException as exc:
            log.warning("replicating book %d (attempt %d) failed: %s", row["id"], attempt, exc)
    log.warning("book %d not replicated, the peer will catch up by itself", row["id"])


def apply_state(conn, item_id, price, quantity, version):
    """Copy a state received from the peer, only if it is newer than ours. Returns True if applied."""
    # "version < ?" applies the state only if it is newer, so old or repeated pushes are ignored.
    cur = conn.execute("UPDATE books SET price = ?, quantity = ?, version = ? WHERE id = ? AND version < ?",
                       (price, quantity, version, item_id, version))
    return cur.rowcount == 1


def reconcile_once():
    """Pull the peer's books and take every one that has a higher version than ours."""
    r = requests.get(f"{PEER_URL}/internal/state", timeout=PEER_TIMEOUT)
    r.raise_for_status()
    applied = 0
    for b in r.json():
        with closing(get_db()) as conn:
            mine = conn.execute("SELECT version FROM books WHERE id = ?", (b["id"],)).fetchone()
        if mine is None or mine["version"] >= b["version"]:
            continue
        # Drop the cached copy before taking the newer state.
        invalidate_frontend(b["id"], "sync")
        with closing(get_db()) as conn, conn:
            applied += apply_state(conn, b["id"], b["price"], b["quantity"], b["version"])
    if applied:
        log.info("SYNC pulled %d newer book(s) from the peer", applied)


def reconcile_loop():
    # Periodic pull from the peer: repairs anything a missed push or a downtime left behind.
    while True:
        try:
            reconcile_once()
        except (requests.RequestException, ValueError, KeyError) as exc:
            log.debug("sync with peer failed: %s", exc)
        time.sleep(SYNC_INTERVAL)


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

    # Backups never write: the primary orders all writes.
    if not PRIMARY:
        return forward_to_primary(item_id, body)

    # Write order: invalidate (before) -> write and bump version -> push to peer ->
    # invalidate (after) -> answer.
    invalidate_frontend(item_id, "before")
    with closing(get_db()) as conn, conn:
        # One atomic statement: the stock check and the write cannot be split by another request;
        # version + 1 marks the new state for replication.
        cur = conn.execute(
            "UPDATE books SET price = COALESCE(?, price), quantity = quantity + ?, version = version + 1 "
            "WHERE id = ? AND quantity + ? >= 0", (price, delta, item_id, delta))
        if cur.rowcount == 0:
            exists = conn.execute("SELECT 1 FROM books WHERE id = ?", (item_id,)).fetchone()
            if exists is None:
                return jsonify({"error": f"no book with id {item_id}"}), 404
            log.info("UPDATE id=%d delta=%d REJECTED (would make stock negative)", item_id, delta)
            return jsonify({"error": "insufficient stock"}), 409
        row = conn.execute("SELECT * FROM books WHERE id = ?", (item_id,)).fetchone()
    # Push to the peer, then invalidate again to catch a read that cached the old value meanwhile.
    replicate_to_peer(row)
    invalidate_frontend(item_id, "after")
    data = row_to_dict(row)
    log.info("UPDATE id=%d -> quantity=%d price=%s", item_id, data["quantity"], data["price"])
    return jsonify(data)

@app.post("/internal/replicate/<int:item_id>")
def replicate(item_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not {"price", "quantity", "version"} <= body.keys():
        return jsonify({"error": "JSON body needs 'price', 'quantity' and 'version'"}), 400
    with closing(get_db()) as conn, conn:
        if conn.execute("SELECT 1 FROM books WHERE id = ?", (item_id,)).fetchone() is None:
            return jsonify({"error": f"no book with id {item_id}"}), 404
        # Applied only if the pushed version is newer than ours.
        applied = apply_state(conn, item_id, body["price"], body["quantity"], body["version"])
    log.info("REPLICATE id=%d version=%s -> %s", item_id, body["version"], "applied" if applied else "already up to date")
    return jsonify({"applied": applied})


@app.get("/internal/state")
def state():
    with closing(get_db()) as conn:
        rows = conn.execute("SELECT id, price, quantity, version FROM books ORDER BY id").fetchall()
    return jsonify([dict(r) for r in rows])


def init_db():
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    with closing(get_db()) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS books (
                            id INTEGER PRIMARY KEY,
                            title TEXT NOT NULL,
                            topic TEXT NOT NULL,
                            quantity INTEGER NOT NULL CHECK (quantity >= 0),
                            price REAL NOT NULL CHECK (price >= 0),
                            version INTEGER NOT NULL DEFAULT 0)""")
        # Upgrade a database created before the version column existed.
        if "version" not in [c["name"] for c in conn.execute("PRAGMA table_info(books)")]:
            conn.execute("ALTER TABLE books ADD COLUMN version INTEGER NOT NULL DEFAULT 0")
        # Seed only the books that are missing; existing stock is kept.
        added = conn.executemany("INSERT OR IGNORE INTO books (id, title, topic, quantity, price) VALUES (?,?,?,?,?)",
                                 SEED_BOOKS).rowcount
        if added:
            log.info("seeded %d missing book(s)", added)


@app.get("/health")
def health():
    return jsonify({"status": "ok", "replica": REPLICA_ID, "primary": PRIMARY})


init_db()

if __name__ == "__main__":
    log.info("catalog replica %s (%s) listening on 0.0.0.0:%d (db=%s, peer=%s, front-end=%s)",
             REPLICA_ID, "primary" if PRIMARY else "backup", PORT, DB_PATH, PEER_URL or "none", FRONTEND_URL or "none")
    # Background thread keeps the two replicas in sync.
    if PEER_URL:
        threading.Thread(target=reconcile_loop, daemon=True).start()
    app.run(host="0.0.0.0", port=PORT, threaded=True)