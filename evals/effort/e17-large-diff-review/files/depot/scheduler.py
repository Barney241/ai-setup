import logging
import time

log = logging.getLogger(__name__)


class Scheduler:
    def __init__(self, app, jobs):
        self.app = app
        self.jobs = [[0.0, seconds, job] for seconds, job in jobs]

    def run_due(self, at=None):
        at = time.monotonic() if at is None else at
        for entry in self.jobs:
            due, seconds, job = entry
            if at >= due:
                entry[0] = at + seconds
                try:
                    job(self.app)
                except Exception:
                    log.exception("job %s failed", job.__name__)

    def run_forever(self):
        while True:
            self.run_due()
            time.sleep(1)
