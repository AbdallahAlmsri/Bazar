"""Experiment 2: cache consistency, the cost of invalidation, and the latency of a miss.

Run it on the Docker network (scripts/run_experiment2.sh does this). Writes
docs/results/exp2_consistency_<label>.csv and docs/results/exp2_latency_<label>.csv.
"""
import argparse
import csv
import os
import statistics
import time

import requests

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
BOOK = 1


def info(fe, item_id=BOOK):
    start = time.perf_counter()
    r = requests.get(f"{fe}/info/{item_id}", timeout=15)
    return r.json(), r.headers.get("X-Cache"), (time.perf_counter() - start) * 1000


def update(base, item_id=BOOK, **body):
    start = time.perf_counter()
    r = requests.put(f"{base}/update/{item_id}", json=body, timeout=15)
    r.raise_for_status()
    return (time.perf_counter() - start) * 1000


def summary(name, values):
    values = sorted(values)
    return {"metric": name, "n": len(values), "mean_ms": round(statistics.mean(values), 2),
            "median_ms": round(statistics.median(values), 2),
            "p95_ms": round(values[int(0.95 * (len(values) - 1))], 2),
            "min_ms": round(values[0], 2), "max_ms": round(values[-1], 2)}


def consistency(fe, cat1, cat2, rounds):
    """After every write the next read through the front-end must show the new value and miss."""
    results = []

    def check(name, write):
        stale = unexpected_hit = 0
        for i in range(rounds):
            info(fe)
            info(fe)                                     # the entry is cached now
            expected = write(i)
            body, cache, _ = info(fe)
            stale += body[expected[0]] != expected[1]
            unexpected_hit += cache == "HIT"
        results.append({"scenario": name, "rounds": rounds, "stale_reads": stale,
                        "reads_served_from_cache_after_write": unexpected_hit})

    def stock_via(base):
        def write(i):
            before = info(fe)[0]["quantity"]
            update(base, quantity_delta=-1 if i % 2 == 0 else 1)
            return "quantity", before + (-1 if i % 2 == 0 else 1)
        return write

    def price_write(i):
        price = 100.0 + i
        update(cat1, price=price)
        return "price", price

    def purchase(i):
        before = info(fe)[0]["quantity"]
        requests.post(f"{fe}/purchase/{BOOK}", timeout=15).raise_for_status()
        return "quantity", before - 1

    original = info(fe)[0]
    check("stock change on the primary", stock_via(cat1))
    check("stock change on the backup (forwarded)", stock_via(cat2))
    check("price change", price_write)
    update(cat1, quantity_delta=rounds + 5 - info(fe)[0]["quantity"])
    check("purchase through the front-end", purchase)
    update(cat1, price=original["price"], quantity_delta=original["quantity"] - info(fe)[0]["quantity"])
    return results


def latencies(fe, cat1, count):
    rows = []
    info(fe)
    rows.append(summary("read, cache hit", [info(fe)[2] for _ in range(count)]))

    cold = []
    for _ in range(count):
        requests.post(f"{fe}/cache/clear", timeout=10)
        cold.append(info(fe)[2])
    rows.append(summary("read, cold miss", cold))

    after = []
    for i in range(count):
        info(fe)
        update(cat1, quantity_delta=-1 if i % 2 == 0 else 1)
        body, cache, ms = info(fe)
        if cache == "MISS":
            after.append(ms)
    if after:
        rows.append(summary("read, miss right after a write", after))

    rows.append(summary("write on the primary (catalog update)",
                        [update(cat1, quantity_delta=-1 if i % 2 == 0 else 1) for i in range(count)]))

    inval = []
    for _ in range(count):
        start = time.perf_counter()
        requests.delete(f"{fe}/cache/{BOOK}", timeout=10)
        inval.append((time.perf_counter() - start) * 1000)
    rows.append(summary("one invalidation call (DELETE /cache/<id>)", inval))

    stock = info(fe)[0]["quantity"]
    update(cat1, quantity_delta=count + 5 - stock)
    buys = []
    for _ in range(count):
        start = time.perf_counter()
        requests.post(f"{fe}/purchase/{BOOK}", timeout=15).raise_for_status()
        buys.append((time.perf_counter() - start) * 1000)
    rows.append(summary("purchase through the front-end", buys))
    return rows


def write_csv(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True, help="e.g. invalidation-on / invalidation-off")
    ap.add_argument("--frontend", default="http://localhost:8080")
    ap.add_argument("--catalog1", default="http://localhost:8081", help="the primary catalog replica")
    ap.add_argument("--catalog2", default="http://localhost:8083", help="the backup catalog replica")
    ap.add_argument("--rounds", type=int, default=50)
    ap.add_argument("--samples", type=int, default=100)
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "results"))
    a = ap.parse_args()

    requests.post(f"{a.frontend}/cache/clear", timeout=10)
    cons = consistency(a.frontend, a.catalog1, a.catalog2, a.rounds)
    lat = latencies(a.frontend, a.catalog1, a.samples)
    write_csv(os.path.join(a.out, f"exp2_consistency_{a.label}.csv"), cons)
    write_csv(os.path.join(a.out, f"exp2_latency_{a.label}.csv"), lat)

    print(f"\nExperiment 2, run '{a.label}'\n")
    print(f"{'scenario':<45}{'rounds':>7}{'stale reads':>13}{'hits after write':>18}")
    for c in cons:
        print(f"{c['scenario']:<45}{c['rounds']:>7}{c['stale_reads']:>13}{c['reads_served_from_cache_after_write']:>18}")
    print(f"\n{'metric':<48}{'n':>5}{'mean ms':>10}{'median':>9}{'p95':>9}")
    for r in lat:
        print(f"{r['metric']:<48}{r['n']:>5}{r['mean_ms']:>10}{r['median_ms']:>9}{r['p95_ms']:>9}")


if __name__ == "__main__":
    main()
