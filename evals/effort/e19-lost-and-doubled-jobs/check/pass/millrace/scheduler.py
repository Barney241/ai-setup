class Scheduler:
    """Moves waiting jobs to the ready list once they are due."""

    def __init__(self, store, clock, events):
        self.store = store
        self.clock = clock
        self.events = events

    def promote_due(self):
        now = self.clock.now()
        moved = 0
        for job in self.store.delayed_until(int(now)):
            if job.due > now:
                continue
            self.store.promote(job)
            self.events.emit("due", job=job.id, late=now - job.due)
            moved += 1
        return moved
