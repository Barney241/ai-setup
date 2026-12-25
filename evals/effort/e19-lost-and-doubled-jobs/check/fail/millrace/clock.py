import time


class SystemClock:
    def now(self):
        return time.time()

    def monotonic(self):
        return time.monotonic()


class ManualClock:
    """A clock that only moves when told to."""

    def __init__(self, now=1_790_000_000.0):
        self._now = float(now)
        self._ticks = 0.0

    def now(self):
        return self._now

    def monotonic(self):
        return self._ticks

    def advance(self, seconds):
        if seconds < 0:
            raise ValueError("use set() to move the clock back")
        self._now += seconds
        self._ticks += seconds

    def set(self, now):
        self._now = float(now)
