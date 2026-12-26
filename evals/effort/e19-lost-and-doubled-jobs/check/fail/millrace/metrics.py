from collections import Counter

from .model import STATES


class Metrics:
    """Counters since this process started. Nothing here is stored."""

    def __init__(self):
        self.counters = Counter()

    def count(self, name, amount=1):
        self.counters[name] += amount

    def report(self, jobs, now):
        states = Counter(job.state for job in jobs)
        waiting = [now - job.created for job in jobs if job.state == "ready"]
        return {
            "states": {state: states[state] for state in STATES},
            "oldest_ready": max(waiting, default=0.0),
            "events": dict(self.counters),
        }

    def text(self, jobs, now):
        report = self.report(jobs, now)
        lines = [f'millrace_jobs{{state="{state}"}} {count}' for state, count in report["states"].items()]
        lines.append(f'millrace_oldest_ready_seconds {report["oldest_ready"]:.3f}')
        for name, count in sorted(report["events"].items()):
            lines.append(f'millrace_events_total{{event="{name}"}} {count}')
        return "\n".join(lines) + "\n"
