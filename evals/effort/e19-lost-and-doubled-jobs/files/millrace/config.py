from dataclasses import dataclass, field


@dataclass(frozen=True)
class Config:
    lease_seconds: float = 60.0
    max_attempts: int = 5
    backoff_base: float = 2.0
    backoff_cap: float = 900.0
    jitter: float = 0.25
    keep_finished: float = 7 * 86400.0
    limits: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.backoff_base <= 0 or self.backoff_cap < self.backoff_base:
            raise ValueError("backoff_cap must not be below backoff_base")
        if not 0 <= self.jitter < 1:
            raise ValueError("jitter must be in [0, 1)")
        for kind, limit in self.limits.items():
            if limit < 1:
                raise ValueError(f"limit for {kind} must be at least 1")
