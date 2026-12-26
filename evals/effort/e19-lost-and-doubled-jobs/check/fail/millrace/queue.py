from .config import Config
from .errors import UnknownJob
from .events import Events
from .leases import Leases
from .limits import Limits
from .metrics import Metrics
from .model import CANCELLED, DEAD, DELAYED, DONE, READY, RUNNING, Job
from .retries import Retries
from .scheduler import Scheduler
from .store import Store


class Queue:
    """The queue server. One process owns the store and handles one call at a time."""

    def __init__(self, backend, clock, config=None):
        self.clock = clock
        self.config = config or Config()
        self.metrics = Metrics()
        self.events = Events(clock, self.metrics)
        self.store = Store(backend)
        self.leases = Leases(self.store, clock, self.config, self.events)
        self.scheduler = Scheduler(self.store, clock, self.events)
        self.retries = Retries(self.store, clock, self.config, self.events)
        self.limits = Limits(self.store, self.config)
        self._recover()

    def _recover(self):
        leased = {lease.job_id for lease in self.store.leases()}
        for job in self.store.jobs():
            if job.state == RUNNING and job.id not in leased:
                self.store.make_ready(job.promoted())

    def enqueue(self, kind, payload=None, *, delay=0.0, priority=5, unique="", max_attempts=None):
        """Add a job and return its id. A `unique` key that is taken returns the job that has it."""
        if not 0 <= priority <= 9:
            raise ValueError("priority must be 0..9")
        if delay < 0:
            raise ValueError("delay must not be negative")
        if unique:
            owner = self.store.owner_of(unique)
            if owner is not None:
                self.events.emit("duplicate", job=owner.id, unique=unique)
                return owner.id
        now = self.clock.now()
        number = self.store.next_number()
        job = Job(
            id=f"j{number}",
            number=number,
            kind=kind,
            payload=payload or {},
            priority=priority,
            max_attempts=max_attempts or self.config.max_attempts,
            unique=unique,
            state=DELAYED if delay else READY,
            due=now + delay if delay else 0.0,
            created=now,
        )
        self.store.insert(job)
        self.events.emit("enqueued", job=job.id, kind=kind)
        return job.id

    def get(self, job_id):
        job = self.store.job(job_id)
        if job is None:
            raise UnknownJob(job_id)
        return job

    def tick(self):
        """Housekeeping. The server calls this about once a second, never at exact seconds."""
        self.leases.reap()
        self.scheduler.promote_due()

    def claim(self, worker, kinds):
        blocked = self.store.paused() | self.limits.full_kinds()
        for job in self.store.ready():
            if job.kind not in kinds or job.kind in blocked:
                continue
            lease = self.leases.grant(job, worker)
            running = self.store.start(job, lease)
            self.events.emit("claimed", job=job.id, worker=worker, attempt=running.attempts, until=lease.expires)
            return running, lease
        return None

    def renew(self, lease):
        return self.leases.renew(lease)

    def complete(self, lease, result=None):
        job = self.leases.held_job(lease)
        self.store.finish(job.closed(DONE, self.clock.now(), result=result))
        self.events.emit("done", job=job.id, worker=lease.worker, attempt=job.attempts)

    def fail(self, lease, error, retry_at=None):
        job = self.leases.held_job(lease)
        self.events.emit("failed", job=job.id, worker=lease.worker, attempt=job.attempts)
        self.retries.failed(job, error, retry_at)

    def release(self, lease):
        """Give a job back unfinished. The attempt does not count."""
        job = self.leases.held_job(lease)
        self.store.make_ready(job.handed_back())
        self.events.emit("released", job=job.id, worker=lease.worker)

    def cancel(self, job_id):
        """Cancel a job that is not running yet. Returns whether it was cancelled."""
        job = self.get(job_id)
        if job.state not in (READY, DELAYED):
            return False
        self.store.withdraw(job, job.closed(CANCELLED, self.clock.now()))
        self.events.emit("cancelled", job=job.id)
        return True

    def retry_dead(self, job_id):
        """An operator gives a dead job a full new set of attempts."""
        job = self.get(job_id)
        if job.state != DEAD:
            raise ValueError(f"{job_id} is {job.state}, not dead")
        if job.unique:
            owner = self.store.owner_of(job.unique)
            if owner is not None:
                raise ValueError(f"{job.unique} is taken by {owner.id}")
        self.store.revive(job)
        self.events.emit("revived", job=job.id)

    def pause(self, kind):
        self.store.pause(kind)

    def resume(self, kind):
        self.store.resume(kind)

    def purge(self):
        """Forget jobs that finished longer than `keep_finished` ago."""
        limit = self.clock.now() - self.config.keep_finished
        old = [job for job in self.store.jobs() if job.is_finished and job.finished < limit]
        self.store.forget(old)
        return len(old)

    def stats(self):
        return self.metrics.report(self.store.jobs(), self.clock.now())
