"""Bazar.com front-end: the only service clients talk to."""
import logging
import os
import sys
from urllib.parse import quote

import requests
from flask import Flask, jsonify

from balancer import Balancer, parse_urls

CATALOG_URLS = parse_urls(os.environ.get("CATALOG_URLS") or os.environ.get("CATALOG_URL", "http://localhost:8081"))
ORDER_URLS = parse_urls(os.environ.get("ORDER_URLS") or os.environ.get("ORDER_URL", "http://localhost:8082"))
PORT = int(os.environ.get("PORT", 8080))
HTTP_TIMEOUT = float(os.environ.get("HTTP_TIMEOUT", 10))

logging.basicConfig(stream=sys.stdout, level=logging.INFO,
                    format="%(asctime)s [frontend] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("frontend")
logging.getLogger("werkzeug").setLevel(logging.WARNING)

app = Flask(__name__)

catalog = Balancer("catalog", CATALOG_URLS)
order = Balancer("order", ORDER_URLS)


def forward(balancer, method, path, what):
    """Relay a back-end's JSON body and status code; 503 if no replica answers."""
    try:
        r, replica = balancer.request(method, path, timeout=HTTP_TIMEOUT)
        try:
            body = r.json()
        except ValueError:
            body = {"error": "back-end returned a non-JSON response"}
        log.info("%s -> %s %s%s => HTTP %d", what, method, replica, path, r.status_code)
        return jsonify(body), r.status_code
    except requests.RequestException as exc:
        log.error("%s -> %s %s FAILED on every replica: %s", what, method, path, exc)
        return jsonify({"error": "back-end service unavailable"}), 503


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


@app.get("/search/<path:topic>")
def search(topic):
    return forward(catalog, "GET", f"/search/{quote(topic.strip())}", f"search({topic!r})")


@app.get("/info/<int:item_id>")
def info(item_id):
    return forward(catalog, "GET", f"/info/{item_id}", f"info({item_id})")


@app.route("/purchase/<int:item_id>", methods=["PUT", "POST"])
def purchase(item_id):
    return forward(order, "PUT", f"/purchase/{item_id}", f"purchase({item_id})")


@app.get("/orders")
def orders():
    return forward(order, "GET", "/orders", "orders()")


if __name__ == "__main__":
    log.info("front-end listening on 0.0.0.0:%d (catalog=%s, order=%s)", PORT, CATALOG_URLS, ORDER_URLS)
    app.run(host="0.0.0.0", port=PORT, threaded=True)
