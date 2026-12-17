"""Fake catalog for testing the order service: same routes and JSON as docs/api.md, data kept in memory."""
import logging
import os
import sys
import threading
import time

import requests
from flask import Flask, jsonify, request

PORT = int(os.environ.get("PORT", 8081))
FRONTEND_URL = os.environ.get("FRONTEND_URL", "").rstrip("/")
INFO_DELAY = float(os.environ.get("INFO_DELAY", 0))

# (id, title, topic, quantity, price) - same books as the real catalog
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
                    format="%(asctime)s [fake-catalog] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("fake-catalog")
logging.getLogger("werkzeug").setLevel(logging.WARNING)

app = Flask(__name__)
books = {}
lock = threading.Lock()  # plays the role of the real catalog's atomic UPDATE


def reset(stock=None):
    """Reload the seed books. `stock` ({id: quantity}) overrides quantities, e.g. reset({2: 0}) for out-of-stock tests."""
    with lock:
        books.clear()
        for book_id, title, topic, quantity, price in SEED_BOOKS:
            books[book_id] = {"id": book_id, "title": title, "topic": topic,
                              "quantity": quantity, "price": price}
        for book_id, quantity in (stock or {}).items():
            books[book_id]["quantity"] = quantity


def invalidate(item_id):
    if not FRONTEND_URL:
        return
    try:
        requests.delete(f"{FRONTEND_URL}/cache/{item_id}", timeout=5)
    except requests.RequestException as exc:
        log.error("invalidation of %d failed: %s", item_id, exc)


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


@app.get("/search/<path:topic>")
def search(topic):
    topic = topic.strip().lower()
    with lock:
        result = [{"id": b["id"], "title": b["title"]} for b in books.values() if b["topic"] == topic]
    return jsonify(result)


@app.get("/info/<int:item_id>")
def info(item_id):
    with lock:
        book = books.get(item_id)
        if book is None:
            return jsonify({"error": f"no book with id {item_id}"}), 404
        snapshot = dict(book)
    time.sleep(INFO_DELAY)
    return jsonify(snapshot)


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

    with lock:
        book = books.get(item_id)
        if book is None:
            return jsonify({"error": f"no book with id {item_id}"}), 404
        invalidate(item_id)
        if book["quantity"] + delta < 0:
            log.info("UPDATE id=%d delta=%d REJECTED (would make stock negative)", item_id, delta)
            return jsonify({"error": "insufficient stock"}), 409
        book["quantity"] += delta
        if price is not None:
            book["price"] = float(price)
        log.info("UPDATE id=%d -> quantity=%d price=%s", item_id, book["quantity"], book["price"])
        return jsonify(dict(book))


reset()

if __name__ == "__main__":
    log.info("fake catalog listening on 0.0.0.0:%d", PORT)
    app.run(host="0.0.0.0", port=PORT, threaded=True)
