from collections import Counter


class Limits:
    """How many jobs of one kind may run at the same time."""

    def __init__(self, store, config):
        self.store = store
        self.limits = dict(config.limits)

    def full_kinds(self):
        if not self.limits:
            return set()
        running = Counter(lease.kind for lease in self.store.leases())
        return {kind for kind, limit in self.limits.items() if running[kind] >= limit}
