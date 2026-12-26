import threading
import time


class Cache:
    def __init__(self):
        self._entries = {}
        self._guard = threading.Lock()

    def get(self, key):
        with self._guard:
            value, until = self._entries.get(key, (None, 0))
            return value if until > time.monotonic() else None

    def set(self, key, value, seconds):
        with self._guard:
            self._entries[key] = (value, time.monotonic() + seconds)

    def drop(self, key):
        with self._guard:
            self._entries.pop(key, None)

    def clear(self):
        with self._guard:
            self._entries.clear()


shared = Cache()
