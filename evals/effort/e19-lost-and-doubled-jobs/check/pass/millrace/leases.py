from .errors import LeaseLost
from .model import DEAD, DELAYED, READY, RUNNING, Lease


class Leases:
    def __init__(self, store, clock, config, events):
        self.store = store
        self.clock = clock
        self.config = config
        self.events = events

    def grant(self, job, worker):
        return Lease(
            job_id=job.id,
            kind=job.kind,
            worker=worker,
            token=self.store.next_number(),
            expires=self.clock.now() + self.config.lease_seconds,
        )

    def renew(self, lease):
        self.held_job(lease)
        lease = lease.until(self.clock.now() + self.config.lease_seconds)
        self.store.save_lease(lease)
        self.events.emit("renewed", job=lease.job_id, worker=lease.worker, until=lease.expires)
        return lease

    def held_job(self, lease):
        job = self.store.job(lease.job_id)
        held = self.store.lease(lease.job_id)
        if job is None or job.state != RUNNING or held is None or held.token != lease.token:
            raise LeaseLost(lease.job_id)
        return job

    def reap(self):
        """Take jobs back from workers that went silent."""
        now = self.clock.now()
        taken = 0
        for lease in self.store.leases():
            if lease.expires > now:
                continue
            job = self.store.job(lease.job_id)
            if job is None or job.state != RUNNING:
                self.store.drop_lease(lease.job_id)
                continue
            taken += 1
            self.events.emit("lease-expired", job=job.id, worker=lease.worker, attempt=job.attempts)
            self._take_back(job, f"worker {lease.worker} went silent")
        return taken

    def recover(self):
        """Repair what an earlier server left behind when it died between two writes."""
        latest = self.clock.now() + self.config.lease_seconds
        leases = {lease.job_id: lease for lease in self.store.leases()}
        for job in self.store.jobs():
            lease = leases.get(job.id)
            if job.state == RUNNING and lease is None:
                self._take_back(job, "the outcome was not stored")
            elif job.state == RUNNING and lease.expires > latest:
                self.store.save_lease(lease.until(latest))
            elif job.state != RUNNING and lease is not None:
                self.store.drop_lease(job.id)
            if job.state in (READY, DELAYED):
                self.store.relist(job)
            if job.is_finished and job.unique:
                self.store.free_key(job)

    def _take_back(self, job, reason):
        if job.exhausted:
            self.store.finish(job.closed(DEAD, self.clock.now(), error=reason))
            self.events.emit("dead", job=job.id, attempt=job.attempts)
        else:
            self.store.make_ready(job.promoted())
