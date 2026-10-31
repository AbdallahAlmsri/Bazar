"""Bazar.com front-end: the only service clients talk to. Forwards requests to the back-ends."""
import logging
import os
import sys
from urllib.parse import quote

import requests
from flask import Flask, jsonify

CATALOG_URL = os.environ.get("CATALOG_URL", "http://localhost:8081").rstrip("/")
ORDER_URL = os.environ.get("ORDER_URL", "http://localhost:8082").rstrip("/")
PORT = int(os.environ.get("PORT", 8080))
HTTP_TIMEOUT = float(os.environ.get("HTTP_TIMEOUT", 10))

logging.basicConfig(stream=sys.stdout, level=logging.INFO,
                    format="%(asctime)s [frontend] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("frontend")
logging.getLogger("werkzeug").setLevel(logging.WARNING)

app = Flask(__name__)


def forward(method, url, what):
    """Call a back-end and relay its JSON body and status code; 503 if it is unreachable."""
    try:
        r = requests.request(method, url, timeout=HTTP_TIMEOUT)
        try:
            body = r.json()
        except ValueError:
            body = {"error": "back-end returned a non-JSON response"}
        log.info("%s -> %s %s => HTTP %d", what, method, url, r.status_code)
        return jsonify(body), r.status_code
    except requests.RequestException as exc:
        log.error("%s -> %s %s FAILED: %s", what, method, url, exc)
        return jsonify({"error": "back-end service unavailable"}), 503


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


@app.get("/search/<path:topic>")
def search(topic):
    return forward("GET", f"{CATALOG_URL}/search/{quote(topic.strip())}", f"search({topic!r})")


@app.get("/info/<int:item_id>")
def info(item_id):
    return forward("GET", f"{CATALOG_URL}/info/{item_id}", f"info({item_id})")

@app.route("/purchase/<int:item_id>", methods=["PUT", "POST"])
def purchase(item_id):
    return forward("PUT", f"{ORDER_URL}/purchase/{item_id}", f"purchase({item_id})")


@app.get("/orders")
def orders():
    return forward("GET", f"{ORDER_URL}/orders", "orders()")

if __name__ == "__main__":
    log.info("front-end listening on 0.0.0.0:%d (catalog=%s, order=%s)", PORT, CATALOG_URL, ORDER_URL)
    app.run(host="0.0.0.0", port=PORT, threaded=True)