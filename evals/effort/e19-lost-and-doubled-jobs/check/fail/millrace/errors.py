class LeaseLost(Exception):
    """The caller does not hold the job any more."""


class UnknownJob(KeyError):
    pass


class RetryAfter(Exception):
    """Raised by a handler to fail this attempt and try again after `seconds`."""

    def __init__(self, seconds, reason="asked to wait"):
        super().__init__(reason)
        self.seconds = seconds


class HandBack(Exception):
    """Raised by a handler that has to stop early, for example on shutdown."""
