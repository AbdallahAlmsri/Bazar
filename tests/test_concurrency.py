"""Concurrency test: 20 clients race through the front-end for the last 5 copies of a book.
Needs the full system running (docker compose up)."""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor

import requests

FE = os.environ.get("FRONTEND_URL", "http://localhost:8080")
CAT = os.environ.get("CATALOG_URL", "http://localhost:8081")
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
