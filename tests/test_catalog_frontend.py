"""Tests for the catalog and front-end.
Needs the catalog (8081) and front-end (8080) running."""
import os
import subprocess
import sys
import time
import unittest
from urllib.parse import quote

import requests

FE = os.environ.get("FRONTEND_URL", "http://localhost:8080")
CAT = os.environ.get("CATALOG_URL", "http://localhost:8081")


def stock(item_id):
    return requests.get(f"{CAT}/info/{item_id}", timeout=5).json()["quantity"]


def set_stock(item_id, n):
    """Make a test independent of earlier runs by setting stock to exactly n."""
    delta = n - stock(item_id)
    r = requests.put(f"{CAT}/update/{item_id}", json={"quantity_delta": delta}, timeout=5)
    assert r.status_code == 200, r.text


class SearchAndInfo(unittest.TestCase):
    def test_search_distributed_systems(self):
        r = requests.get(f"{FE}/search/{quote('distributed systems')}", timeout=5)
        self.assertEqual(r.status_code, 200)
        self.assertEqual([b["id"] for b in r.json()], [1, 2])
        self.assertEqual(set(r.json()[0]), {"id", "title"})

    def test_search_is_case_insensitive(self):
        r = requests.get(f"{FE}/search/{quote('Undergraduate School')}", timeout=5)
        self.assertEqual([b["id"] for b in r.json()], [3, 4])

    def test_search_unknown_topic_is_empty(self):
        self.assertEqual(requests.get(f"{FE}/search/nothing", timeout=5).json(), [])

    def test_info(self):
        b = requests.get(f"{FE}/info/2", timeout=5).json()
        self.assertEqual(b["title"], "RPCs for Noobs")
        self.assertIsInstance(b["quantity"], int)
        self.assertIn("price", b)

    def test_info_unknown_is_404(self):
        self.assertEqual(requests.get(f"{FE}/info/999", timeout=5).status_code, 404)


class CatalogUpdate(unittest.TestCase):
    def test_price_update(self):
        old = requests.get(f"{CAT}/info/1", timeout=5).json()["price"]
        r = requests.put(f"{CAT}/update/1", json={"price": 99.5}, timeout=5)
        self.assertEqual(r.json()["price"], 99.5)
        requests.put(f"{CAT}/update/1", json={"price": old}, timeout=5)  # restore

    def test_stock_change(self):
        set_stock(3, 4)
        requests.put(f"{CAT}/update/3", json={"quantity_delta": -1}, timeout=5)
        self.assertEqual(stock(3), 3)

    def test_cannot_go_negative(self):
        set_stock(2, 1)
        r = requests.put(f"{CAT}/update/2", json={"quantity_delta": -5}, timeout=5)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(stock(2), 1)  # unchanged

    def test_bad_body_is_400(self):
        self.assertEqual(requests.put(f"{CAT}/update/2", json={"foo": 1}, timeout=5).status_code, 400)

    def test_unknown_item_is_404(self):
        r = requests.put(f"{CAT}/update/999", json={"quantity_delta": 1}, timeout=5)
        self.assertEqual(r.status_code, 404)


class FrontendWhenBackendsAreDown(unittest.TestCase):
    """Starts a second front-end (port 8090) whose back-ends point at a dead port."""

    @classmethod
    def setUpClass(cls):
        app_path = os.path.join(os.path.dirname(__file__), "..", "frontend", "app.py")
        env = dict(os.environ, PORT="8090", CATALOG_URL="http://localhost:9",
                   ORDER_URL="http://localhost:9", HTTP_TIMEOUT="2")
        cls.proc = subprocess.Popen([sys.executable, app_path], env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            try:
                requests.get("http://localhost:8090/health", timeout=1)
                return
            except requests.RequestException:
                time.sleep(0.2)
        cls.proc.kill()
        raise RuntimeError("test front-end did not start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait()

    def test_search_returns_503(self):
        self.assertEqual(requests.get("http://localhost:8090/search/x", timeout=5).status_code, 503)

    def test_info_returns_503(self):
        self.assertEqual(requests.get("http://localhost:8090/info/1", timeout=5).status_code, 503)

    def test_purchase_returns_503(self):
        self.assertEqual(requests.post("http://localhost:8090/purchase/1", timeout=5).status_code, 503)


if __name__ == "__main__":
    unittest.main(verbosity=2)