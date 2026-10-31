"""Tests for the order service, run against the fake catalog (stubs/fake_catalog.py).
Starts its own fake catalog (9081) and order service (9082), so nothing else needs to be running."""
import os
import subprocess
import sys
import tempfile
import time
import unittest

import requests

ROOT = os.path.join(os.path.dirname(__file__), "..")
CAT = "http://localhost:9081"
ORD = "http://localhost:9082"


def start(script, port, **env):
    proc = subprocess.Popen([sys.executable, os.path.join(ROOT, script)],
                            env=dict(os.environ, PORT=str(port), **env),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            requests.get(f"http://localhost:{port}/health", timeout=1)
            return proc
        except requests.RequestException:
            time.sleep(0.2)
    proc.kill()
    raise RuntimeError(f"{script} did not start")


def stock(item_id):
    return requests.get(f"{CAT}/info/{item_id}", timeout=5).json()["quantity"]


def set_stock(item_id, n):
    delta = n - stock(item_id)
    r = requests.put(f"{CAT}/update/{item_id}", json={"quantity_delta": delta}, timeout=5)
    assert r.status_code == 200, r.text


def order_count():
    return len(requests.get(f"{ORD}/orders", timeout=5).json())


class OrderService(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.catalog = start("stubs/fake_catalog.py", 9081)
        cls.order = start("order/app.py", 9082, CATALOG_URL=CAT,
                          DB_PATH=os.path.join(cls.tmp.name, "orders.db"))

    @classmethod
    def tearDownClass(cls):
        for proc in (cls.order, cls.catalog):
            proc.terminate()
            proc.wait()
        cls.tmp.cleanup()

    def test_purchase(self):
        set_stock(1, 3)
        before = order_count()
        r = requests.post(f"{ORD}/purchase/1", timeout=5)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["message"], "bought book How to get a good grade in DOS in 40 minutes a day")
        self.assertIsInstance(body["order_id"], int)
        self.assertEqual(stock(1), 2)
        self.assertEqual(order_count(), before + 1)

    def test_put_also_purchases(self):
        set_stock(4, 1)
        self.assertEqual(requests.put(f"{ORD}/purchase/4", timeout=5).status_code, 200)

    def test_order_is_logged(self):
        set_stock(3, 1)
        order_id = requests.post(f"{ORD}/purchase/3", timeout=5).json()["order_id"]
        logged = [o for o in requests.get(f"{ORD}/orders", timeout=5).json() if o["order_id"] == order_id]
        self.assertEqual(len(logged), 1)
        self.assertEqual(logged[0]["book_id"], 3)
        self.assertEqual(logged[0]["price"], 30.0)

    def test_out_of_stock_is_409(self):
        set_stock(2, 0)
        before = order_count()
        r = requests.post(f"{ORD}/purchase/2", timeout=5)
        self.assertEqual(r.status_code, 409)
        self.assertFalse(r.json()["success"])
        self.assertEqual(stock(2), 0)
        self.assertEqual(order_count(), before)  # nothing recorded

    def test_unknown_item_is_404(self):
        before = order_count()
        self.assertEqual(requests.post(f"{ORD}/purchase/999", timeout=5).status_code, 404)
        self.assertEqual(order_count(), before)


class OrderWhenCatalogIsDown(unittest.TestCase):
    """A second order service (9083) whose catalog points at a dead port."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.order = start("order/app.py", 9083, CATALOG_URL="http://localhost:9", HTTP_TIMEOUT="2",
                          DB_PATH=os.path.join(cls.tmp.name, "orders.db"))

    @classmethod
    def tearDownClass(cls):
        cls.order.terminate()
        cls.order.wait()
        cls.tmp.cleanup()

    def test_purchase_returns_503(self):
        r = requests.post("http://localhost:9083/purchase/1", timeout=10)
        self.assertEqual(r.status_code, 503)
        self.assertEqual(requests.get("http://localhost:9083/orders", timeout=5).json(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
