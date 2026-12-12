"""Experiment 1: average response time of queries and purchases through the front-end.

  python scripts/benchmark.py --label with-cache
  CACHE_ENABLED=false docker compose up -d frontend && python scripts/benchmark.py --label no-cache

Writes docs/results/raw_<label>.csv (one row per request) and docs/results/summary_<label>.csv.
"""
import argparse
import csv
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor

import requests

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
TOPICS = ["distributed systems", "undergraduate school"]


def timed(session, method, url):
    start = time.perf_counter()
    r = session.request(method, url, timeout=30)
    ms = (time.perf_counter() - start) * 1000
    return ms, r.status_code, r.headers.get("X-Cache", "-")


def run_phase(op, count, clients, make_request, fe):
    def worker(i):
        with requests.Session() as s:
            method, path = make_request(i)
            ms, status, cache = timed(s, method, fe + path)
            return {"op": op, "index": i, "ms": round(ms, 3), "status": status, "cache": cache}

    with ThreadPoolExecutor(max_workers=clients) as pool:
        return list(pool.map(worker, range(count)))


def summarize(label, rows):
    out = []
    for op in ("info", "search", "buy"):
        ms = sorted(r["ms"] for r in rows if r["op"] == op)
        if not ms:
            continue
        ok = sum(1 for r in rows if r["op"] == op and r["status"] == 200)
        hits = sum(1 for r in rows if r["op"] == op and r["cache"] == "HIT")
        out.append({"label": label, "op": op, "requests": len(ms), "ok": ok,
                    "cache_hits": hits, "mean_ms": round(statistics.mean(ms), 2),
                    "median_ms": round(statistics.median(ms), 2),
                    "p95_ms": round(ms[int(0.95 * (len(ms) - 1))], 2),
                    "min_ms": ms[0], "max_ms": ms[-1]})
    return out


def write_csv(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True, help="name of this run, e.g. with-cache / no-cache")
    ap.add_argument("--frontend", default=os.environ.get("FRONTEND_URL", "http://localhost:8080"))
    ap.add_argument("--catalog", default=os.environ.get("CATALOG_URL", "http://localhost:8081"),
                    help="a catalog replica, used only to restock before the purchases")
    ap.add_argument("--books", default="1,2,3,4", help="book ids to query")
    ap.add_argument("--queries", type=int, default=500, help="number of /info requests")
    ap.add_argument("--searches", type=int, default=100, help="number of /search requests")
    ap.add_argument("--buys", type=int, default=50, help="number of purchases")
    ap.add_argument("--clients", type=int, default=1, help="parallel clients (1 = sequential)")
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "results"))
    args = ap.parse_args()

    fe = args.frontend.rstrip("/")
    books = [int(b) for b in args.books.split(",")]
    buy_book = books[0]

    requests.post(f"{fe}/cache/clear", timeout=10)
    for i in range(20):
        requests.get(f"{fe}/info/{books[i % len(books)]}", timeout=10)
    requests.post(f"{fe}/cache/clear", timeout=10)

    rows = []
    rows += run_phase("info", args.queries, args.clients, lambda i: ("GET", f"/info/{books[i % len(books)]}"), fe)
    rows += run_phase("search", args.searches, args.clients,
                      lambda i: ("GET", f"/search/{TOPICS[i % len(TOPICS)].replace(' ', '%20')}"), fe)

    stock = requests.get(f"{args.catalog.rstrip('/')}/info/{buy_book}", timeout=10).json()["quantity"]
    requests.put(f"{args.catalog.rstrip('/')}/update/{buy_book}",
                 json={"quantity_delta": args.buys + 5 - stock}, timeout=10).raise_for_status()
    rows += run_phase("buy", args.buys, args.clients, lambda i: ("PUT", f"/purchase/{buy_book}"), fe)

    stats = requests.get(f"{fe}/cache/stats", timeout=10).json()
    summary = summarize(args.label, rows)
    write_csv(os.path.join(args.out, f"raw_{args.label}.csv"), rows)
    write_csv(os.path.join(args.out, f"summary_{args.label}.csv"), summary)

    print(f"\nrun '{args.label}' ({args.clients} client(s)); cache stats: {stats}\n")
    print(f"{'op':<8}{'n':>6}{'ok':>6}{'hits':>6}{'mean ms':>10}{'median':>9}{'p95':>9}{'min':>9}{'max':>9}")
    for s in summary:
        print(f"{s['op']:<8}{s['requests']:>6}{s['ok']:>6}{s['cache_hits']:>6}{s['mean_ms']:>10}"
              f"{s['median_ms']:>9}{s['p95_ms']:>9}{s['min_ms']:>9}{s['max_ms']:>9}")


if __name__ == "__main__":
    main()
