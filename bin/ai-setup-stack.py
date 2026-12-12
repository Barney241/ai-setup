#!/usr/bin/env python3
import argparse
import contextlib
import fcntl
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

STATE_ROOT = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "ai-setup"
STATE_DIR = STATE_ROOT / "stacks"
MANIFEST_DIR = Path(os.environ.get("AI_SETUP_PROJECTS_DIR") or STATE_ROOT / "projects")
UNIT_PREFIX = os.environ.get("AI_SETUP_STACK_UNIT_PREFIX", "ai-setup-stack-")
REAPER_UNIT = "ai-setup-stack-reaper"
HEARTBEAT_TTL_SECONDS = 15 * 60
DEFAULT_IDLE_STOP = "2h"
DEFAULT_READY_TIMEOUT = 180
UP_SETTLE_SECONDS = 2
AGENT_PROCESS_NAMES = {"claude", "codex", "agy", "antigravity", "gemini"}
HOLDER_ENV_VARS = ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "CODEX_SESSION_ID", "T3CODE_THREAD_ID")
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
DURATION_PATTERN = re.compile(r"^(\d+)\s*([smhd]?)$")
DURATION_UNITS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}


class StackError(Exception):
    pass


def say(message):
    print(f"ai-setup stack: {message}")


def warn(message):
    print(f"ai-setup stack: {message}", file=sys.stderr)


def parse_duration(value):
    if value is None:
        value = DEFAULT_IDLE_STOP
    if isinstance(value, int):
        return value
    text = str(value).strip().lower()
    if text == "never":
        return None
    match = DURATION_PATTERN.match(text)
    if not match:
        raise StackError(f"bad duration {value!r}: use e.g. 90s, 30m, 2h, 1d or never")
    return int(match.group(1)) * DURATION_UNITS[match.group(2)]


def format_age(seconds):
    if seconds is None:
        return "-"
    seconds = int(seconds)
    if seconds >= 86400:
        return f"{seconds // 86400}d{seconds % 86400 // 3600}h"
    if seconds >= 3600:
        return f"{seconds // 3600}h{seconds % 3600 // 60}m"
    if seconds >= 60:
        return f"{seconds // 60}m"
    return f"{seconds}s"


class Stack:
    def __init__(self, name, kind, path, spec):
        self.name = name
        self.kind = kind
        self.path = path
        self.up = spec.get("up")
        self.down = spec.get("down")
        self.ready = spec.get("ready")
        self.uses = list(spec.get("uses", []))
        self.ports = [int(port) for port in spec.get("ports", [])]
        self.idle_stop = parse_duration(spec.get("idle_stop", DEFAULT_IDLE_STOP))
        self.ready_timeout = int(spec.get("ready_timeout", DEFAULT_READY_TIMEOUT))
        self.env = {str(key): str(value) for key, value in spec.get("env", {}).items()}
        if not self.up:
            raise StackError(f"{kind} {name} has no [stack] up command")

    @property
    def unit(self):
        return f"{UNIT_PREFIX}{self.name}.service"

    @property
    def workdir(self):
        return self.path if self.path and self.path.is_dir() else MANIFEST_DIR

    def wrap(self, command):
        argv = ["sh", "-c", command]
        if (self.workdir / ".envrc").is_file() and shutil.which("direnv"):
            argv = ["direnv", "exec", str(self.workdir), *argv]
        return argv


def read_manifest(file, kind):
    with open(file, "rb") as handle:
        data = tomllib.load(handle)
    name = data.get("name", file.stem)
    if name != file.stem:
        raise StackError(f"{file}: name {name!r} must match the file name")
    spec = data.get("stack")
    if spec is None and kind == "service":
        spec = {key: value for key, value in data.items() if key not in ("name", "path")}
    if not spec:
        return None
    path = Path(os.path.expanduser(data["path"])) if data.get("path") else None
    return Stack(name, kind, path, spec)


def load_stacks():
    stacks = {}
    for kind, folder in (("project", "projects"), ("service", "services")):
        for file in sorted((MANIFEST_DIR / folder).glob("*.toml")):
            try:
                stack = read_manifest(file, kind)
            except (tomllib.TOMLDecodeError, StackError, ValueError, TypeError) as error:
                warn(f"skipping {file}: {error}")
                continue
            if stack is None:
                continue
            if stack.name in stacks:
                raise StackError(f"{stack.name} is both a project and a service in {MANIFEST_DIR}; rename one")
            stacks[stack.name] = stack
    return stacks


def find_stack(stacks, name):
    if not NAME_PATTERN.match(name):
        raise StackError(f"bad stack name {name!r}")
    if name not in stacks:
        raise StackError(f"no project or service named {name} with a [stack] table in {MANIFEST_DIR}")
    return stacks[name]


def dependency_order(stacks, name, seen=None, trail=()):
    if seen is None:
        seen = []
    if name in trail:
        raise StackError(f"stack uses form a cycle: {' -> '.join((*trail, name))}")
    stack = find_stack(stacks, name)
    for dependency in stack.uses:
        dependency_order(stacks, dependency, seen, (*trail, name))
    if name not in seen:
        seen.append(name)
    return seen


@contextlib.contextmanager
def locked(name, waiting_message=None):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(STATE_DIR / f"{name}.lock", "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if waiting_message:
                say(waiting_message)
            fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


STATE_FILE_NAME = "state.json"


def read_state():
    try:
        with open(STATE_DIR / STATE_FILE_NAME) as handle:
            state = json.load(handle)
    except FileNotFoundError:
        state = {}
    except json.JSONDecodeError:
        warn(f"{STATE_DIR / STATE_FILE_NAME} is corrupt; starting from empty state")
        state = {}
    state.setdefault("stacks", {})
    return state


def write_state(state):
    target = STATE_DIR / STATE_FILE_NAME
    temporary = target.with_suffix(f".{os.getpid()}.tmp")
    with open(temporary, "w") as handle:
        json.dump(state, handle, indent=2, sort_keys=True)
    os.replace(temporary, target)


@contextlib.contextmanager
def state_transaction():
    with locked("state"):
        state = read_state()
        yield state
        write_state(state)


def stack_entry(state, name):
    return state["stacks"].setdefault(name, {"leases": {}, "idle_since": time.time()})


def systemctl(*args, check=False):
    result = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        raise StackError(f"systemctl --user {' '.join(args)} failed: {result.stderr.strip()}")
    return result


def require_user_bus():
    if not shutil.which("systemctl") or systemctl("show-environment").returncode != 0:
        raise StackError("cannot reach the systemd user manager; run this outside the sandbox")


def unit_properties(unit):
    result = systemctl("show", unit, "--property=ActiveState,SubState,ActiveEnterTimestampMonotonic,LoadState")
    properties = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    return properties


def unit_active(unit):
    return unit_properties(unit).get("ActiveState") in ("active", "activating", "reloading")


def unit_uptime(unit):
    properties = unit_properties(unit)
    if properties.get("ActiveState") not in ("active", "activating"):
        return None
    started = int(properties.get("ActiveEnterTimestampMonotonic") or 0)
    if not started:
        return None
    return time.clock_gettime(time.CLOCK_MONOTONIC) - started / 1_000_000


def port_in_use(port):
    for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        with contextlib.suppress(OSError), socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.5)
            if probe.connect_ex((address, port)) == 0:
                return True
    return False


def up_still_running(unit):
    properties = unit_properties(unit)
    if properties.get("ActiveState") != "active" or properties.get("SubState") == "exited":
        return False
    return (unit_uptime(unit) or 0) >= UP_SETTLE_SECONDS


def probe_ready(stack, timeout=3):
    ready = stack.ready
    if not ready:
        return up_still_running(stack.unit)
    if ready.startswith(("http://", "https://")):
        try:
            with urllib.request.urlopen(ready, timeout=timeout) as response:
                return response.status < 500
        except urllib.error.HTTPError as error:
            return error.code < 500
        except (urllib.error.URLError, OSError, ValueError):
            return False
    tcp = re.match(r"^(?:tcp://)?([A-Za-z0-9.\-]+|\[[0-9a-fA-F:]+\]):(\d+)$", ready)
    if tcp:
        try:
            with socket.create_connection((tcp.group(1).strip("[]"), int(tcp.group(2))), timeout=timeout):
                return True
        except OSError:
            return False
    try:
        result = subprocess.run(stack.wrap(ready), cwd=stack.workdir, capture_output=True, timeout=max(timeout, 10))
    except subprocess.TimeoutExpired:
        return False
    return result.returncode == 0


def running_stack_using_port(stacks, port, exclude):
    for other in stacks.values():
        if other.name != exclude and port in other.ports and unit_active(other.unit):
            return other.name
    return None


def check_ports(stacks, stack):
    for port in stack.ports:
        if not port_in_use(port):
            continue
        owner = running_stack_using_port(stacks, port, stack.name)
        holder = f"stack {owner}" if owner else "a process outside ai-setup stack"
        raise StackError(f"port {port} for {stack.name} is already taken by {holder}; not starting")


def journal_tail(unit, lines=20):
    result = subprocess.run(
        ["journalctl", "--user", "-u", unit, "-n", str(lines), "--no-pager", "-o", "cat"],
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def start_unit(stack):
    properties = unit_properties(stack.unit)
    if properties.get("ActiveState") == "failed" or properties.get("LoadState") == "loaded":
        systemctl("stop", stack.unit)
        systemctl("reset-failed", stack.unit)
    environment = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "AI_SETUP_STACK": stack.name, **stack.env}
    argv = [
        "systemd-run",
        "--user",
        "--quiet",
        f"--unit={stack.unit}",
        f"--description=ai-setup stack {stack.name}",
        f"--working-directory={stack.workdir}",
        "--property=RemainAfterExit=yes",
        "--property=KillMode=control-group",
        "--property=TimeoutStopSec=60",
    ]
    argv += [f"--setenv={key}={value}" for key, value in environment.items()]
    argv += ["--", *stack.wrap(stack.up)]
    result = subprocess.run(argv, capture_output=True, text=True)
    if result.returncode != 0:
        raise StackError(f"systemd-run for {stack.name} failed: {result.stderr.strip()}")


def wait_ready(stack):
    deadline = time.monotonic() + stack.ready_timeout
    while time.monotonic() < deadline:
        properties = unit_properties(stack.unit)
        if properties.get("ActiveState") in ("failed", "inactive"):
            raise StackError(f"{stack.name} exited while starting:\n{journal_tail(stack.unit)}")
        if not stack.ready and properties.get("SubState") == "exited":
            raise StackError(
                f"{stack.name}'s up command exited, so there is nothing to watch; "
                f"set ready in its manifest when up starts something in the background"
            )
        if probe_ready(stack):
            return
        time.sleep(1)
    raise StackError(
        f"{stack.name} not ready after {stack.ready_timeout}s; it is still running "
        f"(ai-setup stack logs {stack.name}):\n{journal_tail(stack.unit)}"
    )


def bring_up(stacks, name):
    for current in dependency_order(stacks, name):
        stack = stacks[current]
        with locked(f"up-{current}", f"waiting for {current}: another session is starting or stopping it"):
            if unit_active(stack.unit):
                if probe_ready(stack):
                    say(f"{current} already running")
                    continue
                wait_ready(stack)
                say(f"{current} ready")
                continue
            check_ports(stacks, stack)
            say(f"starting {current} as {stack.unit}")
            start_unit(stack)
            with state_transaction() as state:
                entry = stack_entry(state, current)
                entry["started_at"] = time.time()
                entry["idle_since"] = time.time()
            wait_ready(stack)
            say(f"{current} ready")


def process_start_time(pid):
    try:
        with open(f"/proc/{pid}/stat") as handle:
            return int(handle.read().rsplit(")", 1)[1].split()[19])
    except (OSError, IndexError, ValueError):
        return None


def process_name(pid):
    try:
        with open(f"/proc/{pid}/comm") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def parent_pid(pid):
    try:
        with open(f"/proc/{pid}/stat") as handle:
            return int(handle.read().rsplit(")", 1)[1].split()[1])
    except (OSError, IndexError, ValueError):
        return 0


def in_host_pid_namespace():
    return process_name(1) in ("systemd", "init")


def agent_ancestor():
    pid = os.getppid()
    while pid > 1:
        if process_name(pid) in AGENT_PROCESS_NAMES:
            return pid
        pid = parent_pid(pid)
    return None


def holder_pid():
    claude_pid = os.environ.get("CLAUDE_PID", "")
    if claude_pid.isdigit():
        return int(claude_pid)
    if not in_host_pid_namespace():
        return None
    return agent_ancestor()


def default_holder():
    for variable in HOLDER_ENV_VARS:
        value = os.environ.get(variable)
        if value:
            return value
    return f"pid-{holder_pid() or os.getppid()}"


def holder_alive(lease):
    pid = lease.get("pid")
    if not pid:
        return time.time() - lease.get("heartbeat", 0) < HEARTBEAT_TTL_SECONDS
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    started = lease.get("pid_start")
    return started is None or process_start_time(pid) in (None, started)


def add_lease(state, name, holder, reason, pid):
    entry = stack_entry(state, name)
    lease = entry["leases"].setdefault(holder, {"since": time.time(), "reasons": []})
    if reason not in lease["reasons"]:
        lease["reasons"].append(reason)
    lease["heartbeat"] = time.time()
    lease["pid"] = pid
    lease["pid_start"] = process_start_time(pid) if pid and in_host_pid_namespace() else None


def drop_reason(state, name, holder, reason):
    entry = state["stacks"].get(name)
    if not entry or holder not in entry["leases"]:
        return False
    lease = entry["leases"][holder]
    if reason is not None and reason in lease["reasons"]:
        lease["reasons"].remove(reason)
    if reason is None or not lease["reasons"]:
        del entry["leases"][holder]
        if not entry["leases"]:
            entry["idle_since"] = time.time()
        return True
    return False


def holds_reason(state, name, holder, reason):
    lease = state["stacks"].get(name, {}).get("leases", {}).get(holder)
    return bool(lease) and reason in lease["reasons"]


def refresh_heartbeat(state, holder):
    refreshed = False
    for entry in state["stacks"].values():
        if holder in entry["leases"]:
            entry["leases"][holder]["heartbeat"] = time.time()
            refreshed = True
    return refreshed


def lease_targets(stacks, name):
    order = dependency_order(stacks, name)
    return [(dependency, "direct" if dependency == name else f"via:{name}") for dependency in order]


def cmd_up(stacks, args):
    require_user_bus()
    bring_up(stacks, args.name)


def cmd_use(stacks, args):
    require_user_bus()
    holder = args.holder or default_holder()
    pid = args.pid if args.pid is not None else holder_pid()
    targets = lease_targets(stacks, args.name)
    with state_transaction() as state:
        added = [(name, reason) for name, reason in targets if not holds_reason(state, name, holder, reason)]
        for name, reason in targets:
            add_lease(state, name, holder, reason, pid)
        refresh_heartbeat(state, holder)
    try:
        bring_up(stacks, args.name)
    except StackError:
        with state_transaction() as state:
            for name, reason in added:
                drop_reason(state, name, holder, reason)
        raise
    holder_flag = "" if any(os.environ.get(variable) == holder for variable in HOLDER_ENV_VARS) else f" --holder {holder}"
    say(f"{args.name} leased to {holder}; release it with: ai-setup stack done {args.name}{holder_flag}")
    if not pid:
        say(f"the lease has no process to watch; it expires {HEARTBEAT_TTL_SECONDS // 60} minutes after your last use or ls")


def cmd_done(stacks, args):
    holder = args.holder or default_holder()
    released = []
    with state_transaction() as state:
        if args.all:
            for name in list(state["stacks"]):
                if drop_reason(state, name, holder, None):
                    released.append(name)
        else:
            targets = lease_targets(stacks, args.name) if args.name in stacks else [(args.name, "direct")]
            for name, reason in targets:
                if drop_reason(state, name, holder, reason):
                    released.append(name)
    if released:
        say(f"released {', '.join(released)} for {holder}")
    elif not args.quiet:
        say(f"{holder} held no lease{' on ' + args.name if args.name else 's'}")


def running_dependents(stacks, name):
    return [other.name for other in stacks.values() if name in other.uses and unit_active(other.unit)]


def stop_stack(stack):
    if stack.down:
        result = subprocess.run(stack.wrap(stack.down), cwd=stack.workdir, capture_output=True, text=True, timeout=300)
        if result.returncode != 0:
            warn(f"{stack.name} down command failed ({result.returncode}): {result.stderr.strip()[-500:]}")
    systemctl("stop", stack.unit)
    systemctl("reset-failed", stack.unit)
    with state_transaction() as state:
        entry = stack_entry(state, stack.name)
        entry.pop("started_at", None)
        entry["idle_since"] = time.time()


def cmd_down(stacks, args):
    require_user_bus()
    stack = find_stack(stacks, args.name)
    holder = args.holder or default_holder()
    with locked(f"up-{stack.name}", f"waiting for {stack.name}: another session is starting or stopping it"):
        with state_transaction() as state:
            leases = stack_entry(state, stack.name)["leases"]
            others = sorted(name for name in leases if name != holder)
            dependents = running_dependents(stacks, stack.name)
            if (others or dependents) and not args.force:
                reasons = []
                if others:
                    reasons.append(f"held by {', '.join(others)}")
                if dependents:
                    reasons.append(f"used by running {', '.join(dependents)}")
                raise StackError(f"not stopping {stack.name}: {'; '.join(reasons)} (use --force to stop anyway)")
            if others:
                warn(f"forcing {stack.name} down; dropping leases of {', '.join(others)}")
            leases.clear()
        stop_stack(stack)
    say(f"stopped {stack.name}")


def reap_leases(state):
    dropped = []
    for name, entry in state["stacks"].items():
        for holder, lease in list(entry["leases"].items()):
            if holder_alive(lease):
                pin_process_start(lease)
                continue
            del entry["leases"][holder]
            dropped.append(f"{name}:{holder}")
            if not entry["leases"]:
                entry["idle_since"] = time.time()
    return dropped


def pin_process_start(lease):
    if lease.get("pid") and lease.get("pid_start") is None and in_host_pid_namespace():
        lease["pid_start"] = process_start_time(lease["pid"])


def idle_candidates(stacks, state, now):
    candidates = []
    for stack in stacks.values():
        if stack.idle_stop is None or not unit_active(stack.unit):
            continue
        entry = stack_entry(state, stack.name)
        if entry["leases"]:
            continue
        idle_since = max(entry.get("idle_since", now), entry.get("started_at", 0))
        if now - idle_since >= stack.idle_stop and not running_dependents(stacks, stack.name):
            candidates.append(stack)
    return candidates


def cmd_reap(stacks, args):
    require_user_bus()
    with state_transaction() as state:
        for line in reap_leases(state):
            say(f"dropped stale lease {line}")
    attempted = set()
    while True:
        with state_transaction() as state:
            candidates = [stack for stack in idle_candidates(stacks, state, time.time()) if stack.name not in attempted]
        if not candidates:
            break
        for stack in candidates:
            attempted.add(stack.name)
            with locked(f"up-{stack.name}"):
                with state_transaction() as state:
                    if stack_entry(state, stack.name)["leases"]:
                        continue
                say(f"stopping idle {stack.name}")
                stop_stack(stack)


def cmd_ls(stacks, args):
    require_user_bus()
    with state_transaction() as state:
        refresh_heartbeat(state, default_holder())
    rows = [("NAME", "KIND", "STATE", "HEALTH", "UPTIME", "PORTS", "HOLDERS")]
    for stack in sorted(stacks.values(), key=lambda item: (item.kind, item.name)):
        properties = unit_properties(stack.unit)
        active = properties.get("ActiveState", "inactive")
        unit_state = active if active in ("inactive", "failed") else f"{active}/{properties.get('SubState', '')}"
        health = ("ready" if probe_ready(stack, timeout=1) else "not-ready") if active == "active" else "-"
        leases = state["stacks"].get(stack.name, {}).get("leases", {})
        holders = ",".join(holder[:12] for holder in sorted(leases)) or "-"
        ports = ",".join(str(port) for port in stack.ports) or "-"
        rows.append((stack.name, stack.kind, unit_state, health, format_age(unit_uptime(stack.unit)), ports, holders))
    widths = [max(len(row[index]) for row in rows) for index in range(len(rows[0]))]
    for row in rows:
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())


def cmd_logs(stacks, args):
    stack = find_stack(stacks, args.name)
    argv = ["journalctl", "--user", "-u", stack.unit, "-n", str(args.lines), "--no-pager"]
    if args.follow:
        argv.append("-f")
    os.execvp("journalctl", argv)


def reaper_units(command):
    service = f"""[Unit]
Description=Stop idle ai-setup stacks and drop dead leases

[Service]
Type=oneshot
Environment=PATH={os.environ.get("PATH", "/usr/bin:/bin")}
ExecStart={command}
"""
    timer = """[Unit]
Description=Reap idle ai-setup stacks

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min

[Install]
WantedBy=timers.target
"""
    return service, timer


def cmd_install_reaper(stacks, args):
    require_user_bus()
    existing = systemctl("cat", f"{REAPER_UNIT}.timer")
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    unit_dir = data_home / "systemd" / "user"
    if existing.returncode == 0 and str(unit_dir) not in existing.stdout:
        say(f"{REAPER_UNIT}.timer is already provided elsewhere; leaving it")
        systemctl("enable", "--now", f"{REAPER_UNIT}.timer")
        return
    cli = shutil.which("ai-setup")
    command = f"{cli} stack reap" if cli else f"{sys.executable} {Path(__file__).resolve()} reap"
    service, timer = reaper_units(command)
    unit_dir.mkdir(parents=True, exist_ok=True)
    changed = False
    for suffix, content in ((".service", service), (".timer", timer)):
        target = unit_dir / f"{REAPER_UNIT}{suffix}"
        if not target.exists() or target.read_text() != content:
            target.write_text(content)
            changed = True
    if changed:
        systemctl("daemon-reload", check=True)
    systemctl("enable", "--now", f"{REAPER_UNIT}.timer", check=True)
    say(f"reaper timer enabled ({unit_dir / REAPER_UNIT}.timer)")


def build_parser():
    parser = argparse.ArgumentParser(prog="ai-setup stack", description="Shared dev stacks that outlive the session that started them.")
    sub = parser.add_subparsers(dest="command", required=True)
    up = sub.add_parser("up", help="start a stack and the services it uses, without taking a lease")
    up.add_argument("name")
    use = sub.add_parser("use", help="start a stack if needed and take a lease on it")
    use.add_argument("name")
    use.add_argument("--holder")
    use.add_argument("--pid", type=int, help=argparse.SUPPRESS)
    done = sub.add_parser("done", help="release a lease; never stops anything")
    done.add_argument("name", nargs="?")
    done.add_argument("--holder")
    done.add_argument("--all", action="store_true", help="release every lease of the holder")
    done.add_argument("--quiet", action="store_true")
    down = sub.add_parser("down", help="stop a stack; refuses while other sessions hold it")
    down.add_argument("name")
    down.add_argument("--holder")
    down.add_argument("--force", action="store_true")
    sub.add_parser("ls", help="list stacks with state, health, uptime, ports and holders")
    logs = sub.add_parser("logs", help="show a stack's journal")
    logs.add_argument("name")
    logs.add_argument("-n", "--lines", type=int, default=100)
    logs.add_argument("-f", "--follow", action="store_true")
    sub.add_parser("reap", help="drop dead leases and stop idle stacks (run by the reaper timer)")
    sub.add_parser("install-reaper", help="install and enable the systemd --user reaper timer")
    return parser


COMMANDS = {
    "up": cmd_up,
    "use": cmd_use,
    "done": cmd_done,
    "down": cmd_down,
    "ls": cmd_ls,
    "logs": cmd_logs,
    "reap": cmd_reap,
    "install-reaper": cmd_install_reaper,
}


def main(argv):
    args = build_parser().parse_args(argv)
    if args.command == "done" and not args.all and not args.name:
        build_parser().error("done needs a name or --all")
    try:
        stacks = load_stacks()
        COMMANDS[args.command](stacks, args)
    except StackError as error:
        warn(f"error: {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
