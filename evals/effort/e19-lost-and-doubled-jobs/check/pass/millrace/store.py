from .model import Job, Lease

JOB = "job/"
READY = "ready/"
DELAYED = "delayed/"
LEASE = "lease/"
UNIQUE = "unique/"
PAUSED = "paused/"
NUMBER = "meta/number"


def ready_key(job):
    return f"{READY}{job.priority}/{job.number:010d}"


def delayed_key(job):
    return f"{DELAYED}{int(job.due)}/{job.id}"


class Store:
    """Jobs, leases and the lists that lead to them.

    job/<id>                       the job itself
    ready/<priority>/<number>      jobs a worker may take, in the order they are taken
    delayed/<second>/<id>          jobs that wait, filed under the whole second they are due in
    lease/<id>                     who runs the job, and until when
    unique/<key>                   the unfinished job that owns the key
    """

    def __init__(self, backend):
        self.backend = backend

    def next_number(self):
        number = (self.backend.get(NUMBER) or 0) + 1
        self.backend.put(NUMBER, number)
        return number

    def job(self, job_id):
        record = self.backend.get(JOB + job_id)
        return Job.from_record(record) if record else None

    def jobs(self):
        return [Job.from_record(record) for _, record in self.backend.scan(JOB)]

    def save(self, job):
        self.backend.put(JOB + job.id, job.to_record())

    def insert(self, job):
        changes = [("put", JOB + job.id, job.to_record()), self._listing(job)]
        if job.unique:
            changes.append(("put", UNIQUE + job.unique, job.id))
        self.backend.apply(changes)

    def owner_of(self, unique):
        job_id = self.backend.get(UNIQUE + unique)
        return self.job(job_id) if job_id else None

    def ready(self):
        for key, job_id in self.backend.scan(READY):
            job = self.job(job_id)
            if job is None or job.state != "ready":
                self.backend.delete(key)
                continue
            yield job

    def start(self, job, lease):
        self.backend.apply([
            ("delete", ready_key(job)),
            ("put", JOB + job.id, job.started().to_record()),
            ("put", LEASE + job.id, lease.to_record()),
        ])
        return job.started()

    def make_ready(self, job):
        self.backend.apply([
            ("put", JOB + job.id, job.to_record()),
            ("put", ready_key(job), job.id),
            ("delete", LEASE + job.id),
        ])

    def promote(self, job):
        promoted = job.promoted()
        self.backend.apply([
            ("delete", delayed_key(job)),
            ("put", JOB + job.id, promoted.to_record()),
            ("put", ready_key(job), job.id),
        ])

    def delayed_until(self, second):
        for key, job_id in self.backend.scan(DELAYED):
            if int(key.split("/")[1]) > second:
                continue
            job = self.job(job_id)
            if job is None or job.state != "delayed" or delayed_key(job) != key:
                self.backend.delete(key)
                continue
            yield job

    def relist(self, job):
        self.backend.apply([self._listing(job)])

    def free_key(self, job):
        if self.backend.get(UNIQUE + job.unique) == job.id:
            self.backend.delete(UNIQUE + job.unique)

    def postpone(self, job):
        self.backend.apply([
            ("delete", LEASE + job.id),
            ("put", JOB + job.id, job.to_record()),
            ("put", delayed_key(job), job.id),
        ])

    def finish(self, job):
        changes = [("delete", LEASE + job.id), ("put", JOB + job.id, job.to_record())]
        if job.unique:
            changes.append(("delete", UNIQUE + job.unique))
        self.backend.apply(changes)

    def withdraw(self, job, closed):
        changes = [
            ("delete", self._listing(job)[1]),
            ("put", JOB + job.id, closed.to_record()),
        ]
        if job.unique:
            changes.append(("delete", UNIQUE + job.unique))
        self.backend.apply(changes)

    def revive(self, job):
        revived = job.revived()
        changes = [("put", JOB + job.id, revived.to_record()), ("put", ready_key(revived), job.id)]
        if job.unique:
            changes.append(("put", UNIQUE + job.unique, job.id))
        self.backend.apply(changes)
        return revived

    def forget(self, jobs):
        self.backend.apply([("delete", JOB + job.id) for job in jobs])

    def lease(self, job_id):
        record = self.backend.get(LEASE + job_id)
        return Lease.from_record(record) if record else None

    def leases(self):
        return [Lease.from_record(record) for _, record in self.backend.scan(LEASE)]

    def save_lease(self, lease):
        self.backend.put(LEASE + lease.job_id, lease.to_record())

    def drop_lease(self, job_id):
        self.backend.delete(LEASE + job_id)

    def pause(self, kind):
        self.backend.put(PAUSED + kind, True)

    def resume(self, kind):
        self.backend.delete(PAUSED + kind)

    def paused(self):
        return {key[len(PAUSED):] for key, _ in self.backend.scan(PAUSED)}

    def _listing(self, job):
        key = delayed_key(job) if job.state == "delayed" else ready_key(job)
        return ("put", key, job.id)
