"""The order service spreads its catalog calls over two replicas and survives one being down.
Starts two fake catalogs (9701, 9702) and its own order service (9703)."""
import os
import subprocess
import sys
import tempfile
import time
import unittest

import requests

ROOT = os.path.join(os.path.dirname(__file__), "..")
CAT_A, CAT_B = "http://127.0.0.1:9701", "http://127.0.0.1:9702"
ORD = "http://127.0.0.1:9703"
CAT_A, CAT_B = "http://localhost:9701", "http://localhost:9702"
ORD = "http://localhost:9703"


def start(script, port, **env):
    proc = subprocess.Popen([sys.executable, os.path.join(ROOT, script)],
                            env=dict(os.environ, PORT=str(port), **env),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            requests.get(f"http://127.0.0.1:{port}/health", timeout=1)
            requests.get(f"http://localhost:{port}/health", timeout=1)
            return proc
        except requests.RequestException:
            time.sleep(0.2)
    proc.kill()
    raise RuntimeError(f"{script} did not start")


def stock(cat, item_id):
    return requests.get(f"{cat}/info/{item_id}", timeout=5).json()["quantity"]


def set_stock(cat, item_id, n):
    delta = n - stock(cat, item_id)
    requests.put(f"{cat}/update/{item_id}", json={"quantity_delta": delta}, timeout=5).raise_for_status()


class OrderFailover(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cat_a = start("stubs/fake_catalog.py", 9701)
        self.cat_b = start("stubs/fake_catalog.py", 9702)
        self.order = start("order/app.py", 9703, CATALOG_URLS=f"{CAT_A},{CAT_B}",
                           DB_PATH=os.path.join(self.tmp.name, "orders.db"))

    def tearDown(self):
        for p in (self.order, self.cat_a, self.cat_b):
            p.kill()
            p.wait()
        self.tmp.cleanup()

    def test_purchases_are_spread_over_both_replicas(self):
        set_stock(CAT_A, 1, 10)
        set_stock(CAT_B, 1, 10)
        for _ in range(6):
            self.assertEqual(requests.post(f"{ORD}/purchase/1", timeout=5).status_code, 200)
        left_a, left_b = stock(CAT_A, 1), stock(CAT_B, 1)
        self.assertEqual((10 - left_a) + (10 - left_b), 6)
        self.assertGreater(10 - left_a, 0)
        self.assertGreater(10 - left_b, 0)

    def test_purchase_works_with_one_replica_down(self):
        set_stock(CAT_B, 2, 10)
        self.cat_a.kill()
        self.cat_a.wait()
        for _ in range(4):
            self.assertEqual(requests.post(f"{ORD}/purchase/2", timeout=10).status_code, 200)
        self.assertEqual(stock(CAT_B, 2), 6)
        self.assertEqual(len(requests.get(f"{ORD}/orders", timeout=5).json()), 4)

    def test_503_when_every_replica_is_down(self):
        self.cat_a.kill()
        self.cat_b.kill()
        self.cat_a.wait()
        self.cat_b.wait()
        r = requests.post(f"{ORD}/purchase/1", timeout=10)
        self.assertEqual(r.status_code, 503)
        self.assertFalse(r.json()["success"])
        self.assertEqual(requests.get(f"{ORD}/orders", timeout=5).json(), [])


if __name__ == "__main__":
    unittest.main()
