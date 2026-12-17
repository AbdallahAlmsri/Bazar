"""Bazar.com front-end: the only service clients talk to."""
import logging
import os
import sys
from urllib.parse import quote

import requests
from flask import Flask, jsonify

from balancer import Balancer, parse_urls
from cache import LRUCache

CATALOG_URLS = parse_urls(os.environ.get("CATALOG_URLS") or os.environ.get("CATALOG_URL", "http://localhost:8081"))
ORDER_URLS = parse_urls(os.environ.get("ORDER_URLS") or os.environ.get("ORDER_URL", "http://localhost:8082"))
PORT = int(os.environ.get("PORT", 8080))
HTTP_TIMEOUT = float(os.environ.get("HTTP_TIMEOUT", 10))
# Set CACHE_ENABLED=false to turn the cache off.
CACHE_ENABLED = os.environ.get("CACHE_ENABLED", "true").lower() not in ("0", "false", "no")
CACHE_MAX_ITEMS = int(os.environ.get("CACHE_MAX_ITEMS", 128))

logging.basicConfig(stream=sys.stdout, level=logging.INFO,
                    format="%(asctime)s [frontend] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("frontend")
logging.getLogger("werkzeug").setLevel(logging.WARNING)

app = Flask(__name__)

catalog = Balancer("catalog", CATALOG_URLS)
order = Balancer("order", ORDER_URLS)
cache = LRUCache(CACHE_MAX_ITEMS)


def forward(balancer, method, path, what, cache_key=None):
    """Relay a back-end's JSON body and status code; 503 if no replica answers.
    With a cache_key, answer from the cache when possible and cache successful replies."""
    # Only calls that pass a cache_key (search and info) are cached; purchases and orders never are.
    use_cache = cache_key is not None and CACHE_ENABLED
    if use_cache:
        found, body = cache.get(cache_key)
        if found:
            log.info("%s => cache HIT", what)
            return jsonify(body), 200, {"X-Cache": "HIT"}
        # Taken before the fetch: if the key is invalidated meanwhile, put() refuses this reply.
        ticket = cache.ticket(cache_key)
    try:
        r, replica = balancer.request(method, path, timeout=HTTP_TIMEOUT)
        try:
            body = r.json()
        except ValueError:
            body = {"error": "back-end returned a non-JSON response"}
        log.info("%s -> %s %s%s => HTTP %d%s", what, method, replica, path, r.status_code,
                 " (cache MISS)" if use_cache else "")
        # Only successful (200) replies are cached.
        if use_cache and r.status_code == 200:
            cache.put(cache_key, body, ticket)
        return jsonify(body), r.status_code, ({"X-Cache": "MISS"} if use_cache else {})
    except requests.RequestException as exc:
        log.error("%s -> %s %s FAILED on every replica: %s", what, method, path, exc)
        return jsonify({"error": "back-end service unavailable"}), 503


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


@app.get("/search/<path:topic>")
def search(topic):
    # Cache key is ("search", lower-cased topic), so differently capitalised topics share an entry.
    return forward(catalog, "GET", f"/search/{quote(topic.strip())}", f"search({topic!r})",
                   cache_key=("search", topic.strip().lower()))


@app.get("/info/<int:item_id>")
def info(item_id):
    # Cache key is ("info", id): the key that the catalog's DELETE /cache/<id> invalidates.
    return forward(catalog, "GET", f"/info/{item_id}", f"info({item_id})", cache_key=("info", item_id))


@app.route("/purchase/<int:item_id>", methods=["PUT", "POST"])
def purchase(item_id):
    return forward(order, "PUT", f"/purchase/{item_id}", f"purchase({item_id})")


@app.get("/orders")
def orders():
    return forward(order, "GET", "/orders", "orders()")


# Server push: the catalog calls this when a book changes, so the cached copy is dropped.
@app.delete("/cache/<int:item_id>")
def invalidate(item_id):
    removed = cache.invalidate(("info", item_id))
    log.info("invalidate(%d) => %s", item_id, "removed" if removed else "was not cached")
    return jsonify({"invalidated": removed})


@app.post("/cache/clear")
def clear_cache():
    cache.clear()
    cache.reset_stats()
    return jsonify({"cleared": True})


@app.get("/cache/stats")
def cache_stats():
    return jsonify(cache.stats())


if __name__ == "__main__":
    log.info("front-end listening on 0.0.0.0:%d (catalog=%s, order=%s, cache=%s)", PORT, CATALOG_URLS, ORDER_URLS,
             f"on, max {CACHE_MAX_ITEMS}" if CACHE_ENABLED else "off")
    app.run(host="0.0.0.0", port=PORT, threaded=True)
