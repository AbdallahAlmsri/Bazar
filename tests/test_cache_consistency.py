"""Cache consistency tests for the front-end, run against the fake catalog (stubs/fake_catalog.py).
Starts its own processes on ports 9090-9094, so nothing else needs to be running."""
import os
import subprocess
import sys
import threading
import time
import unittest

import requests

ROOT = os.path.join(os.path.dirname(__file__), "..")
CAT = "http://127.0.0.1:9091"
FE = "http://127.0.0.1:9090"
SLOW_CAT = "http://127.0.0.1:9093"
SLOW_FE = "http://127.0.0.1:9092"
SMALL_FE = "http://127.0.0.1:9094"


def start(script, port, **env):
    proc = subprocess.Popen([sys.executable, os.path.join(ROOT, script)],
                            env=dict(os.environ, PORT=str(port), **env),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            requests.get(f"http://127.0.0.1:{port}/health", timeout=1)
            return proc
        except requests.RequestException:
            time.sleep(0.2)
    proc.kill()
    raise RuntimeError(f"{script} did not start")


def info(fe, item_id):
    r = requests.get(f"{fe}/info/{item_id}", timeout=5)
    return r.json(), r.headers.get("X-Cache")


def update(cat, item_id, **body):
    r = requests.put(f"{cat}/update/{item_id}", json=body, timeout=5)
    assert r.status_code == 200, r.text


class CacheConsistency(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.procs = [
            start("stubs/fake_catalog.py", 9091, FRONTEND_URL=FE),
            start("frontend/app.py", 9090, CATALOG_URL=CAT, ORDER_URL="http://127.0.0.1:9999"),
            start("stubs/fake_catalog.py", 9093, FRONTEND_URL=SLOW_FE, INFO_DELAY="1"),
            start("frontend/app.py", 9092, CATALOG_URL=SLOW_CAT, ORDER_URL="http://127.0.0.1:9999"),
            start("frontend/app.py", 9094, CATALOG_URL=CAT, ORDER_URL="http://127.0.0.1:9999",
                  CACHE_MAX_ITEMS="2"),
        ]

    @classmethod
    def tearDownClass(cls):
        for p in cls.procs:
            p.kill()
            p.wait()

    def setUp(self):
        for fe in (FE, SLOW_FE, SMALL_FE):
            requests.post(f"{fe}/cache/clear", timeout=5)

    def test_repeated_read_is_served_from_cache(self):
        self.assertEqual(info(FE, 2)[1], "MISS")
        self.assertEqual(info(FE, 2)[1], "HIT")

    def test_stock_change_is_visible_on_the_next_read(self):
        before, _ = info(FE, 2)
        info(FE, 2)
        update(CAT, 2, quantity_delta=-1)
        after, state = info(FE, 2)
        self.assertEqual(state, "MISS")
        self.assertEqual(after["quantity"], before["quantity"] - 1)
        update(CAT, 2, quantity_delta=1)

    def test_price_change_is_visible_on_the_next_read(self):
        old = info(FE, 3)[0]["price"]
        info(FE, 3)
        update(CAT, 3, price=old + 5)
        self.assertEqual(info(FE, 3)[0]["price"], old + 5)
        update(CAT, 3, price=old)

    def test_update_of_one_book_keeps_other_books_cached(self):
        info(FE, 1)
        info(FE, 4)
        update(CAT, 4, quantity_delta=1)
        self.assertEqual(info(FE, 1)[1], "HIT")
        self.assertEqual(info(FE, 4)[1], "MISS")
        update(CAT, 4, quantity_delta=-1)

    def test_search_results_are_cached(self):
        requests.get(f"{FE}/search/distributed%20systems", timeout=5)
        r = requests.get(f"{FE}/search/distributed%20systems", timeout=5)
        self.assertEqual(r.headers["X-Cache"], "HIT")

    def test_least_recently_used_book_is_evicted(self):
        info(SMALL_FE, 1)
        info(SMALL_FE, 2)
        info(SMALL_FE, 1)
        info(SMALL_FE, 3)
        self.assertEqual(info(SMALL_FE, 1)[1], "HIT")
        self.assertEqual(info(SMALL_FE, 2)[1], "MISS")

    def test_read_in_flight_during_a_write_does_not_cache_the_old_value(self):
        old = info(SLOW_FE, 2)[0]["quantity"]
        requests.post(f"{SLOW_FE}/cache/clear", timeout=5)
        result = {}
        reader = threading.Thread(target=lambda: result.update(zip(("body", "state"), info(SLOW_FE, 2))))
        reader.start()
        time.sleep(0.4)
        update(SLOW_CAT, 2, quantity_delta=-1)
        reader.join()
        self.assertEqual(result["body"]["quantity"], old)
        fresh, state = info(SLOW_FE, 2)
        self.assertEqual(state, "MISS")
        self.assertEqual(fresh["quantity"], old - 1)
        update(SLOW_CAT, 2, quantity_delta=1)


if __name__ == "__main__":
    unittest.main()
