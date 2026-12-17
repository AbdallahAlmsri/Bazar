"""The catalog tells the front-end to drop a book before and after it changes it.
Starts its own catalog (9401) and a recording stand-in for the front-end (9402)."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

ROOT = os.path.join(os.path.dirname(__file__), "..")
CAT = "http://127.0.0.1:9401"
CAT = "http://localhost:9401"
FE_PORT = 9402


class FakeFrontend(BaseHTTPRequestHandler):
    calls = []

    def do_DELETE(self):
        item_id = int(self.path.rsplit("/", 1)[1])
        seen = requests.get(f"{CAT}/info/{item_id}", timeout=5).json()
        FakeFrontend.calls.append({"id": item_id, "quantity_seen": seen["quantity"], "price_seen": seen["price"]})
        body = json.dumps({"invalidated": True}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def start_catalog(port, db, **env):
    proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "catalog", "app.py")],
                            env=dict(os.environ, PORT=str(port), DB_PATH=db, **env),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            requests.get(f"http://127.0.0.1:{port}/health", timeout=1)
            requests.get(f"http://localhost:{port}/health", timeout=1)
            return proc
        except requests.RequestException:
            time.sleep(0.2)
    proc.kill()
    raise RuntimeError("catalog did not start")


class CatalogInvalidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.server = ThreadingHTTPServer(("127.0.0.1", FE_PORT), FakeFrontend)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.catalog = start_catalog(9401, os.path.join(cls.tmp.name, "c.db"),
                                    FRONTEND_URL=f"http://127.0.0.1:{FE_PORT}")
        cls.server = ThreadingHTTPServer(("localhost", FE_PORT), FakeFrontend)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.catalog = start_catalog(9401, os.path.join(cls.tmp.name, "c.db"),
                                    FRONTEND_URL=f"http://localhost:{FE_PORT}")

    @classmethod
    def tearDownClass(cls):
        cls.catalog.kill()
        cls.catalog.wait()
        cls.server.shutdown()
        cls.server.server_close()
        cls.server.shutdown()
        cls.tmp.cleanup()

    def setUp(self):
        FakeFrontend.calls.clear()

    def test_invalidates_before_and_after_the_write(self):
        old = requests.get(f"{CAT}/info/1", timeout=5).json()["quantity"]
        r = requests.put(f"{CAT}/update/1", json={"quantity_delta": -1}, timeout=5)
        self.assertEqual(r.status_code, 200)
        before, after = FakeFrontend.calls
        self.assertEqual((before["id"], before["quantity_seen"]), (1, old))
        self.assertEqual((after["id"], after["quantity_seen"]), (1, old - 1))
        requests.put(f"{CAT}/update/1", json={"quantity_delta": 1}, timeout=5)

    def test_price_change_is_invalidated_too(self):
        old = requests.get(f"{CAT}/info/2", timeout=5).json()["price"]
        requests.put(f"{CAT}/update/2", json={"price": old + 1}, timeout=5)
        before, after = FakeFrontend.calls
        self.assertEqual(before["price_seen"], old)
        self.assertEqual(after["price_seen"], old + 1)
        requests.put(f"{CAT}/update/2", json={"price": old}, timeout=5)

    def test_rejected_update_changes_nothing(self):
        stock = requests.get(f"{CAT}/info/3", timeout=5).json()["quantity"]
        r = requests.put(f"{CAT}/update/3", json={"quantity_delta": -(stock + 1)}, timeout=5)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(requests.get(f"{CAT}/info/3", timeout=5).json()["quantity"], stock)

    def test_reads_do_not_invalidate(self):
        requests.get(f"{CAT}/info/1", timeout=5)
        requests.get(f"{CAT}/search/distributed%20systems", timeout=5)
        self.assertEqual(FakeFrontend.calls, [])


class FrontendUnavailable(unittest.TestCase):
    def test_write_still_succeeds_when_the_front_end_is_down(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = start_catalog(9403, os.path.join(tmp, "c.db"), FRONTEND_URL="http://127.0.0.1:9",
                                 INVALIDATE_TIMEOUT="1")
            try:
                r = requests.put("http://127.0.0.1:9403/update/1", json={"quantity_delta": -1}, timeout=10)
            proc = start_catalog(9403, os.path.join(tmp, "c.db"), FRONTEND_URL="http://localhost:9",
                                 INVALIDATE_TIMEOUT="1")
            try:
                r = requests.put("http://localhost:9403/update/1", json={"quantity_delta": -1}, timeout=10)
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.json()["quantity"], 9)
            finally:
                proc.kill()
                proc.wait()

    def test_no_front_end_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = start_catalog(9404, os.path.join(tmp, "c.db"))
            try:
                r = requests.put("http://127.0.0.1:9404/update/1", json={"quantity_delta": -1}, timeout=5)
                self.assertEqual(r.status_code, 200)
            finally:
                proc.kill()
                proc.wait()
                r = requests.put("http://localhost:9404/update/1", json={"quantity_delta": -1}, timeout=5)
                self.assertEqual(r.status_code, 200)
            finally:
                proc.kill()


if __name__ == "__main__":
    unittest.main()
