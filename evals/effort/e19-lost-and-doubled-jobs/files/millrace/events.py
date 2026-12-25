import logging
from datetime import datetime, timezone

log = logging.getLogger("millrace")


def stamp(seconds):
    moment = datetime.fromtimestamp(seconds, timezone.utc)
    return moment.strftime("%H:%M:%S.") + f"{moment.microsecond // 1000:03d}"


class Events:
    """Writes one log line per event, stamped with the queue's clock, and feeds the counters."""

    def __init__(self, clock, metrics):
        self.clock = clock
        self.metrics = metrics

    def emit(self, name, **fields):
        self.metrics.count(name)
        parts = [f"{key}={self._show(key, value)}" for key, value in fields.items()]
        log.info("%s %-13s %s", stamp(self.clock.now()), name, " ".join(parts))

    def _show(self, key, value):
        if key in ("until", "due"):
            return stamp(value)
        if isinstance(value, float):
            return f"{value:.3f}"
        text = str(value)
        return repr(text) if " " in text else text
