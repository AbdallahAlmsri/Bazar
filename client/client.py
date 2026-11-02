"""Bazar.com command-line client. Talks to the front-end only, except restock which goes to the catalog.

    python client/client.py search "distributed systems"
    python client/client.py info 2
    python client/client.py purchase 2
    python client/client.py orders
    python client/client.py restock 2 5
    python client/client.py demo
"""
import argparse
import os
import sys
from urllib.parse import quote

import requests

FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:8080").rstrip("/")
CATALOG_URL = os.environ.get("CATALOG_URL", "http://localhost:8081").rstrip("/")
HTTP_TIMEOUT = float(os.environ.get("HTTP_TIMEOUT", 10))


def call(method, url, **kwargs):
    """Returns (status, body). status is None when the server cannot be reached."""
    try:
        r = requests.request(method, url, timeout=HTTP_TIMEOUT, **kwargs)
    except requests.RequestException as exc:
        return None, {"error": f"cannot reach {url}: {type(exc).__name__}"}
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {"error": r.text.strip() or "empty reply"}


def table(rows, columns):
    widths = [max(len(c), *(len(str(r.get(c, ""))) for r in rows)) for c in columns]
    print("  " + "  ".join(c.ljust(w) for c, w in zip(columns, widths)))
    print("  " + "  ".join("-" * w for w in widths))
    for r in rows:
        print("  " + "  ".join(str(r.get(c, "")).ljust(w) for c, w in zip(columns, widths)))


def show_error(status, body):
    message = body.get("error") or body.get("message") or body
    print(f"  ERROR ({status if status else 'no connection'}): {message}")


def search(topic):
    status, body = call("GET", f"{FRONTEND_URL}/search/{quote(topic)}")
    if status != 200:
        return show_error(status, body)
    if not body:
        print(f"  no books on {topic!r}")
    else:
        table(body, ["id", "title"])
    return status


def info(item_id):
    status, body = call("GET", f"{FRONTEND_URL}/info/{item_id}")
    if status != 200:
        return show_error(status, body)
    table([body], ["id", "title", "topic", "quantity", "price"])
    return status


def purchase(item_id):
    status, body = call("PUT", f"{FRONTEND_URL}/purchase/{item_id}")
    if status != 200:
        return show_error(status, body)
    print(f"  OK: {body['message']} (order #{body['order_id']})")
    return status


def orders():
    status, body = call("GET", f"{FRONTEND_URL}/orders")
    if status != 200:
        return show_error(status, body)
    if not body:
        print("  no orders yet")
    else:
        table(body, ["order_id", "book_id", "title", "price", "timestamp"])
    return status


def restock(item_id, amount):
    status, body = call("PUT", f"{CATALOG_URL}/update/{item_id}", json={"quantity_delta": amount})
    if status != 200:
        return show_error(status, body)
    print(f"  restocked {body['title']}: now {body['quantity']} in stock")
    return status


def set_stock(item_id, n):
    """Demo helper: restock or remove copies so the book has exactly n."""
    status, body = call("GET", f"{FRONTEND_URL}/info/{item_id}")
    if status != 200:
        return show_error(status, body)
    return restock(item_id, n - body["quantity"])


def demo():
    """Scripted run: the normal flow, the out-of-stock case and error cases."""
    global FRONTEND_URL
    steps = [
        ("search 'distributed systems'", lambda: search("distributed systems")),
        ("search 'undergraduate school'", lambda: search("undergraduate school")),
        ("search an unknown topic", lambda: search("cooking")),
        ("info on book 2", lambda: info(2)),
        ("set book 2 to 2 copies", lambda: set_stock(2, 2)),
        ("buy book 2 (copy 1 of 2)", lambda: purchase(2)),
        ("buy book 2 (copy 2 of 2)", lambda: purchase(2)),
        ("buy book 2 again -> out of stock", lambda: purchase(2)),
        ("info on book 2 -> 0 left", lambda: info(2)),
        ("restock book 2 with 5 copies", lambda: restock(2, 5)),
        ("buy book 2 after restock", lambda: purchase(2)),
        ("buy unknown book 99 -> 404", lambda: purchase(99)),
        ("info on unknown book 99 -> 404", lambda: info(99)),
        ("remove more copies than exist -> 409", lambda: restock(2, -1000)),
        ("order log", orders),
    ]
    for n, (title, step) in enumerate(steps, 1):
        print(f"\n[{n}] {title}")
        step()

    print(f"\n[{len(steps) + 1}] front-end unreachable -> client reports it instead of crashing")
    real_url, FRONTEND_URL = FRONTEND_URL, "http://localhost:1"
    search("distributed systems")
    FRONTEND_URL = real_url


def main():
    p = argparse.ArgumentParser(description="Bazar.com client")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("search").add_argument("topic")
    sub.add_parser("info").add_argument("id", type=int)
    sub.add_parser("purchase").add_argument("id", type=int)
    sub.add_parser("orders")
    r = sub.add_parser("restock")
    r.add_argument("id", type=int)
    r.add_argument("amount", type=int)
    sub.add_parser("demo")
    args = p.parse_args()

    if args.command == "search":
        status = search(args.topic)
    elif args.command == "info":
        status = info(args.id)
    elif args.command == "purchase":
        status = purchase(args.id)
    elif args.command == "orders":
        status = orders()
    elif args.command == "restock":
        status = restock(args.id, args.amount)
    else:
        return demo()
    sys.exit(0 if status == 200 else 1)


if __name__ == "__main__":
    main()
