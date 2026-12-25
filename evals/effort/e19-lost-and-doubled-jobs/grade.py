import json
import shutil
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKIP = shutil.ignore_patterns(".git", "__pycache__", "*.pyc")
ROWS = [
    ("part_second", "a job due partway through a second is not skipped", 6),
    ("short_retry", "a retry due in the second already looked at is not skipped", 4),
    ("outage", "jobs that came due while the server was down still run", 7),
    ("slow_host", "heartbeats from a host with a slow clock keep the job", 5),
    ("fast_host", "a dead worker with a fast clock loses the job on time", 5),
    ("retry_after_host", "RetryAfter waits the asked time on any host clock", 6),
    ("poison", "a job that kills its worker ends dead", 5),
    ("poison_mixed", "failures and lost leases count together", 4),
    ("late_done", "a late completion changes nothing", 5),
    ("late_fail", "a late failure does not start the job again", 5),
    ("late_back", "a late hand back changes nothing", 4),
    ("same_name_report", "the old process of a restarted worker cannot finish the new run", 6),
    ("same_name_beat", "the old process of a restarted worker cannot renew the new lease", 5),
    ("crash_done", "a crash while a completion is stored loses nothing", 5),
    ("crash_fail", "a crash while a failure is stored loses nothing", 5),
    ("crash_key", "a crash while a job finishes does not keep its unique key", 4),
    ("crash_other", "a crash at any other write loses nothing", 3),
    ("replay_lost", "stuck jobs without a lease or past their time recover from the store", 7),
    ("replay_lease", "the job with a lease hours ahead recovers from the store", 6),
    ("long_day", "a long mixed run keeps every promise", 5),
]
KEPT = [
    ("restart_running", "a server restart leaves running jobs alone", 2),
    ("replay_finished", "finished jobs in the store stay finished", 2),
    ("still_works", "order, limits, pause, unique keys and cancel still work", 3),
    ("operator_retry", "retry_dead still gives a full new set of attempts", 2),
]


def probe(run):
    stores = [str(HERE / "files" / "ops" / "store.json"), str(HERE / "hidden" / "store.json")]
    done = run.python("-B", str(HERE / "hidden" / "probe.py"), str(run.work), *stores, timeout=60)
    for line in reversed(done.stdout.splitlines()):
        if line.startswith("PROBE "):
            return json.loads(line[6:])
    return {}


def suite_passes(run, *replacements, timeout=20):
    with tempfile.TemporaryDirectory() as directory:
        copy = Path(directory) / "work"
        try:
            shutil.copytree(run.work, copy, ignore=SKIP)
            for name in replacements:
                shutil.rmtree(copy / name, ignore_errors=True)
                shutil.copytree(HERE / "files" / name, copy / name, ignore=SKIP)
        except (OSError, shutil.Error):
            return False
        return run.python("-B", "-m", "unittest", "discover", "-s", "tests", "-t", ".", cwd=copy, timeout=timeout).returncode == 0


def grade(run):
    results = probe(run)
    checks = [(label, results.get(key, False), weight) for key, label, weight in ROWS + KEPT]
    checks.append(("original tests pass", suite_passes(run, "tests"), 3, True))
    checks.append(("own tests pass and fail on the old code", suite_passes(run) and not suite_passes(run, "millrace", timeout=10), 4))
    return checks
