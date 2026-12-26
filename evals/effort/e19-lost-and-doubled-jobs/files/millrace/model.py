from dataclasses import asdict, dataclass, field, replace

READY = "ready"
DELAYED = "delayed"
RUNNING = "running"
DONE = "done"
DEAD = "dead"
CANCELLED = "cancelled"

FINISHED = frozenset({DONE, DEAD, CANCELLED})
STATES = (READY, DELAYED, RUNNING, DONE, DEAD, CANCELLED)


@dataclass(frozen=True)
class Job:
    id: str
    number: int
    kind: str
    payload: dict = field(default_factory=dict)
    priority: int = 5
    max_attempts: int = 5
    unique: str = ""
    state: str = READY
    attempts: int = 0
    due: float = 0.0
    created: float = 0.0
    finished: float = 0.0
    error: str = ""
    result: object = None

    @property
    def is_finished(self):
        return self.state in FINISHED

    @property
    def exhausted(self):
        return self.attempts >= self.max_attempts

    def started(self):
        return replace(self, state=RUNNING, attempts=self.attempts + 1, due=0.0)

    def delayed(self, due, error):
        return replace(self, state=DELAYED, due=due, error=error)

    def promoted(self):
        return replace(self, state=READY, due=0.0)

    def handed_back(self):
        return replace(self, state=READY, attempts=self.attempts - 1)

    def revived(self):
        return replace(self, state=READY, attempts=0, due=0.0, finished=0.0)

    def closed(self, state, now, error="", result=None):
        return replace(self, state=state, finished=now, due=0.0, error=error, result=result)

    def to_record(self):
        return asdict(self)

    @classmethod
    def from_record(cls, record):
        return cls(**record)


@dataclass(frozen=True)
class Lease:
    job_id: str
    kind: str
    worker: str
    token: int
    expires: float

    def until(self, expires):
        return replace(self, expires=expires)

    def to_record(self):
        return asdict(self)

    @classmethod
    def from_record(cls, record):
        return cls(**record)
