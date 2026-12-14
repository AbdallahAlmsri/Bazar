"""Concurrency test: 20 clients race through the front-end for the last 5 copies of a book.
Needs the full system running (docker compose up)."""
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

import requests

FE = os.environ.get("FRONTEND_URL", "http://localhost:8080")
CAT = os.environ.get("CATALOG_URL", "http://localhost:8081")
CAT2 = os.environ.get("CATALOG2_URL", "http://localhost:8083")
ORD1 = os.environ.get("ORDER1_URL", "http://localhost:8082")
ORD2 = os.environ.get("ORDER2_URL", "http://localhost:8084")
BOOK = 1
COPIES = 5
CLIENTS = 20


def stock(item_id):
    return requests.get(f"{CAT}/info/{item_id}", timeout=5).json()["quantity"]


class Concurrency(unittest.TestCase):
    def test_20_clients_race_for_5_copies(self):
        r = requests.put(f"{CAT}/update/{BOOK}", json={"quantity_delta": COPIES - stock(BOOK)}, timeout=5)
        self.assertEqual(r.status_code, 200)
        orders_before = len(requests.get(f"{FE}/orders", timeout=5).json())

        def buy(_):
            return requests.post(f"{FE}/purchase/{BOOK}", timeout=30).status_code

        with ThreadPoolExecutor(max_workers=CLIENTS) as pool:
            codes = list(pool.map(buy, range(CLIENTS)))

        print(f"\n  {CLIENTS} clients: {codes.count(200)} bought, {codes.count(409)} got out of stock")
        self.assertEqual(codes.count(200), COPIES)           # exactly the copies we had
        self.assertEqual(codes.count(409), CLIENTS - COPIES)  # everyone else is told it's sold out
        self.assertEqual(stock(BOOK), 0)                      # never negative
        orders_after = len(requests.get(f"{FE}/orders", timeout=5).json())
        self.assertEqual(orders_after - orders_before, COPIES)  # one order per copy sold

    def test_replicas_agree_after_the_race(self):
        """With both catalog and order replicas running (docker compose): after the same race,
        the backup catalog has no stock left and both order replicas hold the same log."""
        try:
            requests.get(f"{CAT2}/health", timeout=2)
            requests.get(f"{ORD2}/health", timeout=2)
        except requests.RequestException:
            self.skipTest("the second catalog and order replicas are not running")
        requests.put(f"{CAT}/update/{BOOK}", json={"quantity_delta": COPIES - stock(BOOK)}, timeout=5)

        def buy(_):
            return requests.post(f"{FE}/purchase/{BOOK}", timeout=30).status_code

        with ThreadPoolExecutor(max_workers=CLIENTS) as pool:
            codes = list(pool.map(buy, range(CLIENTS)))
        self.assertEqual(codes.count(200), COPIES)

        def agreed():
            logs = [requests.get(f"{o}/orders", timeout=5).json() for o in (ORD1, ORD2)]
            return (requests.get(f"{CAT2}/info/{BOOK}", timeout=5).json()["quantity"] == 0
                    and logs[0] == logs[1])

        deadline = time.time() + 15
        while not agreed() and time.time() < deadline:
            time.sleep(0.5)
        self.assertTrue(agreed())
        ids = [o["order_id"] for o in requests.get(f"{ORD1}/orders", timeout=5).json()]
        self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
