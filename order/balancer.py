"""Round-robin load balancer with failover."""
import threading

import requests
from urllib3.exceptions import NewConnectionError


def parse_urls(value):
    return [u.strip().rstrip("/") for u in value.split(",") if u.strip()]


def _never_sent(exc):
    """True if the request provably never reached the replica."""
    if isinstance(exc, requests.ConnectTimeout):
        return True
    # A failed connection attempt (NewConnectionError) means nothing was sent.
    if isinstance(exc, requests.ConnectionError) and exc.args:
        return isinstance(getattr(exc.args[0], "reason", None), NewConnectionError)
    return False


class Balancer:
    """Sends each request to the next replica in turn (or to `prefer` first, to keep the calls of
    one purchase on the same replica). Reads are retried on another replica after
    any network error; writes only if the request never reached the replica."""

    def __init__(self, name, urls):
        if not urls:
            raise ValueError(f"{name}: at least one replica URL is required")
        self.name = name
        self.urls = list(urls)
        self.counts = {u: 0 for u in self.urls}
        self._next = 0
        self._lock = threading.Lock()

    def _start_index(self):
        with self._lock:
            # Round robin: each request starts at the next replica in turn.
            i = self._next
            self._next = (i + 1) % len(self.urls)
            return i

    def request(self, method, path, prefer=None, **kwargs):
        # prefer= pins the call to one replica, so both catalog calls of a purchase hit the same one.
        start = self.urls.index(prefer) if prefer in self.urls else self._start_index()
        last_exc = None
        for k in range(len(self.urls)):
            url = self.urls[(start + k) % len(self.urls)]
            try:
                resp = requests.request(method, url + path, **kwargs)
            except requests.RequestException as exc:
                last_exc = exc
                # Reads can always go to the next replica; a write only if it never reached this one,
                # so it cannot be applied twice.
                if method.upper() == "GET" or _never_sent(exc):
                    continue
                raise
            with self._lock:
                self.counts[url] += 1
            return resp, url
        # Every replica failed.
        raise last_exc
