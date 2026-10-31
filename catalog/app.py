"""Bazar.com catalog microservice: books, stock and prices (SQLite)."""
import logging
import os
import sqlite3
import sys
from contextlib import closing

from flask import Flask, jsonify

DB_PATH = os.environ.get("DB_PATH", "data/catalog.db")
PORT = int(os.environ.get("PORT", 8081))

# (id, title, topic, quantity, price)
SEED_BOOKS = [
    (1, "How to get a good grade in DOS in 40 minutes a day", "distributed systems", 10, 40.0),
    (2, "RPCs for Noobs", "distributed systems", 5, 50.0),
    (3, "Xen and the Art of Surviving Undergraduate School", "undergraduate school", 8, 30.0),
    (4, "Cooking for the Impatient Undergrad", "undergraduate school", 12, 25.0),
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


def init_db():
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    with closing(get_db()) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS books (
                            id INTEGER PRIMARY KEY,
                            title TEXT NOT NULL,
                            topic TEXT NOT NULL,
                            quantity INTEGER NOT NULL CHECK (quantity >= 0),
                            price REAL NOT NULL CHECK (price >= 0))""")
        if conn.execute("SELECT COUNT(*) FROM books").fetchone()[0] == 0:
            conn.executemany("INSERT INTO books VALUES (?,?,?,?,?)", SEED_BOOKS)
            log.info("database was empty - seeded %d books", len(SEED_BOOKS))


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


init_db()

if __name__ == "__main__":
    log.info("catalog listening on 0.0.0.0:%d (db=%s)", PORT, DB_PATH)
    app.run(host="0.0.0.0", port=PORT, threaded=True)