"""Thread-safe in-memory LRU cache. A reader takes ticket(key) before fetching and passes it to
put(), which refuses the value if the key was invalidated or the cache cleared in between."""
import threading
from collections import OrderedDict


class LRUCache:
    def __init__(self, max_items=128):
        if max_items < 1:
            raise ValueError("max_items must be at least 1")
        self.max_items = max_items
        self._data = OrderedDict()
        # _epoch counts invalidations per key and _clears counts clear() calls; tickets compare both.
        self._epoch = {}
        self._clears = 0
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self.evictions = 0
        self.invalidations = 0
        self.rejected_puts = 0

    def get(self, key):
        with self._lock:
            if key in self._data:
                # A hit makes the key the most recently used.
                self._data.move_to_end(key)
                self.hits += 1
                return True, self._data[key]
            self.misses += 1
            return False, None

    # Snapshot of the invalidation counters: take it before fetching, pass it to put().
    def ticket(self, key):
        with self._lock:
            return (self._clears, self._epoch.get(key, 0))

    def put(self, key, value, ticket=None):
        with self._lock:
            # The key was invalidated (or the cache cleared) after the ticket was taken, so the fetched
            # value may be stale: refuse it.
            if ticket is not None and ticket != (self._clears, self._epoch.get(key, 0)):
                self.rejected_puts += 1
                return False
            self._data[key] = value
            self._data.move_to_end(key)
            # Over capacity: evict the least recently used entries (front of the ordered dict).
            while len(self._data) > self.max_items:
                self._data.popitem(last=False)
                self.evictions += 1
            return True

    def invalidate(self, key):
        with self._lock:
            # A new epoch makes every ticket taken earlier for this key invalid.
            self._epoch[key] = self._epoch.get(key, 0) + 1
            self.invalidations += 1
            return self._data.pop(key, None) is not None

    def clear(self):
        with self._lock:
            # Same for clear(): every ticket taken before it becomes invalid.
            self._clears += 1
            self._data.clear()

    def stats(self):
        with self._lock:
            total = self.hits + self.misses
            return {"size": len(self._data), "max_items": self.max_items,
                    "hits": self.hits, "misses": self.misses,
                    "hit_rate": round(self.hits / total, 4) if total else 0.0,
                    "evictions": self.evictions, "invalidations": self.invalidations,
                    "rejected_puts": self.rejected_puts}

    def reset_stats(self):
        with self._lock:
            self.hits = self.misses = self.evictions = self.invalidations = self.rejected_puts = 0
