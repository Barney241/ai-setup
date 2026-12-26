import zlib

from .model import DEAD


class Retries:
    def __init__(self, store, scheduler, clock, config, events):
        self.store = store
        self.scheduler = scheduler
        self.clock = clock
        self.config = config
        self.events = events

    def backoff(self, job):
        """Seconds to wait after a failed attempt: doubling, capped, shortened by a per-job jitter."""
        delay = self.config.backoff_base
        for _ in range(job.attempts - 1):
            delay = min(delay * 2, self.config.backoff_cap)
        spread = zlib.crc32(f"{job.id}:{job.attempts}".encode()) % 1000 / 1000
        return delay * (1 - self.config.jitter * spread)

    def failed(self, job, error, retry_at=None):
        now = self.clock.now()
        if job.exhausted:
            self.store.finish(job.closed(DEAD, now, error=error))
            self.events.emit("dead", job=job.id, attempt=job.attempts, error=error)
            return
        due = now + self.backoff(job) if retry_at is None else retry_at
        waiting = job.delayed(due, error)
        self.store.save(waiting)
        self.store.drop_lease(job.id)
        self.scheduler.wait(waiting)
        self.events.emit("retry", job=job.id, attempt=job.attempts, due=due, error=error)
