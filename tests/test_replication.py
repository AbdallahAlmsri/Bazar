"""Replication tests: two catalog replicas (primary + backup) and two order replicas.
Starts its own processes on ports 9601-9612 with temporary databases, so nothing else needs to run."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

import requests

ROOT = os.path.join(os.path.dirname(__file__), "..")
C1, C2 = "http://127.0.0.1:9601", "http://127.0.0.1:9602"
O1, O2 = "http://127.0.0.1:9611", "http://127.0.0.1:9612"
C1, C2 = "http://localhost:9601", "http://localhost:9602"
O1, O2 = "http://localhost:9611", "http://localhost:9612"


def wait_until(check, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if check():
            return True
        time.sleep(0.2)
    return check()


class Stack:
    """The four back-end processes. Any of them can be stopped and started again."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.procs = {}

    def start(self, name):
        specs = {
            "c1": ("catalog", 9601, dict(REPLICA_ID="1", PEER_URL=C2)),
            "c2": ("catalog", 9602, dict(REPLICA_ID="2", PEER_URL=C1, PRIMARY="false")),
            "o1": ("order", 9611, dict(REPLICA_ID="1", REPLICA_COUNT="2", PEER_URL=O2,
                                       CATALOG_URLS=f"{C1},{C2}")),
            "o2": ("order", 9612, dict(REPLICA_ID="2", REPLICA_COUNT="2", PEER_URL=O1,
                                       CATALOG_URLS=f"{C1},{C2}")),
        }
        service, port, env = specs[name]
        proc = subprocess.Popen([sys.executable, os.path.join(ROOT, service, "app.py")],
                                env=dict(os.environ, PORT=str(port), SYNC_INTERVAL="1",
                                         DB_PATH=os.path.join(self.tmp.name, f"{name}.db"), **env),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs[name] = proc
        if not wait_until(lambda: self._up(port), 10):
            raise RuntimeError(f"{name} did not start")

    @staticmethod
    def _up(port):
        try:
            return requests.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200
            return requests.get(f"http://localhost:{port}/health", timeout=1).status_code == 200
        except requests.RequestException:
            return False

    def stop(self, name):
        proc = self.procs.pop(name, None)
        if proc:
            proc.kill()
            proc.wait()

    def start_all(self):
        for name in ("c1", "c2", "o1", "o2"):
            self.start(name)

    def close(self):
        for name in list(self.procs):
            self.stop(name)
        self.tmp.cleanup()


def book(base, item_id):
    return requests.get(f"{base}/info/{item_id}", timeout=5).json()


def update(base, item_id, **body):
    return requests.put(f"{base}/update/{item_id}", json=body, timeout=15)


def set_stock(item_id, n):
    update(C1, item_id, quantity_delta=n - book(C1, item_id)["quantity"]).raise_for_status()


class CatalogReplication(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = Stack()
        for name in ("c1", "c2"):
            cls.stack.start(name)

    @classmethod
    def tearDownClass(cls):
        cls.stack.close()

    def test_health_shows_the_roles(self):
        self.assertTrue(requests.get(f"{C1}/health", timeout=5).json()["primary"])
        self.assertFalse(requests.get(f"{C2}/health", timeout=5).json()["primary"])

    def test_write_on_the_primary_reaches_the_backup(self):
        self.assertEqual(update(C1, 1, quantity_delta=-2, price=44.5).status_code, 200)
        a, b = book(C1, 1), book(C2, 1)
        self.assertEqual((a["quantity"], a["price"]), (b["quantity"], b["price"]))
        self.assertEqual(b["price"], 44.5)

    def test_write_on_the_backup_is_forwarded_to_the_primary(self):
        before = book(C1, 2)["quantity"]
        r = update(C2, 2, quantity_delta=-1)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(book(C1, 2)["quantity"], before - 1)
        self.assertEqual(book(C2, 2)["quantity"], before - 1)

    def test_rejected_write_on_the_backup_is_relayed(self):
        self.assertEqual(update(C2, 3, quantity_delta=-1000).status_code, 409)
        self.assertEqual(update(C2, 99, quantity_delta=1).status_code, 404)

    def test_an_older_version_is_ignored(self):
        update(C1, 4, quantity_delta=-1)
        current = {b["id"]: b for b in requests.get(f"{C2}/internal/state", timeout=5).json()}[4]
        r = requests.post(f"{C2}/internal/replicate/4", timeout=5,
                          json={"price": 1.0, "quantity": 999, "version": current["version"] - 1})
        self.assertEqual(r.json(), {"applied": False})
        self.assertEqual(book(C2, 4)["quantity"], current["quantity"])

    def test_replicate_rejects_bad_requests(self):
        self.assertEqual(requests.post(f"{C2}/internal/replicate/4", json={"price": 1}, timeout=5).status_code, 400)
        self.assertEqual(requests.post(f"{C2}/internal/replicate/99", timeout=5,
                                       json={"price": 1, "quantity": 1, "version": 1}).status_code, 404)

    def test_last_copy_is_sold_once_even_when_buyers_use_both_replicas(self):
        set_stock(5, 1)
        wait_until(lambda: book(C2, 5)["quantity"] == 1)

        def buy(i):
            return update(C1 if i % 2 else C2, 5, quantity_delta=-1).status_code

        with ThreadPoolExecutor(max_workers=20) as pool:
            codes = list(pool.map(buy, range(20)))
        self.assertEqual(codes.count(200), 1)
        self.assertEqual(codes.count(409), 19)
        self.assertEqual((book(C1, 5)["quantity"], book(C2, 5)["quantity"]), (0, 0))


class CatalogFailures(unittest.TestCase):
    def setUp(self):
        self.stack = Stack()
        for name in ("c1", "c2"):
            self.stack.start(name)

    def tearDown(self):
        self.stack.close()

    def test_backup_catches_up_after_a_restart(self):
        self.stack.stop("c2")
        self.assertEqual(update(C1, 1, quantity_delta=-3).status_code, 200)
        self.assertEqual(update(C1, 1, price=77).status_code, 200)
        self.stack.start("c2")
        self.assertTrue(wait_until(lambda: book(C2, 1)["quantity"] == 7 and book(C2, 1)["price"] == 77))

    def test_primary_keeps_writing_when_the_backup_is_down(self):
        self.stack.stop("c2")
        self.assertEqual(update(C1, 2, quantity_delta=-1).status_code, 200)

    def test_backup_reads_but_cannot_write_when_the_primary_is_down(self):
        self.stack.stop("c1")
        self.assertEqual(book(C2, 1)["id"], 1)
        self.assertEqual(update(C2, 1, quantity_delta=-1).status_code, 503)


class OrderReplication(unittest.TestCase):
    def setUp(self):
        self.stack = Stack()
        self.stack.start_all()
        set_stock(1, 100)

    def tearDown(self):
        self.stack.close()

    @staticmethod
    def orders(base):
        return requests.get(f"{base}/orders", timeout=5).json()

    def test_concurrent_purchases_on_both_replicas_get_unique_ids_and_one_shared_log(self):
        def buy(i):
            return requests.post(f"{O1 if i % 2 else O2}/purchase/1", timeout=15).status_code

        with ThreadPoolExecutor(max_workers=20) as pool:
            codes = list(pool.map(buy, range(40)))
        self.assertEqual(codes.count(200), 40)
        self.assertTrue(wait_until(lambda: len(self.orders(O1)) == 40 and len(self.orders(O2)) == 40))
        self.assertEqual(self.orders(O1), self.orders(O2))
        ids = [o["order_id"] for o in self.orders(O1)]
        self.assertEqual(len(set(ids)), 40)
        self.assertEqual(book(C1, 1)["quantity"], 60)
        self.assertEqual(book(C2, 1)["quantity"], 60)

    def test_order_replica_catches_up_after_a_restart(self):
        self.stack.stop("o2")
        for _ in range(3):
            self.assertEqual(requests.post(f"{O1}/purchase/1", timeout=15).status_code, 200)
        self.stack.start("o2")
        self.assertTrue(wait_until(lambda: len(self.orders(O2)) == 3))
        self.assertEqual(self.orders(O1), self.orders(O2))

    def test_purchase_still_works_when_the_other_order_replica_is_down(self):
        self.stack.stop("o2")
        self.assertEqual(requests.post(f"{O1}/purchase/1", timeout=15).status_code, 200)
        self.assertEqual(len(self.orders(O1)), 1)

    def test_purchases_work_with_the_catalog_backup_down(self):
        self.stack.stop("c2")
        for _ in range(4):
            self.assertEqual(requests.post(f"{O1}/purchase/1", timeout=15).status_code, 200)
        self.assertEqual(book(C1, 1)["quantity"], 96)


if __name__ == "__main__":
    unittest.main()
