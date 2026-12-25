class Scheduler:
    """Moves waiting jobs to the ready list once they are due."""

    def __init__(self, store, clock, events):
        self.store = store
        self.clock = clock
        self.events = events
        self.seen = int(clock.now())

    def wait(self, job):
        self.store.file_delayed(job)

    def promote_due(self):
        now = self.clock.now()
        moved = 0
        for second in range(self.seen + 1, int(now) + 1):
            for _, job in self.store.delayed_in(second):
                if job is None or job.due > now:
                    continue
                self.store.promote(job)
                self.events.emit("due", job=job.id, late=now - job.due)
                moved += 1
        self.seen = int(now)
        return moved
