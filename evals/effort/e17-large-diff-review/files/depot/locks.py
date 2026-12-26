import threading
from contextlib import contextmanager

_guard = threading.Lock()
_locks = {}


def _named(name):
    with _guard:
        return _locks.setdefault(name, threading.RLock())


@contextmanager
def hold(name):
    lock = _named(name)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()
