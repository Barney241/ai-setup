#!/usr/bin/env python3
import argparse
import ctypes
import datetime
import errno
import hashlib
import json
import os
import pathlib
import re
import resource
import select
import signal
import socket
import subprocess
import sys
import time

SCHEMA = 1
PHASES = ("setup", "build", "test", "lint", "package", "deploy", "other")
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
CREDENTIAL = re.compile(
    r"sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|glpat-[A-Za-z0-9_-]{20,}|npm_[A-Za-z0-9]{36}|hf_[A-Za-z0-9]{30,}|AIza[A-Za-z0-9_-]{35}"
    r"|AKIA[0-9A-Z]{16}|x(key|smtp)sib-[A-Za-z0-9-]{20,}|eyJ[A-Za-z0-9_-]{10,}[.][A-Za-z0-9_-]{10,}[.][A-Za-z0-9_-]{10,}"
)
OPAQUE = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z]*[0-9])(?=[0-9]*[A-Za-z])[A-Za-z0-9]{20,}")
RUN_ID = re.compile(r"[0-9a-f]{32}")
HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}")
SHORTAGES = (errno.EMFILE, errno.ENFILE, errno.ENOMEM, errno.EAGAIN)
CANCEL_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)
PR_SET_PDEATHSIG = 1
PR_SET_CHILD_SUBREAPER = 36
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")
GROUP_SIGNAL_WINDOW_SECONDS = 0.1
DEFAULT_GRACE_SECONDS = 10.0
FIRST_SAMPLE_SECONDS = 0.01
SAMPLE_SECONDS = 0.2
EXPORT_BATCH = 500


def warn(message):
    if sys.stderr is None:
        return
    try:
        print(f"ai-setup ci: warning: {message}", file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass


def prctl(option, value):
    try:
        ctypes.CDLL(None, use_errno=True).prctl(option, value, 0, 0, 0)
    except (OSError, AttributeError):
        pass


def store_dir(environ):
    explicit = environ.get("AI_SETUP_CI_DIR")
    if explicit:
        return pathlib.Path(explicit)
    state = environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local/state")
    return pathlib.Path(state) / "ai-setup" / "ci"


def original_environment():
    descriptor = os.environ.get("AI_SETUP_CI_ENVIRON_FD", "")
    if descriptor.isdigit() and int(descriptor) > 2:
        try:
            with os.fdopen(int(descriptor), "rb") as handle:
                entries = handle.read().split(b"\0")
            return dict(entry.split(b"=", 1) for entry in entries if b"=" in entry)
        except OSError:
            pass
    try:
        with open("/proc/self/environ", "rb") as handle:
            entries = handle.read().split(b"\0")
        return dict(entry.split(b"=", 1) for entry in entries if b"=" in entry)
    except OSError:
        return dict(os.environb)


def credential_like(value):
    return bool(CREDENTIAL.search(value) or OPAQUE.search(value))


def safe(value):
    return bool(value) and LABEL.fullmatch(value) is not None and not credential_like(value)


def label(kind, value):
    if not value:
        return None
    if safe(value):
        return value
    warn(f"ignoring {kind}: use 1-64 letters, digits, dot, dash or underscore, and no credentials")
    return None


def readable(descriptor, seconds):
    poller = select.poll()
    poller.register(descriptor, select.POLLIN)
    return bool(poller.poll(max(0.0, seconds) * 1000))


def run_unsupervised(command, environ, pending=()):
    prctl(PR_SET_CHILD_SUBREAPER, 0)
    for signum in (signal.SIGPIPE, signal.SIGXFSZ, *CANCEL_SIGNALS):
        if signal.getsignal(signum) != signal.SIG_IGN or signum in (signal.SIGPIPE, signal.SIGXFSZ):
            signal.signal(signum, signal.SIG_DFL)
    for signum in pending:
        os.kill(os.getpid(), signum)
    try:
        os.execvpe(command[0], command, environ)
    except OSError as error:
        warn(f"cannot run command: {error.strerror}")
        sys.exit(127 if isinstance(error, FileNotFoundError) else 126)


def parse_moment(text):
    try:
        return float(text)
    except ValueError:
        pass
    moment = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise ValueError("timestamp needs a timezone")
    return moment.timestamp()


def process_entry(pid):
    try:
        with open(f"/proc/{pid}/stat", "rb") as handle:
            fields = handle.read().rsplit(b")", 1)[1].split()
        return (int(fields[1]), int(fields[2]), fields[0], int(fields[21]) * PAGE_SIZE)
    except (OSError, IndexError, ValueError):
        return None


def process_table():
    entries = {int(name): process_entry(name) for name in os.listdir("/proc") if name.isdigit()}
    return {pid: entry for pid, entry in entries.items() if entry}


def listed_children(pid):
    found = []
    try:
        for thread in os.listdir(f"/proc/{pid}/task"):
            with open(f"/proc/{pid}/task/{thread}/children", "rb") as handle:
                found.extend(int(child) for child in handle.read().split())
    except OSError:
        pass
    return found


def walk_descendants(root, excluded):
    found = {}
    pending = listed_children(root)
    while pending:
        pid = pending.pop()
        if pid in excluded or pid in found:
            continue
        entry = process_entry(pid)
        if entry is None or entry[2] == b"Z":
            continue
        found[pid] = entry
        pending.extend(listed_children(pid))
    return found


def descendants(table, root, excluded):
    children = {}
    for pid, entry in table.items():
        children.setdefault(entry[0], []).append(pid)
    found = {}
    pending = list(children.get(root, []))
    while pending:
        pid = pending.pop()
        if pid in excluded or pid in found or table[pid][2] == b"Z":
            continue
        found[pid] = table[pid]
        pending.extend(children.get(pid, []))
    return found


def send_signal(pids, signum):
    for pid in pids:
        try:
            os.kill(pid, signum)
        except (ProcessLookupError, PermissionError):
            pass


class Sentinel:
    def __init__(self, signums):
        self.pid = None
        self.reader = None
        previous = signal.pthread_sigmask(signal.SIG_BLOCK, signums)
        try:
            reader, writer = os.pipe()
            parent = os.getpid()
            pid = os.fork()
            if pid == 0:
                self.watch(signums, writer, parent)
            os.close(writer)
            self.pid, self.reader = pid, reader
        except OSError as error:
            warn(f"cannot detect group signals: {error.strerror}")
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, previous)

    @staticmethod
    def watch(signums, writer, parent):
        try:
            prctl(PR_SET_PDEATHSIG, signal.SIGKILL)
            null = os.open(os.devnull, os.O_RDWR)
            for fd in (0, 1, 2):
                os.dup2(null, fd)
            os.closerange(3, writer)
            os.closerange(writer + 1, os.sysconf("SC_OPEN_MAX"))
            while os.getppid() == parent:
                received = signal.sigwait(signums)
                os.write(writer, bytes([received]))
        finally:
            os._exit(0)

    def saw(self, signum):
        if self.reader is None:
            return False
        deadline = time.monotonic() + GROUP_SIGNAL_WINDOW_SECONDS
        while True:
            if not readable(self.reader, deadline - time.monotonic()):
                return False
            received = os.read(self.reader, 64)
            if not received:
                return False
            if signum in received:
                return True

    def close(self):
        if self.pid is None:
            return
        send_signal([self.pid], signal.SIGKILL)
        try:
            os.waitpid(self.pid, 0)
        except ChildProcessError:
            pass
        os.close(self.reader)
        self.pid = self.reader = None


class Supervisor:
    def __init__(self, argv, environ, grace):
        self.argv = argv
        self.environ = environ
        self.grace = grace
        self.received = []
        self.degraded = False
        self.cancel_signal = None
        self.status = None
        self.cpu_user = 0.0
        self.cpu_system = 0.0
        self.max_rss = 0
        self.tree_rss_peak = 0
        self.samples = 0
        self.sampling_failed = False
        self.left_running = 0
        self.can_walk = os.path.exists(f"/proc/self/task/{os.getpid()}/children")

    def prepare(self):
        prctl(PR_SET_CHILD_SUBREAPER, 1)
        self.wake_reader, wake_writer = os.pipe()
        os.set_blocking(self.wake_reader, False)
        os.set_blocking(wake_writer, False)
        signal.set_wakeup_fd(wake_writer, warn_on_full_buffer=False)
        signal.signal(signal.SIGCHLD, lambda *_: None)
        self.signums = [s for s in CANCEL_SIGNALS if signal.getsignal(s) != signal.SIG_IGN]
        self.sentinel = Sentinel(self.signums)
        for signum in self.signums:
            signal.signal(signum, lambda number, _: self.received.append(number))

    def run(self):
        try:
            early = len(self.received)
            process = subprocess.Popen(
                self.argv,
                env=self.environ,
                close_fds=False,
                preexec_fn=lambda: prctl(PR_SET_PDEATHSIG, signal.SIGTERM),
            )
            try:
                self.supervise(process, self.sentinel, self.wake_reader, early)
            except Exception as error:
                warn(f"supervision failed: {type(error).__name__}")
                self.degraded = True
                self.follow(process.pid)
            process.returncode = self.status
        finally:
            self.sentinel.close()
            signal.set_wakeup_fd(-1)

    def follow(self, child):
        for signum in self.signums:
            signal.signal(signum, lambda number, _: send_signal([child], number))
        if self.status is None:
            send_signal([child], self.received[-1]) if self.received else None
            self.status = os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])

    def reap(self, child):
        while True:
            try:
                pid, status, usage = os.wait4(-1, os.WNOHANG)
            except ChildProcessError:
                return
            if pid == 0:
                return
            self.cpu_user += usage.ru_utime
            self.cpu_system += usage.ru_stime
            self.max_rss = max(self.max_rss, usage.ru_maxrss * 1024)
            if pid == child:
                self.status = os.waitstatus_to_exitcode(status)

    def sample(self, excluded, thorough=False):
        try:
            if thorough or not self.can_walk:
                tree = descendants(process_table(), os.getpid(), excluded)
            else:
                tree = walk_descendants(os.getpid(), excluded)
        except OSError:
            self.sampling_failed = True
            return {}
        total = sum(entry[3] for entry in tree.values())
        if total:
            self.samples += 1
            self.tree_rss_peak = max(self.tree_rss_peak, total)
        return tree

    def supervise(self, process, sentinel, wake_reader, early):
        excluded = {sentinel.pid} if sentinel.pid else set()
        interval = FIRST_SAMPLE_SECONDS
        kill_at = None
        handled = 0
        while True:
            while handled < len(self.received):
                signum = self.received[handled]
                grouped = handled >= early and sentinel.saw(signum)
                handled += 1
                self.cancel_signal = self.cancel_signal or signum
                kill_at = kill_at or time.monotonic() + self.grace
                tree = self.sample(excluded, thorough=True)
                own_group = os.getpgrp()
                send_signal([p for p, e in tree.items() if not (grouped and e[1] == own_group)], signum)
            self.reap(process.pid)
            began = time.monotonic()
            tree = self.sample(excluded, thorough=self.cancel_signal is not None)
            cost = time.monotonic() - began
            if self.status is not None and (self.cancel_signal is None or not tree):
                self.left_running = len(tree)
                return
            if kill_at is not None and time.monotonic() >= kill_at:
                send_signal(tree, signal.SIGKILL)
            if readable(wake_reader, max(interval, cost * 20)):
                os.read(wake_reader, 512)
            interval = min(SAMPLE_SECONDS, interval * 1.5)


def read_io():
    try:
        with open("/proc/self/io") as handle:
            fields = dict(line.split(": ", 1) for line in handle.read().splitlines())
        return int(fields["read_bytes"]), int(fields["write_bytes"])
    except (OSError, KeyError, ValueError):
        return None


def cgroup_limits(root="/sys/fs/cgroup", membership="/proc/self/cgroup"):
    unknown = {"cpu": ("unavailable", None), "memory": ("unavailable", None)}
    try:
        with open(membership) as handle:
            paths = [line.split("::", 1)[1].strip() for line in handle if line.startswith("0::")]
    except OSError:
        return unknown
    if not paths:
        return unknown
    base = pathlib.Path(root)
    node = base / paths[0].lstrip("/")
    levels = [node, *node.parents]
    levels = levels[: levels.index(base) + 1] if base in levels else [base]
    limits = {}
    for resource_name, filename in (("cpu", "cpu.max"), ("memory", "memory.max")):
        values, seen = [], False
        for level in levels:
            try:
                fields = (level / filename).read_text().split()
                seen = True
                if fields[0] != "max":
                    values.append(int(fields[0]) / int(fields[1]) if resource_name == "cpu" else int(fields[0]))
            except (OSError, IndexError, ValueError, ZeroDivisionError):
                continue
        if values:
            limits[resource_name] = ("limited", min(values))
        else:
            limits[resource_name] = ("unlimited" if seen else "unavailable", None)
    return limits


def job_run_id(environ, run_id):
    inherited = environ.get("AI_SETUP_CI_JOB_RUN")
    if inherited and RUN_ID.fullmatch(inherited):
        return inherited
    if environ.get("GITHUB_RUN_ID"):
        parts = [environ.get(name, "") for name in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_JOB", "RUNNER_NAME")]
        return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:32]
    return run_id


def identity(options, environ, run_id):
    parent = environ.get("AI_SETUP_CI_PARENT")
    parent = parent if parent and RUN_ID.fullmatch(parent) else None
    try:
        depth = int(environ.get("AI_SETUP_CI_DEPTH", "0")) if parent else 0
    except ValueError:
        depth = 1
    phase = options.phase or environ.get("AI_SETUP_CI_PHASE") or None
    if phase and phase not in PHASES:
        warn(f"ignoring phase: use one of {', '.join(PHASES)}")
        phase = None
    return {
        "schema": SCHEMA,
        "run_id": run_id,
        "job_run_id": job_run_id(environ, run_id),
        "parent_run_id": parent,
        "depth": max(depth, 1) if parent else 0,
        "project": label("project", options.project or environ.get("AI_SETUP_CI_PROJECT")),
        "job": label("job", options.job or environ.get("AI_SETUP_CI_JOB") or environ.get("GITHUB_JOB")),
        "step": label("step", options.step or environ.get("AI_SETUP_CI_STEP")),
        "phase": phase,
    }


def queue_seconds(options, environ, started, depth, unavailable):
    text = options.queued_at or (environ.get("AI_SETUP_CI_QUEUED_AT") if depth == 0 else None)
    if not text:
        unavailable["queue_seconds"] = "nested_run" if depth else "not_supplied"
        return None
    try:
        waited = started - parse_moment(text)
    except ValueError:
        warn("ignoring queued-at: use epoch seconds or ISO 8601 with a timezone")
        unavailable["queue_seconds"] = "invalid_timestamp"
        return None
    if not 0 <= waited < 10 * 365 * 86400:
        unavailable["queue_seconds"] = "out_of_range"
        return None
    return round(waited, 3)


def measure(record, supervisor, io_before, io_after, wrapper_rss, unavailable):
    record["cpu_user_seconds"] = round(supervisor.cpu_user, 4)
    record["cpu_system_seconds"] = round(supervisor.cpu_system, 4)
    if supervisor.max_rss > wrapper_rss:
        record["max_process_rss_bytes"] = supervisor.max_rss
    else:
        record["max_process_rss_bytes"] = None
        unavailable["max_process_rss_bytes"] = "below_wrapper_floor"
    record["tree_rss_peak_bytes"] = supervisor.tree_rss_peak if supervisor.samples else None
    if not supervisor.samples:
        unavailable["tree_rss_peak_bytes"] = "proc_unreadable" if supervisor.sampling_failed else "never_sampled"
    record["rss_samples"] = supervisor.samples
    if io_before and io_after:
        record["read_bytes"] = max(0, io_after[0] - io_before[0])
        record["write_bytes"] = max(0, io_after[1] - io_before[1])
    else:
        record["read_bytes"] = record["write_bytes"] = None
        unavailable["read_bytes"] = unavailable["write_bytes"] = "proc_io_unreadable"
    limits = cgroup_limits()
    record["cpu_limit_state"], record["cpu_limit_cores"] = limits["cpu"]
    record["memory_limit_state"], record["memory_limit_bytes"] = limits["memory"]
    record["cpus_available"] = len(os.sched_getaffinity(0))
    record["processes_left_running"] = supervisor.left_running


def write_record(directory, record):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    partial = directory / f".{record['run_id']}.tmp"
    descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w") as handle:
            json.dump(record, handle, sort_keys=True)
        os.replace(partial, directory / f"{record['run_id']}.json")
    finally:
        partial.unlink(missing_ok=True)


def exit_like(status):
    if status >= 0:
        sys.exit(status)
    signum = -status
    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, resource.getrlimit(resource.RLIMIT_CORE)[1]))
        if signum not in (signal.SIGKILL, signal.SIGSTOP):
            signal.signal(signum, signal.SIG_DFL)
        signal.pthread_sigmask(signal.SIG_UNBLOCK, [signum])
        os.kill(os.getpid(), signum)
    except (OSError, ValueError):
        pass
    sys.exit(128 + signum)


def cmd_run(options):
    command = options.command
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        sys.exit("usage: ai-setup ci run [--job J] [--step S] [--phase P] -- command [args...]")
    raw_environ = original_environment()
    environ = {os.fsdecode(k): os.fsdecode(v) for k, v in raw_environ.items()}
    record = identity(options, environ, os.urandom(16).hex())
    unavailable = {}
    started = time.time()
    record["started_at"] = round(started, 3)
    record["queue_seconds"] = queue_seconds(options, environ, started, record["depth"], unavailable)
    child_environ = dict(raw_environ)
    child_environ[b"AI_SETUP_CI_JOB_RUN"] = record["job_run_id"].encode()
    child_environ[b"AI_SETUP_CI_PARENT"] = record["run_id"].encode()
    child_environ[b"AI_SETUP_CI_DEPTH"] = str(record["depth"] + 1).encode()
    try:
        grace = float(environ.get("AI_SETUP_CI_GRACE_SECONDS", DEFAULT_GRACE_SECONDS))
    except ValueError:
        grace = DEFAULT_GRACE_SECONDS
    supervisor = Supervisor(command, child_environ, grace)
    wrapper_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    try:
        supervisor.prepare()
    except Exception as error:
        warn(f"running without metrics: {type(error).__name__}")
        run_unsupervised(command, child_environ)
    io_before = read_io()
    clock = time.monotonic()
    spawn_error = None
    try:
        supervisor.run()
    except OSError as error:
        if supervisor.status is not None:
            raise
        if error.errno in SHORTAGES:
            warn(f"running without metrics: {error.strerror}")
            run_unsupervised(command, child_environ, supervisor.received)
        spawn_error = error
        supervisor.status = 127 if isinstance(error, FileNotFoundError) else 126
        warn(f"cannot run command: {error.strerror}")
    status = supervisor.status
    if supervisor.degraded:
        warn("metrics not recorded")
        exit_like(status)
    try:
        record["elapsed_seconds"] = round(time.monotonic() - clock, 4)
        io_after = read_io()
        if spawn_error:
            record["outcome"] = "spawn_error"
        elif supervisor.cancel_signal or -status in CANCEL_SIGNALS:
            record["outcome"] = "cancelled"
        else:
            record["outcome"] = "success" if status == 0 else "failure"
        record["exit_code"] = status if status >= 0 else None
        record["signal"] = -status if status < 0 else None
        record["cancel_signal"] = supervisor.cancel_signal
        measure(record, supervisor, io_before, io_after, wrapper_rss, unavailable)
        record["unavailable"] = unavailable
        write_record(store_dir(environ), record)
    except Exception as error:
        warn(f"metrics not recorded: {type(error).__name__}")
    exit_like(status)


def load_records(directory, since):
    records, skipped = [], 0
    for path in sorted(directory.glob("*.json")):
        try:
            record = json.loads(path.read_text())
            if record["schema"] != SCHEMA:
                skipped += 1
                continue
            if record["started_at"] >= since and LABEL.fullmatch(record["run_id"]):
                records.append(record)
        except (OSError, ValueError, KeyError, TypeError):
            skipped += 1
    return list({record["run_id"]: record for record in records}.values()), skipped


def quantile(values, level):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(level * len(ordered)))] if ordered else None


def known(records, key):
    return [record[key] for record in records if record.get(key) is not None]


def rounded(value, digits=3):
    return None if value is None else round(value, digits)


def summarise(records):
    groups = {}
    for record in records:
        key = tuple(record.get(name) or "" for name in ("project", "job", "step", "phase")) + (int(record.get("depth", 0) > 0),)
        groups.setdefault(key, []).append(record)
    rows = []
    for key, group in groups.items():
        with_cpu = [r for r in group if r.get("cpu_user_seconds") is not None and r.get("cpu_system_seconds") is not None]
        cpu = [r["cpu_user_seconds"] + r["cpu_system_seconds"] for r in with_cpu]
        wall = sum(r["elapsed_seconds"] for r in with_cpu)
        queued = known(group, "queue_seconds")
        rows.append({
            "project": key[0],
            "job": key[1],
            "step": key[2],
            "phase": key[3],
            "nested": key[4],
            "runs": len(group),
            "failed": sum(r["outcome"] in ("failure", "spawn_error") for r in group),
            "cancelled": sum(r["outcome"] == "cancelled" for r in group),
            "p50_seconds": rounded(quantile(known(group, "elapsed_seconds"), 0.5)),
            "p95_seconds": rounded(quantile(known(group, "elapsed_seconds"), 0.95)),
            "total_seconds": rounded(sum(known(group, "elapsed_seconds"))),
            "cpu_measured": len(cpu),
            "cpu_seconds": rounded(sum(cpu)) if cpu else None,
            "cores_used": rounded(sum(cpu) / wall, 2) if cpu and wall else None,
            "tree_rss_measured": len(known(group, "tree_rss_peak_bytes")),
            "sampled_tree_rss_bytes": max(known(group, "tree_rss_peak_bytes"), default=None),
            "process_rss_measured": len(known(group, "max_process_rss_bytes")),
            "max_process_rss_bytes": max(known(group, "max_process_rss_bytes"), default=None),
            "io_measured": len(known(group, "read_bytes")),
            "read_bytes": sum(known(group, "read_bytes")) if known(group, "read_bytes") else None,
            "write_bytes": sum(known(group, "write_bytes")) if known(group, "write_bytes") else None,
            "queue_measured": len(queued),
            "p50_queue_seconds": rounded(quantile(queued, 0.5)),
        })
    rows.sort(key=lambda r: (-r["total_seconds"], r["project"], r["job"], r["step"], r["phase"], r["nested"]))
    return rows


def cmd_report(options):
    since = time.time() - options.days * 86400
    records, skipped = load_records(store_dir(os.environ), since)
    rows = summarise(records)
    if options.json:
        print(json.dumps({"schema": SCHEMA, "skipped_records": skipped, "rows": rows}, indent=2))
        return
    if skipped:
        warn(f"skipped {skipped} unreadable or unknown-version records")
    if not rows:
        print("no runs recorded")
        return
    columns = list(rows[0])
    print("\t".join(columns))
    for row in rows:
        print("\t".join("?" if row[c] is None else str(row[c]) or "-" for c in columns))


def log_record(record):
    attributes = []
    for key, value in sorted(record.items()):
        if value is None or value == {}:
            continue
        text = json.dumps(value, sort_keys=True) if isinstance(value, dict) else str(value)
        attributes.append({"key": key, "value": {"stringValue": text}})
    return {
        "timeUnixNano": str(int(record["started_at"] * 1000) * 1_000_000),
        "body": {"stringValue": "ci_run"},
        "attributes": attributes,
    }


def otlp_payload(records, host):
    return {"resourceLogs": [{
        "resource": {"attributes": [
            {"key": "service.name", "value": {"stringValue": "ai-setup"}},
            {"key": "host.name", "value": {"stringValue": host}},
        ]},
        "scopeLogs": [{"scope": {"name": "ai-setup-ci"}, "logRecords": [log_record(r) for r in records]}],
    }]}


def send(endpoint, payload):
    import gzip
    import urllib.request

    request = urllib.request.Request(
        f"{endpoint.rstrip('/')}/v1/logs",
        data=gzip.compress(json.dumps(payload).encode()),
        headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        response.read()


def cmd_export(options):
    if not HOST.fullmatch(options.host) or credential_like(options.host):
        sys.exit("ai-setup ci: --host must be a host name")
    directory = store_dir(os.environ)
    records, skipped = load_records(directory, 0)
    pending = [r for r in records if options.all or not (directory / f"{r['run_id']}.exported").exists()]
    if skipped:
        warn(f"skipped {skipped} unreadable or unknown-version records")
    if options.dry_run:
        print(json.dumps(otlp_payload(pending, options.host)))
        return
    endpoint = options.endpoint or os.environ.get("AI_SETUP_TELEMETRY_ENDPOINT")
    if not endpoint:
        sys.exit("ai-setup ci: export needs AI_SETUP_TELEMETRY_ENDPOINT or --endpoint")
    for start in range(0, len(pending), EXPORT_BATCH):
        batch = pending[start : start + EXPORT_BATCH]
        try:
            send(endpoint, otlp_payload(batch, options.host))
        except (OSError, ValueError) as error:
            sys.exit(f"ai-setup ci: export failed after {start} runs: {type(error).__name__}")
        for record in batch:
            (directory / f"{record['run_id']}.exported").touch(mode=0o600)
    print(f"exported {len(pending)} runs")


def parse(argv):
    parser = argparse.ArgumentParser(prog="ai-setup ci", description="Run CI steps and report what they cost.")
    commands = parser.add_subparsers(dest="action", required=True)
    run = commands.add_parser("run", help="run a command and record its metrics")
    for name in ("job", "step", "phase", "project", "queued-at"):
        run.add_argument(f"--{name}")
    run.add_argument("command", nargs=argparse.REMAINDER)
    run.set_defaults(handler=cmd_run)
    report = commands.add_parser("report", help="summarise locally recorded runs")
    report.add_argument("--days", type=int, default=7)
    report.add_argument("--json", action="store_true")
    report.set_defaults(handler=cmd_report)
    export = commands.add_parser("export", help="send recorded runs to the telemetry collector")
    export.add_argument("--endpoint")
    export.add_argument("--host", default=socket.gethostname())
    export.add_argument("--all", action="store_true", help="resend runs already exported")
    export.add_argument("--dry-run", action="store_true", help="print the payload, send nothing")
    export.set_defaults(handler=cmd_export)
    return parser.parse_args(argv)


def main():
    options = parse(sys.argv[1:])
    options.handler(options)


if __name__ == "__main__":
    main()
