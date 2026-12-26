from .errors import HandBack, LeaseLost, RetryAfter


class Run:
    """What a handler gets: the job's data and a way to say it is still alive."""

    def __init__(self, worker, job, lease):
        self._worker = worker
        self._lease = lease
        self._beaten = worker.clock.monotonic()
        self.job_id = job.id
        self.payload = job.payload
        self.attempt = job.attempts

    @property
    def lease(self):
        return self._lease

    def heartbeat(self):
        """Keep the job for another lease_seconds. Cheap to call often."""
        clock = self._worker.clock
        length = self._worker.queue.config.lease_seconds
        if clock.monotonic() - self._beaten < length / 4:
            return
        self._lease = self._worker.queue.renew(self._lease.until(clock.now() + length))
        self._beaten = clock.monotonic()


class Worker:
    """Runs handlers on one host. `clock` is that host's own clock."""

    def __init__(self, queue, name, handlers, clock):
        self.queue = queue
        self.name = name
        self.handlers = dict(handlers)
        self.clock = clock

    def step(self):
        """Take one job and run it. Returns how it went, or None when there was nothing to do."""
        claimed = self.queue.claim(self.name, set(self.handlers))
        if claimed is None:
            return None
        job, lease = claimed
        run = Run(self, job, lease)
        try:
            return self._run(self.handlers[job.kind], run)
        except LeaseLost:
            return "lost"

    def _run(self, handler, run):
        try:
            result = handler(run)
        except LeaseLost:
            raise
        except HandBack:
            self.queue.release(run.lease)
            return "released"
        except RetryAfter as wait:
            self.queue.fail(run.lease, str(wait), retry_at=self.clock.now() + wait.seconds)
            return "failed"
        except Exception as error:
            self.queue.fail(run.lease, f"{type(error).__name__}: {error}")
            return "failed"
        self.queue.complete(run.lease, result)
        return "done"
