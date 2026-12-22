import importlib.machinery
import importlib.util
import inspect
import json
import os
import pathlib
import pty
import re
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import textwrap
import time
import unittest
from unittest import mock

from test_local_gate import GATE, RUN_A, RUN_B, Case, wait_for

UNIT = ("python3", "-I", "-m", "unittest", "discover", "-s", "tests", "-p", "test_ci.py")
CLIENT = textwrap.dedent(
    """
    import json, os, signal, sys, time
    out = os.environ["CLIENT_LOG"]
    if sys.argv[1:] == ["vm-run", "--capability"]:
        with open(out + ".probes", "a") as handle:
            handle.write("x")
        if os.environ.get("CLIENT_PROBE_SLOW"):
            import subprocess
            helper = subprocess.Popen(["sleep", os.environ["CLIENT_PROBE_SLOW"]])
            with open(out + ".probing.new", "w") as handle:
                handle.write(f"{os.getpid()} {helper.pid}")
            os.rename(out + ".probing.new", out + ".probing")
            time.sleep(float(os.environ["CLIENT_PROBE_SLOW"]))
        sys.stdout.write(os.environ.get("CLIENT_CAPABILITY", "vm-run-v1\\n"))
        sys.exit(int(os.environ.get("CLIENT_PROBE_EXIT", "0")))
    with open(out, "a") as handle:
        handle.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "slot": "AI_SETUP_CI_SLOT" in os.environ, "stdin": sys.stdin.read()}) + "\\n")
    marker = sys.argv[sys.argv.index("--status-file") + 1]
    def write(text):
        with open(marker, "w") as handle:
            handle.write(text)
    write(os.environ.get("CLIENT_MARKER", "dispatched\\n"))
    if os.environ.get("CLIENT_WAIT"):
        def stop(number, frame):
            open(out + ".signal", "w").write(str(number))
            sys.exit(int(os.environ.get("CLIENT_STOP_EXIT", 128 + number)))
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(number, stop)
        open(out + ".pid", "w").write(str(os.getpid()))
        open(out + ".ready", "w").close()
        time.sleep(30)
    if os.environ.get("CLIENT_STUBBORN"):
        signal.signal(signal.SIGTERM, lambda number, frame: open(out + ".signals", "a").write(f"{number}\\n"))
        open(out + ".pid", "w").write(str(os.getpid()))
        open(out + ".ready", "w").close()
        time.sleep(60)
    if os.environ.get("CLIENT_SLOW"):
        time.sleep(float(os.environ["CLIENT_SLOW"]))
    if os.environ.get("CLIENT_SELF_SIGNAL"):
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        os.kill(os.getpid(), int(os.environ["CLIENT_SELF_SIGNAL"]))
        time.sleep(30)
    if os.environ.get("CLIENT_COUNT"):
        seen = []
        def count(number, frame):
            seen.append(number)
            open(out + ".signals", "a").write(f"{number}\\n")
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(number, count)
        open(out + ".pid", "w").write(str(os.getpid()))
        open(out + ".ready", "w").close()
        for _ in range(300):
            time.sleep(0.1)
            if seen:
                time.sleep(1.5)
                sys.exit(128 + seen[0])
    if os.environ.get("CLIENT_KILL"):
        os.kill(os.getpid(), signal.SIGKILL)
    print("remote output")
    sys.exit(int(os.environ.get("CLIENT_EXIT", "0")))
    """
)
LOCAL_TEST = textwrap.dedent(
    """
    import os, unittest

    class Local(unittest.TestCase):
        def test_mark(self):
            with open(os.environ["LOCAL_LOG"], "a") as handle:
                handle.write("x")
    """
)


FIRST_FREEZE = "    if outcome == PRESTART:\n        freeze_signals(received)\n"
KILL_SELF = "    os.kill(os.getpid(), signal.SIGTERM)\n"
KILL_SELF_INDENTED = "        os.kill(os.getpid(), signal.SIGTERM)\n        thaw_signals()\n"
FALLBACK_HANDOFF = "        thaw_signals()\n"
WAIT_FOR_CLIENT = "status = process.wait()"
AFTER_SPAWN_FAILURE = (
    "exec(\"while not os.path.exists(os.environ['CLIENT_LOG'] + '.ready'):\\n"
    "    time.sleep(0.01)\\nraise OSError(5, 'injected')\")"
)
SIGNAL_AFTER_HANDLERS = (
    "    previous = {\n        number: signal.signal(number, forward)\n        for number in FORWARDED_SIGNALS\n"
    "        if signal.getsignal(number) != signal.SIG_IGN\n    }\n"
)
SPAWN_FAILURE = "preexec_fn=die_with_parent(os.getpid(), own_group=True),"
SPAWN_FAILS_HERE = "cwd='/nonexistent-injected-directory',"

HOST_TOOLCHAIN = re.compile(r"(CC|CXX|CPP|LD|AR|AS|NM|RANLIB|STRIP|[A-Z]*FLAGS|IN_NIX_SHELL|(LD_|CGO_|PKG_CONFIG|GO|RUST|CARGO_|NODE_|PYTHON|PYTEST_|JEST_|NIX_).*)")
COMPLETED_THEN_FAILURE ="exec(\"process.wait()\\nraise OSError(5, 'injected')\")"
TERM_THEN_FAILURE = (
    "exec(\"while not os.path.exists(os.environ['CLIENT_LOG'] + '.ready'):\\n    time.sleep(0.01)\\n"
    "os.kill(os.getpid(), signal.SIGTERM)\\ntime.sleep(0.05)\\nraise OSError(5, 'injected')\")"
)
LOG_TERM_DELIVERIES_AFTER = 'WORKERS_VARIABLE = "AI_SETUP_CI_WORKERS"\n'
LOG_TERM_DELIVERIES = (
    "_real_kill = os.kill\n\n\n"
    "def _logged_kill(pid, number):\n"
    "    if number == signal.SIGTERM and pid != os.getpid():\n"
    "        with open(os.environ['CLIENT_LOG'] + '.kills', 'a') as handle:\n"
    "            handle.write('x')\n"
    "    _real_kill(pid, number)\n\n\n"
    "os.kill = _logged_kill\n"
)
TERM_BURST = 40
TERM_BURST_PAUSE = 0.005

REFUSAL_WITHOUT_AFFIRMATION = (
    ({"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "0"}, (70,)),
    ({"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "1"}, (1,)),
    ({"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "143"}, (143,)),
    ({"CLIENT_MARKER": "prestart\n", "CLIENT_SELF_SIGNAL": "15"}, (143, -15, 241)),
    ({"CLIENT_MARKER": "prestart\n", "CLIENT_SELF_SIGNAL": "1"}, (129, -1, 255)),
    ({"CLIENT_MARKER": "cancelled\n", "CLIENT_EXIT": "143"}, (143,)),
    ({"CLIENT_MARKER": "cancelled\n", "CLIENT_EXIT": "130"}, (130,)),
    ({"CLIENT_MARKER": "cancelled\n", "CLIENT_EXIT": "0"}, (70,)),
)

LINT = ("go", "run", "main.go", "--lint-only", "alpha")
LABELS = ("demo", "lint", "lint")


class RemoteCase(Case):
    def setUp(self):
        super().setUp()
        self.client = self.tmp / "client" / "ci-worker-run"
        self.client.parent.mkdir()
        self.client.write_text(f"#!{sys.executable}\n{CLIENT}")
        self.client.chmod(0o755)
        helper = self.gate_path()
        source = helper.read_text()
        declared = 'REMOTE_CLIENT = "/run/current-system/sw/bin/ci-worker-run"'
        self.assertEqual(source.count(declared), 1)
        helper.write_text(source.replace(declared, f"REMOTE_CLIENT = {str(self.client)!r}"))
        self.toolchain = self.tmp.resolve() / "toolchain" / "bin"
        self.toolchain.mkdir(parents=True)
        self.inject('SYSTEM_ROOTS = (*TOOLCHAIN_ROOTS, ', f'{str(self.toolchain.parent) + os.sep!r}, ')
        self.checkout = self.tmp / "checkout"
        self.service = self.checkout / "ci"
        self.service.mkdir(parents=True)
        (self.checkout / "tests").mkdir()
        (self.checkout / "tests" / "test_ci.py").write_text(LOCAL_TEST)
        (self.checkout / ".git").write_text("gitdir: elsewhere\n")
        self.client_log = self.tmp / "client.log"
        self.local_log = self.tmp / "local.log"
        self.env.update(
            AI_SETUP_CI_WORKERS="one,two",
            CLIENT_LOG=str(self.client_log),
            LOCAL_LOG=str(self.local_log),
            TMPDIR=str(self.out),
        )
        self.custom = self.tmp / "path"
        self.custom.mkdir()
        self.write_program(self.toolchain / "go")
        self.write_program(self.toolchain / "python3", f'exec {shlex.quote(sys.executable)} "$@"')
        self.host_path = self.env["PATH"]
        self.env["PATH"] = os.pathsep.join((str(self.custom), str(self.toolchain), self.host_path))
        for name in [name for name in self.env if HOST_TOOLCHAIN.fullmatch(name)]:
            del self.env[name]

    @staticmethod
    def write_program(path, body='printf x >>"$LOCAL_LOG"'):
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)
        return path

    def gate(self, *args, **kwargs):
        return super().gate(*args, **{"stdin": subprocess.DEVNULL, **kwargs})

    def spawn(self, *args, **kwargs):
        return super().spawn(*args, **{"stdin": subprocess.DEVNULL, **kwargs})

    def inject(self, anchor, addition, occurrence=0, replace=False):
        helper = self.gate_path()
        source = helper.read_text()
        position = -1
        for _ in range(occurrence + 1):
            position = source.find(anchor, position + 1)
            self.assertNotEqual(position, -1, anchor)
        if replace:
            helper.write_text(source[:position] + addition + source[position + len(anchor):])
        else:
            cut = position + len(anchor)
            helper.write_text(source[:cut] + addition + source[cut:])

    def term_pending_after_the_first_freeze(self, occurrence):
        self.inject(FIRST_FREEZE, KILL_SELF, occurrence)

    def term_pending_at_the_fallback_handoff(self, occurrence):
        self.inject(FALLBACK_HANDOFF, KILL_SELF_INDENTED, occurrence, replace=True)

    def fail_after_the_spawn(self):
        self.inject(WAIT_FOR_CLIENT, AFTER_SPAWN_FAILURE, replace=True)

    def log_term_deliveries(self):
        self.inject(LOG_TERM_DELIVERIES_AFTER, LOG_TERM_DELIVERIES)

    def term_deliveries(self):
        path = pathlib.Path(f"{self.client_log}.kills")
        return len(path.read_text()) if path.exists() else 0

    def assert_client_stopped_once(self):
        wait_for(lambda: self.is_gone(self.client_pid()), seconds=12)
        self.assertEqual(pathlib.Path(f"{self.client_log}.signal").read_text(), str(int(signal.SIGTERM)))

    def run_gate(self, command=UNIT, labels=("ai-setup", "unit", "test"), flags=(), env=None, cwd=None):
        return self.gate(*flags, *labels, "--", *command, env=env, cwd=cwd or self.checkout)

    def run_listed(self, command=LINT, labels=LABELS, env=None, cwd=None, flags=(), **kwargs):
        return self.gate(*flags, *labels, "--", *command, env=env, cwd=cwd or self.service, **kwargs)

    def assert_stays(self, **kwargs):
        self.local_log.unlink(missing_ok=True)
        self.client_log.unlink(missing_ok=True)
        done = self.run_listed(**kwargs)
        self.assertEqual(done.returncode, 0, (kwargs, done.stderr))
        self.assertEqual((self.dispatches(), self.local_runs()), ([], 1), (kwargs, done.stderr))
        self.assertEqual(done.stderr, "", kwargs)

    def assert_routes(self, **kwargs):
        self.local_log.unlink(missing_ok=True)
        self.client_log.unlink(missing_ok=True)
        done = self.run_listed(**kwargs)
        self.assertEqual((done.returncode, done.stdout), (0, "remote output\n"), (kwargs, done.stderr))
        (call,) = self.dispatches()
        self.assertEqual(self.local_runs(), 0, kwargs)
        return call

    def probes(self):
        path = pathlib.Path(f"{self.client_log}.probes")
        return len(path.read_text()) if path.exists() else 0

    def probing_pids(self):
        path = pathlib.Path(f"{self.client_log}.probing")
        wait_for(path.exists)
        return [int(pid) for pid in path.read_text().split()]

    def dispatches(self):
        if not self.client_log.exists():
            return []
        return [json.loads(line) for line in self.client_log.read_text().splitlines()]

    def local_runs(self):
        return len(self.local_log.read_text()) if self.local_log.exists() else 0

    def client_signals(self):
        path = pathlib.Path(f"{self.client_log}.signals")
        return path.read_text().split() if path.exists() else []

    def client_pid(self):
        return int(pathlib.Path(f"{self.client_log}.pid").read_text())

    @staticmethod
    def reap_group(process):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        process.wait(timeout=20)

    def start_running(self, labels, command, cwd, env, new_session=True):
        process = self.spawn(
            *labels, "--", *command, env=env, cwd=cwd,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=new_session,
        )
        self.addCleanup(self.reap_group, process)
        wait_for(lambda: os.path.exists(f"{self.client_log}.ready"))
        self.addCleanup(self.kill_client)
        return process

    def kill_client(self):
        try:
            os.kill(self.client_pid(), signal.SIGKILL)
        except (OSError, ValueError):
            pass

    @staticmethod
    def kill_quietly(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass

    @staticmethod
    def signal_burst(process, target, count=50, pause=0.01):
        for _ in range(count):
            if process.poll() is not None:
                return
            try:
                if target == "group":
                    os.killpg(process.pid, signal.SIGTERM)
                else:
                    process.send_signal(signal.SIGTERM)
            except ProcessLookupError:
                return
            time.sleep(pause)

    @staticmethod
    def is_gone(pid):
        try:
            return pathlib.Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
        except (OSError, IndexError):
            return True

    def clear_client_files(self):
        for suffix in ("", ".ready", ".signals", ".signal", ".pid"):
            pathlib.Path(f"{self.client_log}{suffix}").unlink(missing_ok=True)

    def assert_one_signal_and_prompt(self, process, started):
        code = process.wait(timeout=40)
        self.assertIn(code, (128 + signal.SIGTERM, -signal.SIGTERM))
        self.assertLess(time.monotonic() - started, 12)
        self.assertEqual(self.client_signals(), [str(int(signal.SIGTERM))])
        self.assertEqual(self.local_runs(), 0)

    def assert_burst_reaches_client_once(self, labels, command, cwd):
        for target in ("group", "pid"):
            with self.subTest(target=target):
                self.clear_client_files()
                self.local_log.unlink(missing_ok=True)
                process = self.start_running(labels, command, cwd, {"CLIENT_COUNT": "1"})
                started = time.monotonic()
                self.signal_burst(process, target)
                self.assert_one_signal_and_prompt(process, started)

    def assert_a_different_signal_is_still_forwarded(self, labels, command, cwd):
        self.clear_client_files()
        process = self.start_running(labels, command, cwd, {"CLIENT_COUNT": "1"})
        process.send_signal(signal.SIGTERM)
        wait_for(lambda: self.client_signals() == [str(int(signal.SIGTERM))])
        process.send_signal(signal.SIGHUP)
        wait_for(lambda: sorted(self.client_signals()) == sorted(str(int(number)) for number in (signal.SIGTERM, signal.SIGHUP)))
        process.wait(timeout=40)
        self.assertEqual(sorted(self.client_signals()), sorted(str(int(number)) for number in (signal.SIGTERM, signal.SIGHUP)))

    def assert_client_follows_a_killed_owner(self, labels, command, cwd, owner_of):
        self.clear_client_files()
        process = self.start_running(labels, command, cwd, {"CLIENT_WAIT": "1"})
        client = self.client_pid()
        owner = owner_of(process, client)
        os.kill(owner, signal.SIGKILL)
        wait_for(lambda: self.is_gone(client), seconds=12)
        self.assertEqual(pathlib.Path(f"{self.client_log}.signal").read_text(), str(int(signal.SIGTERM)))
        self.assertEqual(self.local_runs(), 0)

class RoutingTests(RemoteCase):
    def test_any_command_goes_to_the_client_once_with_its_exact_arguments_and_directory(self):
        awkward = ("go", "test", "-run", "A|B $HOME", "", "--", "--status-file", "*.go", "caf\u00e9")
        for command, labels, cwd in (
            (LINT, LABELS, self.service),
            (awkward, ("other", "never-listed", "test"), self.checkout),
            (("/bin/sh", "-c", "make 'a b' && true"), LABELS, self.service),
            (("env", "GOFLAGS=-mod=mod", "go", "test"), LABELS, self.service),
        ):
            with self.subTest(command=command):
                call = self.assert_routes(command=command, labels=labels, cwd=cwd)
                self.assertEqual(call["argv"][:2], ["vm-run", "--status-file"])
                self.assertEqual(call["argv"][3:], ["--", *command])
                self.assertEqual((call["cwd"], call["slot"], call["stdin"]), (str(cwd.resolve()), False, ""))
                self.assertFalse(pathlib.Path(call["argv"][2]).parent.exists())

    def test_the_exit_status_and_one_record_without_arguments_or_paths_come_back(self):
        done = self.run_listed(command=("go", "private-argument"), env={"CLIENT_EXIT": "3"})
        self.assertEqual((done.returncode, self.local_runs()), (3, 0), done.stderr)
        (record,) = self.records()
        self.assertEqual((record["step"], record["phase"], record["job"], record["exit_code"]), ("remote", "lint", "lint", 3))
        for private in ("private-argument", str(self.checkout), "one,two"):
            self.assertNotIn(private, json.dumps(record))

    def test_every_off_control_keeps_the_gate_here_without_a_probe(self):
        for kwargs in (
            {"env": {"AI_SETUP_LOCAL_GATE": None}},
            {"env": {"AI_SETUP_LOCAL_GATE": "ON"}},
            {"env": {"AI_SETUP_LOCAL_GATE": "off"}},
            {"env": {"AI_SETUP_CI_WORKERS": None}},
            {"env": {"AI_SETUP_CI_WORKERS": "  "}},
            {"env": {"CI": ""}},
            {"env": {"GITHUB_ACTIONS": "true"}},
            {"env": {"AI_SETUP_CI_PARENT": RUN_A, "AI_SETUP_CI_JOB_RUN": RUN_B}},
            {"env": {"AI_SETUP_LOCAL_GATE_SCHEDULE": "off"}},
            {"env": {"AI_SETUP_LOCAL_GATE_CPUS": "1"}},
            {"env": {"AI_SETUP_LOCAL_GATE_MEMORY": "1G"}},
            {"flags": ("--cpus", "1")},
            {"flags": ("--memory", "1M")},
            {"flags": ("--exclusive",)},
        ):
            with self.subTest(**kwargs):
                self.assert_stays(**kwargs)
        self.assertEqual(self.probes(), 0)

    def test_only_the_test_and_lint_phases_are_routed(self):
        for phase in ("test", "lint"):
            with self.subTest(phase=phase):
                self.assert_routes(labels=("demo", "job", phase))
        for phase in ("setup", "build", "package", "deploy", "other"):
            with self.subTest(phase=phase):
                self.assert_stays(labels=("demo", "job", phase))

    def test_a_heavy_gate_keeps_the_job_here(self):
        heavy = self.tmp / "heavy-gate.sh"
        heavy.write_text('#!/bin/sh\n"$@"\nexit $?\n')
        heavy.chmod(0o755)
        done = subprocess.run(
            [str(heavy), *self.gate_argv(self.tree, *LABELS, "--", *LINT)],
            env=self.env, cwd=self.service, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual((done.returncode, self.dispatches(), self.local_runs()), (0, [], 1), done.stderr)

    def test_only_a_directory_inside_a_checkout_is_routed(self):
        deep = self.service / "deep" / "er"
        deep.mkdir(parents=True)
        self.assertEqual(self.assert_routes(cwd=deep)["cwd"], str(deep.resolve()))
        (self.checkout / ".git").unlink()
        (self.checkout / ".git").mkdir()
        self.assert_routes(cwd=deep)
        self.inject('os.path.join(root, ".git")', 'os.path.join(root, ".absent-marker")', replace=True)
        self.assert_stays(cwd=deep)
        (self.checkout / ".absent-marker").mkdir()
        self.assert_routes(cwd=deep)

    def test_a_command_that_names_a_file_outside_the_checkout_runs_here(self):
        outside = self.toolchain / "go"
        (self.checkout / "tool").symlink_to(outside)
        for command in (
            (str(outside), "test"),
            ("../tool", "test"),
            ("go", "test", str(self.tmp)),
            ("go", "test", "../../elsewhere"),
            ("go", "test", f"{self.checkout}-sibling"),
        ):
            with self.subTest(command=command):
                self.assert_stays(command=command)
        inner = self.checkout / "run.sh"
        inner.write_text("#!/bin/sh\n")
        for command in (("../run.sh",), (str(inner), str(self.service)), ("go", "test", ".."), ("go", "vet", "/dev/null")):
            with self.subTest(command=command):
                self.assert_routes(command=command)

    def test_an_argument_that_leaves_the_checkout_by_any_spelling_runs_here(self):
        shared = self.tmp / "shared"
        shared.mkdir()
        (shared / "check.py").write_text("")
        (self.checkout / "src").mkdir()
        (self.checkout / "src" / "check.py").write_text("")
        (self.checkout / "escape").symlink_to(shared)
        (self.checkout / "check.py").symlink_to("../shared/check.py")
        (self.checkout / "alias").symlink_to("src")
        for path in (
            "./../shared/check.py", "src/../../shared/check.py", "./src/../../shared/check.py", "absent/../../shared/check.py",
            "src/../..", "./..", "./escape/check.py", "escape/check.py", "escape/../anything", "./check.py", "check.py",
        ):
            with self.subTest(path=path):
                self.assert_stays(command=("go", "vet", path), cwd=self.checkout)
        self.assertEqual(self.probes(), 0)
        for path in (
            "./...", ".", "./src/check.py", "src/../src/check.py", "./src/../ci/..", "alias/check.py", "absent/../src",
            "example.org/module/...", "a..b", "HEAD~1..HEAD",
        ):
            with self.subTest(path=path):
                self.assert_routes(command=("go", "vet", path), cwd=self.checkout)

    def test_a_path_attached_to_an_option_is_checked_like_any_other(self):
        shared = self.tmp / "shared"
        shared.mkdir()
        (self.tmp / "outside.toml").write_text("")
        (self.checkout / "escape").symlink_to(shared)
        (self.checkout / "linked.toml").symlink_to("../outside.toml")
        for part in (
            "--config=../outside.toml", "-config=../outside.toml", f"-coverprofile={self.tmp}/out", "--config=linked.toml",
            "--out=escape/new", "--out=./escape", "--root=..", "--config=tests/../../outside.toml", "--config=/../outside=toml",
        ):
            with self.subTest(part=part):
                self.assert_stays(command=("go", "test", part), cwd=self.checkout)
        self.assertEqual(self.probes(), 0)
        for part in (
            "-count=1", "--config=", "-v", "--", "--config=tests/test_ci.py", "--config=./new.toml", "--pkg=./...",
            f"-coverprofile={self.checkout}/cover.out", "-coverprofile=/dev/null", "--shell=/bin/sh", "-run=^Test[A-Z]=a b*$",
            "-ldflags=-X main.version=1", "--url=https://example.org/a", "--range=HEAD~1..HEAD", "name=../outside.toml",
        ):
            with self.subTest(part=part):
                call = self.assert_routes(command=("go", "test", part), cwd=self.checkout)
                self.assertEqual(call["argv"][-3:], ["go", "test", part])

    def test_a_path_that_reaches_the_checkout_from_outside_runs_here(self):
        (self.checkout / "src").mkdir()
        (self.checkout / "src" / "check.py").write_text("")
        (self.checkout / "alias").symlink_to("src")
        (self.tmp / "mirror").symlink_to(self.checkout)
        (self.tmp / "file.py").symlink_to(self.checkout / "src" / "check.py")
        with subprocess.Popen(["cat"], cwd=self.checkout, stdin=subprocess.PIPE) as holder:
            for path in (
                f"/proc/{holder.pid}/cwd/src/check.py", f"/proc/{holder.pid}/cwd", str(self.tmp / "mirror"),
                f"{self.tmp}/mirror/src/check.py", f"{self.tmp}/file.py", "../mirror/src/check.py", "src/../../mirror/new.py",
            ):
                for part in (path, f"--config={path}", f"-coverprofile={path}"):
                    with self.subTest(part=part):
                        self.assert_stays(command=("go", "vet", part), cwd=self.checkout)
        self.assertEqual(self.probes(), 0)
        for path in (
            "src/check.py", "alias/check.py", "alias/../src/check.py", str(self.checkout), f"{self.checkout}/src/check.py",
            f"{self.checkout}/alias/check.py", f"{self.checkout}/src/../new.py", f"{self.tmp}/absent/../{self.checkout.name}/src", "/dev/null",
        ):
            for part in (path, f"--config={path}"):
                with self.subTest(part=part):
                    call = self.assert_routes(command=("go", "vet", part), cwd=self.checkout)
                    self.assertEqual(call["argv"][-3:], ["go", "vet", part])
        self.write_program(self.checkout / "gate", 'printf x >>"$LOCAL_LOG"')
        self.assert_stays(command=(f"{self.tmp}/mirror/gate",), cwd=self.checkout)
        self.assert_routes(command=("./gate",), cwd=self.checkout)
        self.assert_routes(command=("go", "vet", "src/check.py"), cwd=self.tmp / "mirror")

    def assert_runs_the_local_program(self, command, **kwargs):
        self.local_log.unlink(missing_ok=True)
        done = self.run_listed(command=command, **kwargs)
        self.assertEqual((done.returncode, self.local_runs(), self.dispatches(), self.probes()), (42, 1, [], 0), done.stderr)

    def test_a_bare_command_found_outside_the_system_runs_here(self):
        body = 'printf x >>"$LOCAL_LOG"\nexit 42'
        self.assertIsNotNone(shutil.which("env", path=self.host_path))
        for name in ("temporary-gate", "go", "env"):
            with self.subTest(name):
                self.write_program(self.custom / name, body)
                self.assert_runs_the_local_program((name, "test"))

    def test_a_bare_command_reached_through_a_link_across_the_boundary_runs_here(self):
        real = self.write_program(self.tmp / "temporary-gate", 'printf x >>"$LOCAL_LOG"\nexit 42')
        (self.toolchain / "alias-out").symlink_to(real)
        self.assert_runs_the_local_program(("alias-out",))
        (self.toolchain / "alias-in").symlink_to(self.toolchain / "go")
        self.assert_routes(command=("alias-in",))
        (self.custom / "alias-custom").symlink_to(self.toolchain / "go")
        self.assert_stays(command=("alias-custom",))
        (self.custom / "go").symlink_to(self.toolchain / "go")
        self.assert_stays()

    def test_a_bare_command_uses_the_first_runnable_hit_on_the_path(self):
        system = f"{self.toolchain}{os.pathsep}{self.host_path}"
        tools = self.service / "tools"
        tools.mkdir()
        self.write_program(tools / "go", 'printf x >>"$LOCAL_LOG"\nexit 42')
        self.write_program(self.service / "go", 'printf x >>"$LOCAL_LOG"\nexit 42')
        for first in (str(tools), "tools", "./tools", "../ci/tools", "", ".", f"{self.toolchain}/../../checkout/ci/tools"):
            with self.subTest(first=first):
                self.assert_runs_the_local_program(("go",), env={"PATH": f"{first}{os.pathsep}{system}"})
        self.assert_routes(command=("./go",))
        (self.custom / "go").write_text("not executable\n")
        self.assert_routes()
        (self.custom / "go").unlink()
        (self.custom / "go").mkdir()
        self.assert_routes()
        self.assert_routes(env={"PATH": f"{self.tmp / 'absent'}{os.pathsep}{system}{os.pathsep}{tools}{os.pathsep}"})

    def test_a_bare_command_missing_here_is_not_sent_to_the_worker(self):
        for command, env in ((("absent-gate",), {}), (("",), {}), (("go",), {"PATH": str(self.tmp / "absent")}), (("go",), {"PATH": None})):
            with self.subTest(command=command, env=env):
                done = self.run_listed(command=command, env=env)
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual((self.dispatches(), self.probes()), ([], 0))

    def test_a_system_tool_that_others_can_change_runs_here(self):
        (self.toolchain / "go").chmod(0o777)
        self.assert_stays()
        (self.toolchain / "go").chmod(0o755)
        self.assert_routes()

    def test_a_real_system_tool_is_routed_with_the_shipped_roots(self):
        self.gate_path().write_text(self.gate_path().read_text().replace(f"{str(self.toolchain.parent) + os.sep!r}, ", ""))
        self.assertIn('SYSTEM_ROOTS = (*TOOLCHAIN_ROOTS, "/bin/", "/sbin/")', self.gate_path().read_text())
        self.assert_stays()
        found = pathlib.Path(shutil.which("env", path=self.host_path))
        self.assert_routes(command=("env", "true"))
        self.assert_routes(command=("env", "true"), env={"PATH": str(found.resolve().parent)})
        self.assert_routes(command=("env", "true"), env={"CC": str(found), "LD_LIBRARY_PATH": str(found.resolve().parent)})
        self.assert_routes(command=("env", "true"), env={"IN_NIX_SHELL": "pure", "CC": "env"})

    def test_only_system_places_count_as_system(self):
        loader = importlib.machinery.SourceFileLoader("local_gate_roots", str(self.gate_path()))
        gate = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(gate)
        for path in (
            "/nix/store/hash-go/bin/go", "/run/current-system/sw/bin/go", "/etc/profiles/per-user/someone/bin/go",
            "/usr/bin/go", "/usr/lib/go/bin/go", "/bin/go", "/sbin/go",
        ):
            self.assertTrue(gate.belongs_to_the_system(path), path)
        for path in ("/usr/local/bin/go", "/usr/local", "/tmp/go", "/home/someone/bin/go", "/opt/go/bin/go", "/nix/storefront/go", "/binary/go", "go"):
            self.assertFalse(gate.belongs_to_the_system(path), path)

    def test_a_file_on_standard_input_runs_here(self):
        with open(self.checkout / "tests" / "test_ci.py") as handle:
            self.assert_stays(stdin=handle)

    def test_piped_input_reaches_the_local_command(self):
        self.write_program(self.toolchain / "go", 'printf x >>"$LOCAL_LOG"\nexec cat')
        for name, pair in (("pipe", os.pipe), ("socket", lambda: [end.detach() for end in socket.socketpair()])):
            for text in ("first\nsecond\n", ""):
                with self.subTest(name, text=text):
                    self.local_log.unlink(missing_ok=True)
                    reader, writer = pair()
                    with open(reader, "rb") as source:
                        with open(writer, "wb") as sink:
                            sink.write(text.encode())
                        done = self.run_listed(stdin=source)
                    self.assertEqual((done.returncode, done.stdout, self.local_runs()), (0, text, 1), done.stderr)
                    self.assertEqual((self.dispatches(), self.probes()), ([], 0))
        self.assert_routes(stdin=subprocess.DEVNULL)
        primary, terminal = pty.openpty()
        with open(primary, "rb"), open(terminal, "rb") as screen:
            self.assert_routes(stdin=screen)

    def test_only_the_null_device_counts_as_no_input(self):
        self.write_program(self.toolchain / "go", 'printf x >>"$LOCAL_LOG"\nexec head -c 1')
        with open("/dev/zero", "rb") as zeros:
            done = self.run_listed(stdin=zeros)
        self.assertEqual((done.returncode, done.stdout, self.local_runs()), (0, "\0", 1), done.stderr)
        self.assertEqual((self.dispatches(), self.probes()), ([], 0))
        with open("/dev/null", "rb") as empty:
            self.assert_routes(stdin=empty)
        self.assert_routes(preexec_fn=lambda: os.close(0))

    def wrap_compilers(self):
        wrapper = self.toolchain.parent / "wrapper" / "bin"
        wrapper.mkdir(parents=True)
        for name in ("gcc", "g++", "pkg-config"):
            self.write_program(wrapper / name)
            (self.toolchain / name).symlink_to(wrapper / name)
        return {"CC": "gcc", "CXX": "g++", "PKG_CONFIG": "pkg-config"}

    def test_a_normal_nix_shell_is_routed(self):
        store = "/nix/store/00000000000000000000000000000000-example"
        compilers = self.wrap_compilers()
        shell = {
            "IN_NIX_SHELL": "impure", **compilers, "LD": "ld",
            "PKG_CONFIG_PATH": f"{store}/lib/pkgconfig:{store}-dev/lib/pkgconfig", "LD_LIBRARY_PATH": f"{store}/lib:{store}-dev/lib",
            "NIX_CFLAGS_COMPILE": f"-isystem {store}/include", "NIX_LDFLAGS": f"-L{store}/lib", "PYTHONPATH": f"{store}/lib/python3/site-packages",
            "GOCACHE": str(self.tmp / "gocache"), "GOMODCACHE": str(self.tmp / "mod"),
        }
        self.assert_routes(env=shell)
        self.assert_routes(env={name: str(self.toolchain / tool) for name, tool in compilers.items()})
        self.assert_routes(env={"LD_LIBRARY_PATH": "/run/current-system/sw/lib:/usr/lib"})

    def test_a_compiler_that_is_not_a_system_tool_runs_here(self):
        compilers = self.wrap_compilers()
        custom = self.write_program(self.custom / "custom-cc")
        (self.toolchain / "cc-out").symlink_to(custom)
        (self.custom / "cc-in").symlink_to(self.toolchain / "gcc")
        self.write_program(self.toolchain / "open-cc").chmod(0o777)
        for name in compilers:
            for value in (
                "custom-cc", "absent-cc", "cc-out", "cc-in", "open-cc", str(custom), str(self.toolchain / "cc-out"),
                str(self.custom / "cc-in"), str(self.toolchain / "open-cc"), str(self.toolchain / "absent-cc"),
                f"{self.toolchain}/../../path/custom-cc", "/usr/local/bin/clang", "/usr/bin/../local/bin/clang", "./gcc", "",
            ):
                with self.subTest(name=name, value=value):
                    self.assert_stays(env={"IN_NIX_SHELL": "impure", name: value})
        for name, value in compilers.items():
            self.assert_stays(env={name: value})
        self.write_program(self.custom / "gcc")
        self.assert_stays(env={"IN_NIX_SHELL": "impure", **compilers})
        (self.custom / "gcc").unlink()
        self.assert_routes(env={"IN_NIX_SHELL": "impure", **compilers})

    def test_a_library_path_that_is_not_a_system_place_runs_here(self):
        (self.toolchain / "lib-out").symlink_to(self.custom)
        for value in ("/usr/local/lib", "/usr/local", "/usr/lib:/usr/local/lib", "/usr/lib/../local/lib", str(self.toolchain / "lib-out")):
            for name in ("LD_LIBRARY_PATH", "PKG_CONFIG_PATH", "PYTHONPATH", "NODE_PATH"):
                with self.subTest(name=name, value=value):
                    self.assert_stays(env={"IN_NIX_SHELL": "impure", name: value})
        self.assert_routes(env={"LD_LIBRARY_PATH": f"/usr/lib:{self.toolchain}"})

    def test_an_empty_path_entry_that_means_the_working_directory_runs_here(self):
        system = "/nix/store/00000000000000000000000000000000-example/lib"
        entries = (f"{system}:", f":{system}", f"{system}::{system}", ":")
        for name in ("LD_LIBRARY_PATH", "PYTHONPATH"):
            for value in entries:
                with self.subTest(name=name, value=value):
                    self.assert_stays(env={"IN_NIX_SHELL": "impure", name: value})
        self.assertEqual(self.probes(), 0)
        for name in ("LD_LIBRARY_PATH", "PYTHONPATH", "PKG_CONFIG_PATH", "PKG_CONFIG_PATH_FOR_TARGET", "NODE_PATH"):
            with self.subTest(name=name):
                self.assert_routes(env={"IN_NIX_SHELL": "impure", name: ""})
                self.assert_routes(env={"IN_NIX_SHELL": "impure", name: f"{system}:{system}"})
        for name in ("PKG_CONFIG_PATH", "PKG_CONFIG_PATH_FOR_TARGET", "NODE_PATH"):
            for value in entries:
                with self.subTest(name=name, value=value):
                    self.assert_routes(env={"IN_NIX_SHELL": "impure", name: value})

    def test_a_semicolon_separates_library_paths_only(self):
        system = "/nix/store/00000000000000000000000000000000-example/lib"
        stays = (
            f"{system};", f";{system}", f"{system};;{system}", ";", f"{system};:{system}", f"{system}:;{system}",
            f"{system};{self.custom}", f"{system}:{system};{self.custom}", f"{system};{system};{self.custom}", f"{system};{self.custom}:{system}", f"{system};lib",
        )
        for value in stays:
            with self.subTest(value=value):
                self.assert_stays(env={"IN_NIX_SHELL": "impure", "LD_LIBRARY_PATH": value})
        self.assertEqual(self.probes(), 0)
        for value in (f"{system};{system}", f"{system};{system}:{system}"):
            with self.subTest(value=value):
                self.assert_routes(env={"IN_NIX_SHELL": "impure", "LD_LIBRARY_PATH": value})
        for name in ("PYTHONPATH", "PKG_CONFIG_PATH", "PKG_CONFIG_PATH_FOR_TARGET", "NODE_PATH"):
            with self.subTest(name=name):
                self.assert_routes(env={"IN_NIX_SHELL": "impure", name: f"{system};"})

    def test_an_explicit_override_runs_here(self):
        for name, value in (
            ("GOFLAGS", "-mod=mod"), ("GOWORK", "off"), ("GOTOOLCHAIN", "local"), ("CGO_ENABLED", "0"), ("CGO_LDFLAGS_ALLOW", "x"),
            ("NODE_OPTIONS", "--max-old-space-size=1"), ("CARGO_BUILD_JOBS", "1"), ("PYTEST_ADDOPTS", "-x"), ("CFLAGS", "-O0"),
            ("LD_BIND_NOW", "1"), ("PKG_CONFIG_ALLOW_SYSTEM_LIBS", "1"), ("LD_LIBRARY_PATH", "lib"),
            ("LD_LIBRARY_PATH", str(self.checkout)), ("LD_LIBRARY_PATH", "/nix/store/../../tmp"), ("CC", "ccache gcc"),
        ):
            with self.subTest(name=name, value=value):
                self.assert_stays(env={"IN_NIX_SHELL": "impure", name: value})
        self.assert_stays(env={"CC": "clang"})

    def test_a_client_that_does_not_answer_the_probe_exactly_is_never_given_a_command(self):
        for env in (
            {"CLIENT_CAPABILITY": ""},
            {"CLIENT_CAPABILITY": "vm-run-v1"},
            {"CLIENT_CAPABILITY": "vm-run-v2\n"},
            {"CLIENT_CAPABILITY": "vm-run-v1\nmore\n"},
            {"CLIENT_PROBE_EXIT": "2"},
        ):
            with self.subTest(env=env):
                self.assert_stays(env=env)
        self.assertEqual(self.probes(), 5)

    def test_an_older_client_is_never_given_a_command(self):
        self.client.write_text(
            f"#!{sys.executable}\nimport argparse, os\nparser = argparse.ArgumentParser()\n"
            "parser.add_argument('--root', required=True)\nparser.add_argument('--gate', required=True)\n"
            "parser.add_argument('--status-file')\nparser.parse_args()\nopen(os.environ['CLIENT_LOG'], 'w').write('{}\\n')\n"
        )
        self.assert_stays()

    def test_a_probe_that_hangs_is_bounded(self):
        self.inject("CAPABILITY_SECONDS = 10", "CAPABILITY_SECONDS = 1", replace=True)
        started = time.monotonic()
        self.assert_stays(env={"CLIENT_PROBE_SLOW": "25"})
        self.assertLess(time.monotonic() - started, 15)
        for pid in self.probing_pids():
            self.assertTrue(self.is_gone(pid))

    def test_a_cancel_during_the_probe_ends_it_and_runs_nothing(self):
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGQUIT):
            with self.subTest(number=number):
                pathlib.Path(f"{self.client_log}.probing").unlink(missing_ok=True)
                process = self.spawn(
                    *LABELS, "--", *LINT, env={"CLIENT_PROBE_SLOW": "25"}, cwd=self.service,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                )
                self.addCleanup(self.reap_group, process)
                pids = self.probing_pids()
                for pid in pids:
                    self.addCleanup(self.kill_quietly, pid)
                process.send_signal(number)
                self.assertEqual(process.wait(timeout=8), -number)
                wait_for(lambda: all(self.is_gone(pid) for pid in pids), seconds=5)
                self.assertEqual((self.dispatches(), self.local_runs(), self.records()), ([], 0, []))

    def test_a_cancel_while_the_probe_starts_ends_it_and_runs_nothing(self):
        self.inject("            child.append(probe)\n", "            os.kill(os.getpid(), signal.SIGTERM)\n            time.sleep(0.05)\n            child.append(probe)\n", replace=True)
        started = time.monotonic()
        done = self.run_listed(env={"CLIENT_PROBE_SLOW": "25"})
        self.assertEqual((done.returncode, self.dispatches(), self.local_runs()), (-signal.SIGTERM, [], 0), done.stderr)
        self.assertLess(time.monotonic() - started, 8)

    def test_a_helper_killed_during_the_probe_leaves_no_probe(self):
        process = self.spawn(
            *LABELS, "--", *LINT, env={"CLIENT_PROBE_SLOW": "25"}, cwd=self.service,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        self.addCleanup(self.reap_group, process)
        probe, helper = self.probing_pids()
        self.addCleanup(self.kill_quietly, helper)
        self.addCleanup(self.kill_quietly, probe)
        process.kill()
        process.wait(timeout=8)
        wait_for(lambda: self.is_gone(probe), seconds=5)

    def test_an_untrusted_or_absent_client_is_not_even_probed(self):
        for mode in (0o775, 0o757, 0o644):
            with self.subTest(mode=oct(mode)):
                self.client.chmod(mode)
                self.assert_stays()
        self.client.unlink()
        self.assert_stays()
        self.assertEqual(self.probes(), 0)

    def test_a_client_replaced_after_the_probe_is_not_used(self):
        self.assert_routes()
        self.inject(
            "        remote = remote_client(environ, phase, command)\n",
            "        import shutil\n        shutil.copy2(REMOTE_CLIENT, REMOTE_CLIENT + '.new')\n        os.replace(REMOTE_CLIENT + '.new', REMOTE_CLIENT)\n",
        )
        self.assert_stays()

    def test_a_client_edited_in_place_after_the_probe_is_not_used(self):
        original = self.client.read_text()
        helper = self.gate_path().read_text()
        for name, changed in (
            ("another program", f"#!{sys.executable}\nraise SystemExit(2)\n"),
            ("same size and times", original.replace("remote output", "edited output")),
        ):
            with self.subTest(name):
                self.client.write_text(original)
                self.gate_path().write_text(helper)
                self.assert_routes()
                before = self.client.stat()
                self.inject(
                    "        remote = remote_client(environ, phase, command)\n",
                    f"        with open(REMOTE_CLIENT, 'w') as stream:\n            stream.write({changed!r})\n"
                    f"        os.utime(REMOTE_CLIENT, ns=({before.st_atime_ns}, {before.st_mtime_ns}))\n",
                )
                self.assert_stays()
                after = self.client.stat()
                self.assertEqual((before.st_dev, before.st_ino, before.st_mtime_ns), (after.st_dev, after.st_ino, after.st_mtime_ns))
                self.assertEqual(before.st_size == after.st_size, name.startswith("same size"))

    def test_leftover_manifests_and_stage_variables_have_no_effect(self):
        source = self.gate_path().read_text()
        for name in ("/etc/ai-setup", "ci-gate", "ci-stage", "--gate", "--stage", "AI_SETUP_CI_STAGE"):
            self.assertNotIn(name, source)
        self.assertFalse((GATE.parent / "local-gate-stage").exists())
        self.assert_routes(env={"AI_SETUP_CI_STAGE_HELPER": "/nowhere", "AI_SETUP_CI_STAGE_ROOT": "/nowhere"})


class OnceOnlyTests(RemoteCase):
    def test_a_prestart_without_the_refusal_status_or_a_cancelled_receipt_never_runs_here(self):
        for env, accepted in REFUSAL_WITHOUT_AFFIRMATION:
            with self.subTest(env=env):
                self.client_log.unlink(missing_ok=True)
                self.local_log.unlink(missing_ok=True)
                done = self.run_gate(env=env)
                self.assertIn(done.returncode, accepted, done.stderr)
                self.assertEqual(self.local_runs(), 0, done.stderr)
                self.assertNotIn("running it here", done.stderr)

    def test_an_explicit_prestart_falls_back_to_one_local_run(self):
        done = self.run_gate(env={"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "69"})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((len(self.dispatches()), self.local_runs()), (1, 1))
        self.assertIn("running it here", done.stderr)
        self.assertEqual([(record["step"], record["exit_code"]) for record in self.records()], [("unit", 0)])

    def test_after_dispatch_no_result_is_ever_rerun(self):
        for env, expected in (
            ({"CLIENT_EXIT": "1"}, 1),
            ({"CLIENT_EXIT": "69"}, 69),
            ({"CLIENT_MARKER": "", "CLIENT_EXIT": "69"}, 69),
            ({"CLIENT_EXIT": "70"}, 70),
            ({"CLIENT_EXIT": "75"}, 75),
            ({"CLIENT_KILL": "1"}, -signal.SIGKILL),
            ({"CLIENT_MARKER": "", "CLIENT_EXIT": "0"}, 70),
            ({"CLIENT_MARKER": "", "CLIENT_EXIT": "2"}, 2),
            ({"CLIENT_MARKER": "prestart\nmore", "CLIENT_EXIT": "0"}, 70),
        ):
            with self.subTest(env=env):
                self.client_log.unlink(missing_ok=True)
                done = self.run_gate(env=env)
                self.assertEqual(done.returncode, expected, done.stderr)
                self.assertEqual((len(self.dispatches()), self.local_runs()), (1, 0))

    def test_a_refusal_status_returned_after_a_cancel_never_runs_here(self):
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            with self.subTest(number=number):
                for suffix in (".ready", ".signal"):
                    pathlib.Path(f"{self.client_log}{suffix}").unlink(missing_ok=True)
                process = self.spawn(
                    "ai-setup", "unit", "test", "--", *UNIT,
                    env={"CLIENT_WAIT": "1", "CLIENT_MARKER": "prestart\n", "CLIENT_STOP_EXIT": "69"},
                    cwd=self.checkout, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                )
                self.addCleanup(process.kill)
                wait_for(lambda: os.path.exists(f"{self.client_log}.ready"))
                process.send_signal(number)
                status = process.wait(timeout=40)
                with process.stderr:
                    stderr = process.stderr.read()
                self.assertIn(status, (128 + number, -number), stderr)
                self.assertEqual(self.local_runs(), 0, stderr)
                self.assertNotIn("running it here", stderr)

    def test_a_cancel_reaches_the_client_and_never_falls_back(self):
        for marker in ("dispatched\n", "prestart\n"):
            for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                with self.subTest(marker=marker, number=number):
                    for suffix in (".ready", ".signal"):
                        pathlib.Path(f"{self.client_log}{suffix}").unlink(missing_ok=True)
                    process = self.spawn(
                        "ai-setup", "unit", "test", "--", *UNIT,
                        env={"CLIENT_WAIT": "1", "CLIENT_MARKER": marker},
                        cwd=self.checkout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                    self.addCleanup(process.kill)
                    wait_for(lambda: os.path.exists(f"{self.client_log}.ready"))
                    process.send_signal(number)
                    status = process.wait(timeout=40)
                    self.assertIn(status, (128 + number, -number))
                    self.assertEqual(pathlib.Path(f"{self.client_log}.signal").read_text(), str(int(number)))
                    self.assertEqual(self.local_runs(), 0)


class DeliveryTests(RemoteCase):
    def test_the_sender_record_is_one_unreserved_remote_step(self):
        done = self.run_gate(env={"CLIENT_EXIT": "3"})
        self.assertEqual(done.returncode, 3, done.stderr)
        (record,) = self.records()
        self.assertEqual(
            (record["project"], record["job"], record["step"], record["phase"], record["exit_code"]),
            ("ai-setup", "unit", "remote", "test", 3),
        )
        spool = b"".join(path.read_bytes() for path in self.store.glob("*.json"))
        self.assertNotIn(str(self.checkout).encode(), spool)
        self.assertNotIn(b"one,two", spool)

    def test_a_spool_that_cannot_take_the_record_keeps_the_status(self):
        self.store.write_text("not a directory")
        done = self.run_gate(env={"CLIENT_EXIT": "3"})
        self.assertEqual(done.returncode, 3, done.stderr)
        self.assertIn("could not be saved", done.stderr)
        self.assertEqual((len(self.dispatches()), self.local_runs()), (1, 0))

    def test_an_ambiguous_result_is_recorded_once(self):
        done = self.run_gate(env={"CLIENT_MARKER": "", "CLIENT_EXIT": "0"})
        self.assertEqual(done.returncode, 70, done.stderr)
        (record,) = self.records()
        self.assertEqual(record["step"], "remote")
        self.assertEqual(stat.S_IMODE((self.store / f"{record['run_id']}.json").stat().st_mode), 0o600)

    def test_a_result_without_a_receipt_is_recorded_as_the_effective_outcome(self):
        done = self.run_listed(env={"CLIENT_MARKER": "", "CLIENT_EXIT": "0"})
        self.assertEqual((done.returncode, self.local_runs(), len(self.dispatches())), (70, 0, 1), done.stderr)
        (record,) = self.records()
        self.assertEqual((record["step"], record["exit_code"]), ("remote", 70))
        self.assertNotIn(str(self.checkout), json.dumps(record))

    def test_a_dispatched_exit_is_recorded_as_it_was(self):
        for code in ("0", "7"):
            for path in self.store.glob("*.json"):
                path.unlink()
            done = self.run_listed(env={"CLIENT_EXIT": code})
            self.assertEqual((done.returncode, self.local_runs()), (int(code), 0), done.stderr)
            (record,) = self.records()
            self.assertEqual((record["step"], record["exit_code"]), ("remote", int(code)))

    def test_a_prestart_fallback_leaves_exactly_the_local_record(self):
        done = self.run_listed(env={"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "69"})
        self.assertEqual((done.returncode, self.local_runs()), (0, 1), done.stderr)
        (record,) = self.records()
        self.assertEqual((record["step"], record["exit_code"]), ("lint", 0))

    def refused_before_dispatch_env(self):
        return {"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "69"}

    def test_a_term_after_the_first_freeze_of_a_refused_prestart_is_one_cancelled_record(self):
        done = self.run_listed(env=self.refused_before_dispatch_env())
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, 1, 1), done.stderr)
        self.assertIn("running it here", done.stderr)
        for path in self.store.glob("*.json"):
            path.unlink()
        self.client_log.unlink(missing_ok=True)
        self.local_log.unlink(missing_ok=True)
        self.term_pending_after_the_first_freeze(0)
        done = self.run_listed(env=self.refused_before_dispatch_env())
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (-signal.SIGTERM, 1, 0), done.stderr)
        self.assertNotIn("running it here", done.stderr)
        records = self.records()
        self.assertEqual(len(records), 1, done.stderr)
        self.assertEqual(
            (records[0]["step"], records[0]["outcome"], records[0]["cancel_signal"], records[0]["signal"], records[0]["exit_code"]),
            ("remote", "cancelled", signal.SIGTERM, signal.SIGTERM, None),
        )
        self.assertEqual(list(self.store.glob(".*.publish")), [])

    def test_a_term_at_the_fallback_handoff_never_starts_the_local_run(self):
        self.term_pending_at_the_fallback_handoff(0)
        done = self.run_listed(env=self.refused_before_dispatch_env())
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (-signal.SIGTERM, 1, 0), done.stderr)
        self.assertEqual(list(self.store.glob(".*.publish")), [])

    def test_a_failure_after_the_client_started_never_runs_it_here(self):
        self.fail_after_the_spawn()
        done = self.run_listed(env={"CLIENT_WAIT": "1"})
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (70, 1, 0), done.stderr)
        self.assertNotIn("running it here", done.stderr)
        self.assertIn("not running it again", done.stderr)
        self.assert_client_stopped_once()

    def test_a_failure_to_start_the_scheduler_runs_it_here_once_unless_a_signal_arrived(self):
        self.inject(SPAWN_FAILURE, SPAWN_FAILS_HERE, replace=True)
        done = self.run_listed()
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, 0, 1), done.stderr)
        self.local_log.unlink(missing_ok=True)
        self.inject(SIGNAL_AFTER_HANDLERS, KILL_SELF)
        done = self.run_listed()
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (-signal.SIGTERM, 0, 0), done.stderr)

    def test_a_client_the_scheduler_cannot_start_is_never_replaced_by_a_local_run(self):
        original = self.gate_path().read_text()
        for change, code in (("os.chmod(client, 0o644)", 126), ("os.unlink(client)", 127)):
            with self.subTest(change=change):
                self.gate_path().write_text(original)
                self.client.chmod(0o755)
                self.inject("        unsupervised = False\n", f"        {change}\n")
                before = len(self.records())
                done = self.run_listed()
                self.assertEqual((done.returncode, self.dispatches(), self.local_runs()), (code, [], 0), done.stderr)
                self.assertNotIn("running it here", done.stderr)
                self.assertEqual(len(self.records()), before + 1)
                self.assertIn(("remote", code), [(record["step"], record["exit_code"]) for record in self.records()])

    def test_a_status_code_without_a_prestart_receipt_never_falls_back(self):
        for marker in ("", "other\n"):
            with self.subTest(marker=marker):
                self.client_log.unlink(missing_ok=True)
                done = self.run_listed(env={"CLIENT_MARKER": marker, "CLIENT_EXIT": "69"})
                self.assertEqual((done.returncode, self.local_runs()), (69, 0), done.stderr)

    def cancel_with(self, deliver):
        process = self.spawn(
            "demo", "lint", "lint", "--", *LINT,
            env={"CLIENT_COUNT": "1"}, cwd=self.service, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(process.kill)
        wait_for(lambda: os.path.exists(f"{self.client_log}.ready"))
        deliver(process)
        code = process.wait(timeout=40)
        received = pathlib.Path(f"{self.client_log}.signals").read_text().split()
        return code, received

    def test_repeated_term_reaches_the_client_once_and_still_cancels(self):
        def thrice(process):
            for _ in range(3):
                process.send_signal(signal.SIGTERM)
                time.sleep(0.05)

        code, received = self.cancel_with(thrice)
        self.assertIn(code, (128 + signal.SIGTERM, -signal.SIGTERM))
        self.assertEqual(received, [str(int(signal.SIGTERM))])
        self.assertEqual(self.local_runs(), 0)

    @staticmethod
    def reap_tree(process, group):
        try:
            if group:
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except (ProcessLookupError, PermissionError):
            pass
        process.wait(timeout=20)

    @staticmethod
    def scheduler_of(process):
        found = []

        def scheduler():
            try:
                for pid in pathlib.Path(f"/proc/{process.pid}/task/{process.pid}/children").read_text().split():
                    if b"--step" in pathlib.Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0"):
                        found.append(int(pid))
            except OSError:
                pass
            return found

        wait_for(scheduler)
        return found[0]

    @staticmethod
    def send_term(process, target):
        try:
            if target == "group":
                os.killpg(process.pid, signal.SIGTERM)
            else:
                process.send_signal(signal.SIGTERM)
        except ProcessLookupError:
            pass

    def test_repeated_term_still_publishes_one_cancelled_record(self):
        for target in ("group", "pid"):
            with self.subTest(target=target):
                for suffix in (".ready", ".signals"):
                    pathlib.Path(f"{self.client_log}{suffix}").unlink(missing_ok=True)
                self.local_log.unlink(missing_ok=True)
                self.client_log.unlink(missing_ok=True)
                before = len(self.records())
                process = self.spawn(
                    "demo", "lint", "lint", "--", *LINT,
                    env={"CLIENT_WAIT": "1"}, cwd=self.service, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=target == "group",
                )
                self.addCleanup(self.reap_tree, process, target == "group")
                wait_for(lambda: os.path.exists(f"{self.client_log}.ready"))
                scheduler = self.scheduler_of(process)
                self.send_term(process, target)
                deadline = time.monotonic() + 20
                while os.path.exists(f"/proc/{scheduler}") and process.poll() is None:
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.001)
                for _ in range(TERM_BURST):
                    if process.poll() is not None:
                        break
                    self.send_term(process, target)
                    time.sleep(TERM_BURST_PAUSE)
                code = process.wait(timeout=40)
                self.assertIn(code, (128 + signal.SIGTERM, -signal.SIGTERM))
                self.assertEqual(self.local_runs(), 0)
                self.assertEqual(len(self.dispatches()), 1)
                new = self.records()[before:]
                self.assertEqual(len(new), 1, new)
                self.assertEqual(
                    (new[0]["outcome"], new[0]["cancel_signal"], new[0]["signal"], new[0]["exit_code"]),
                    ("cancelled", signal.SIGTERM, signal.SIGTERM, None),
                )

    def test_a_term_then_a_genuine_kill_records_the_effective_signal(self):
        self.clear_client_files()
        process = self.start_running(("demo", "lint", "lint"), LINT, self.service, {"CLIENT_COUNT": "1"})
        process.send_signal(signal.SIGTERM)
        wait_for(lambda: self.client_signals() == [str(int(signal.SIGTERM))])
        os.kill(self.client_pid(), signal.SIGKILL)
        code = process.wait(timeout=40)
        self.assertIn(code, (128 + signal.SIGKILL, -signal.SIGKILL))
        (record,) = self.records()
        self.assertEqual(
            (record["outcome"], record["cancel_signal"], record["signal"], record["exit_code"]),
            ("cancelled", signal.SIGTERM, signal.SIGKILL, None),
        )
        self.assertEqual(self.local_runs(), 0)

    def test_a_burst_of_term_reaches_the_client_once_without_escalation(self):
        self.assert_burst_reaches_client_once(("demo", "lint", "lint"), LINT, self.service)
        for record in self.records():
            self.assertEqual((record["cancel_signal"], record["signal"]), (signal.SIGTERM, signal.SIGTERM))

    def test_a_different_signal_after_term_is_still_forwarded_once(self):
        self.assert_a_different_signal_is_still_forwarded(("demo", "lint", "lint"), LINT, self.service)

    def test_killing_the_router_does_not_orphan_the_client(self):
        self.assert_client_follows_a_killed_owner(
            ("demo", "lint", "lint"), LINT, self.service, lambda process, client: process.pid
        )

    def traced_run(self, syscall, delay, env=None, moment="exit"):
        pid_file = self.tmp / "router-pid"
        launcher = "import os, pathlib, sys; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); os.execv(sys.argv[2], sys.argv[2:])"
        process = subprocess.Popen(
            [
                "strace", "-o", str(self.tmp / "trace"), "-e", f"trace={syscall}", "-e", f"inject={syscall}:delay_{moment}={delay}",
                sys.executable, "-I", "-c", launcher, str(pid_file),
                *self.gate_argv(self.tree, "demo", "lint", "lint", "--", *LINT),
            ],
            env=dict(self.env, **(env or {})), cwd=self.service, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, start_new_session=True,
        )
        self.addCleanup(self.reap_tree, process, True)
        return process, pid_file

    def finish_traced(self, process, pid_file):
        os.kill(int(pid_file.read_text()), signal.SIGTERM)
        _, stderr = process.communicate(timeout=30)
        self.assertIn(process.returncode, (128 + signal.SIGTERM, -signal.SIGTERM), stderr)
        self.assertEqual((len(self.dispatches()), self.local_runs()), (1, 0))
        self.assertNotIn("running it here", stderr)
        (record,) = self.records()
        self.assertEqual(
            (record["outcome"], record["cancel_signal"], record["signal"], record["exit_code"]),
            ("cancelled", signal.SIGTERM, signal.SIGTERM, None),
        )

    @unittest.skipUnless(shutil.which("strace"), "needs strace to hold the publication open")
    def test_term_while_the_record_is_being_published_publishes_one_cancelled_record(self):
        process, pid_file = self.traced_run("fsync", "1500ms")
        wait_for(lambda: any(self.store.glob(".*.publish")), seconds=20)
        time.sleep(0.1)
        self.finish_traced(process, pid_file)
        self.assertEqual(list(self.store.glob(".*.publish")), [])

    @unittest.skipUnless(shutil.which("strace"), "needs strace to hold the publication open")
    def test_term_during_the_publication_of_an_invalid_prestart_outcome_is_a_cancellation_not_a_fallback(self):
        for code in ("7", "0"):
            with self.subTest(exit=code):
                self.client_log.unlink(missing_ok=True)
                for path in self.store.glob("*.json"):
                    path.unlink()
                process, pid_file = self.traced_run("fsync", "1500ms", env={"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": code})
                wait_for(lambda: any(self.store.glob(".*.publish")), seconds=20)
                time.sleep(0.1)
                self.finish_traced(process, pid_file)
                self.assertEqual(list(self.store.glob(".*.publish")), [])

    @staticmethod
    def wait_held(pid_file, hold=0.3):
        def stopped():
            try:
                return pathlib.Path(f"/proc/{pid_file.read_text()}/stat").read_text().rsplit(")", 1)[1].split()[0] == "t"
            except (OSError, IndexError):
                return False

        def held():
            if not stopped():
                return False
            time.sleep(hold)
            return stopped()

        wait_for(held, seconds=20)

    def finish_committed(self, process, pid_file):
        os.kill(int(pid_file.read_text()), signal.SIGTERM)
        _, stderr = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 0, stderr)
        self.assertEqual((len(self.dispatches()), self.local_runs()), (1, 0))
        (record,) = self.records()
        self.assertEqual(
            (record["outcome"], record["exit_code"], record["signal"], record["cancel_signal"]),
            ("success", 0, None, None),
        )
        self.assertEqual(list(self.store.glob(".*.publish")), [])

    @unittest.skipUnless(shutil.which("strace"), "needs strace to hold the rename open")
    def test_term_just_before_the_rename_syscall_commits_success_for_record_and_exit(self):
        process, pid_file = self.traced_run("rename,renameat,renameat2", "1500ms", moment="enter")
        wait_for(lambda: any(self.store.glob(".*.publish")), seconds=20)
        self.wait_held(pid_file)
        self.finish_committed(process, pid_file)

    @unittest.skipUnless(shutil.which("strace"), "needs strace to hold the rename open")
    def test_term_just_after_the_rename_syscall_commits_success_for_record_and_exit(self):
        process, pid_file = self.traced_run("rename,renameat,renameat2", "1500ms", moment="exit")
        wait_for(lambda: any(self.store.glob("*.json")), seconds=20)
        self.finish_committed(process, pid_file)

    @unittest.skipUnless(shutil.which("strace"), "needs strace to hold the rename open")
    def test_a_late_term_after_a_committed_outcome_never_changes_record_or_exit(self):
        cases = {
            "failure": ({"CLIENT_EXIT": "7"}, 7, "failure", None),
            "hup": ({"CLIENT_SELF_SIGNAL": str(int(signal.SIGHUP))}, -signal.SIGHUP, "cancelled", signal.SIGHUP),
            "kill": ({"CLIENT_KILL": "1"}, -signal.SIGKILL, None, None),
        }
        for name, (env, code, outcome, cancel) in cases.items():
            with self.subTest(name):
                self.client_log.unlink(missing_ok=True)
                for path in self.store.glob("*.json"):
                    path.unlink()
                results = []
                for late in (False, True):
                    for path in self.store.glob("*.json"):
                        path.unlink()
                    process, pid_file = self.traced_run("rename,renameat,renameat2", "1500ms", env=env, moment="exit")
                    wait_for(lambda: any(self.store.glob("*.json")), seconds=20)
                    self.wait_held(pid_file)
                    if late:
                        os.kill(int(pid_file.read_text()), signal.SIGTERM)
                    _, stderr = process.communicate(timeout=30)
                    (record,) = self.records()
                    results.append((
                        process.returncode, record["outcome"], record["signal"], record["cancel_signal"], record["exit_code"],
                        self.local_runs(),
                    ))
                self.assertEqual(results[0], results[1])
                self.assertIn(results[1][0], (code, 128 - code if code < 0 else code))
                if outcome:
                    self.assertEqual(results[1][1], outcome)
                self.assertNotEqual(results[1][0], -signal.SIGTERM)
                self.assertEqual(results[1][5], 0)

    @unittest.skipUnless(shutil.which("strace"), "needs strace to hold the cleanup open")
    def test_term_while_a_refused_start_is_cleaned_up_publishes_one_cancelled_record(self):
        process, pid_file = self.traced_run("unlinkat", "1000ms", env={"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "69"})
        wait_for(lambda: bool(self.dispatches()), seconds=20)
        marker = pathlib.Path(self.dispatches()[0]["argv"][2])
        wait_for(lambda: not marker.exists(), seconds=20)
        self.finish_traced(process, pid_file)

    def test_a_refused_start_with_no_signal_still_runs_here_once_with_one_record(self):
        done = self.run_listed(env={"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "69"})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((len(self.dispatches()), self.local_runs()), (1, 1))
        self.assertIn("running it here", done.stderr)
        (record,) = self.records()
        self.assertEqual((record["step"], record["outcome"]), ("lint", "success"))

    def test_a_different_signal_after_term_is_still_forwarded(self):
        def escalate(process):
            process.send_signal(signal.SIGTERM)
            time.sleep(0.3)
            process.send_signal(signal.SIGHUP)

        code, received = self.cancel_with(escalate)
        self.assertIn(code, (128 + signal.SIGTERM, -signal.SIGTERM))
        self.assertEqual(sorted(set(received)), sorted([str(int(signal.SIGTERM)), str(int(signal.SIGHUP))]))
        self.assertEqual(received.count(str(int(signal.SIGTERM))), 1)
        self.assertEqual(received.count(str(int(signal.SIGHUP))), 1)

    def test_a_prestart_receipt_with_any_other_status_publishes_the_remote_record(self):
        for code, expected in (("0", 70), ("1", 1), ("7", 7)):
            with self.subTest(code=code):
                self.client_log.unlink(missing_ok=True)
                self.local_log.unlink(missing_ok=True)
                for path in self.store.glob("*.json"):
                    path.unlink()
                done = self.run_listed(env={"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": code})
                self.assertEqual((done.returncode, self.local_runs()), (expected, 0), done.stderr)
                (record,) = self.records()
                self.assertEqual((record["step"], record["outcome"], record["exit_code"]), ("remote", "failure", expected))

    def test_a_zero_without_a_dispatched_receipt_publishes_a_failure_record(self):
        for marker in ("", "other\n", "prestart\n"):
            with self.subTest(marker=marker):
                self.client_log.unlink(missing_ok=True)
                self.local_log.unlink(missing_ok=True)
                for path in self.store.glob("*.json"):
                    path.unlink()
                done = self.run_listed(env={"CLIENT_MARKER": marker, "CLIENT_EXIT": "0"})
                self.assertEqual((done.returncode, self.local_runs()), (70, 0), done.stderr)
                (record,) = self.records()
                self.assertEqual((record["outcome"], record["exit_code"], record["signal"]), ("failure", 70, None))

    def test_a_term_before_the_scheduler_has_started_the_client_still_cancels_once(self):
        for round_number in range(3):
            with self.subTest(round=round_number):
                for suffix in (".ready", ".signals"):
                    pathlib.Path(f"{self.client_log}{suffix}").unlink(missing_ok=True)
                self.local_log.unlink(missing_ok=True)
                self.client_log.unlink(missing_ok=True)
                for path in self.store.glob("*.json"):
                    path.unlink()
                process = self.spawn(
                    "demo", "lint", "lint", "--", *LINT,
                    env={"CLIENT_COUNT": "1"}, cwd=self.service, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                self.addCleanup(self.reap_tree, process, False)
                scheduler = self.scheduler_of(process)

                def handling():
                    try:
                        status = pathlib.Path(f"/proc/{scheduler}/status").read_text()
                        command = pathlib.Path(f"/proc/{scheduler}/cmdline").read_bytes()
                    except OSError:
                        return True
                    caught = next(int(line.split()[1], 16) for line in status.splitlines() if line.startswith("SigCgt:"))
                    return b"run" in command.split(b"\0") and bool(caught >> (signal.SIGTERM - 1) & 1)

                wait_for(handling, seconds=20)
                os.kill(scheduler, signal.SIGSTOP)
                try:
                    process.send_signal(signal.SIGTERM)
                    time.sleep(0.3)
                finally:
                    os.kill(scheduler, signal.SIGCONT)
                code = process.wait(timeout=40)
                self.assertIn(code, (128 + signal.SIGTERM, -signal.SIGTERM))
                self.assertEqual(self.local_runs(), 0)
                signals = pathlib.Path(f"{self.client_log}.signals")
                received = signals.read_text().split() if signals.exists() else []
                self.assertLessEqual(received, [str(int(signal.SIGTERM))])
                self.assertLessEqual(len(self.dispatches()), 1)
                (record,) = self.records()
                self.assertEqual((record["outcome"], record["cancel_signal"], record["exit_code"]), ("cancelled", signal.SIGTERM, None))

    def test_a_failure_alone_stops_the_client_with_one_term(self):
        self.log_term_deliveries()
        self.fail_after_the_spawn()
        done = self.run_listed(env={"CLIENT_WAIT": "1"})
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (70, 1, 0), done.stderr)
        self.assertEqual(self.term_deliveries(), 1, done.stderr)
        self.assert_client_stopped_once()

    def test_a_genuine_kill_of_the_client_stays_a_kill(self):
        done = self.run_listed(env={"CLIENT_KILL": "1"})
        self.assertIn(done.returncode, (128 + signal.SIGKILL, -signal.SIGKILL), done.stderr)
        self.assertEqual(self.local_runs(), 0)

    def test_a_heavy_gate_keeps_the_job_here(self):
        heavy = self.tmp / "heavy-gate.sh"
        heavy.write_text('#!/bin/sh\n"$@"\nexit $?\n')
        heavy.chmod(0o755)
        done = subprocess.run(
            [str(heavy), *self.gate_argv(self.tree, "demo", "lint", "lint", "--", *LINT)],
            env=self.env, cwd=self.service, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual((done.returncode, self.dispatches(), self.local_runs()), (0, [], 1), done.stderr)

    def test_a_term_followed_by_a_supervision_failure_is_delivered_once(self):
        self.log_term_deliveries()
        self.inject(WAIT_FOR_CLIENT, TERM_THEN_FAILURE, replace=True)
        done = self.run_listed(env={"CLIENT_COUNT": "1"})
        self.assertIn(done.returncode, (143, -signal.SIGTERM, 241), done.stderr)
        self.assertEqual((len(self.dispatches()), self.local_runs()), (1, 0), done.stderr)
        self.assertEqual(self.term_deliveries(), 1, done.stderr)
        self.assertEqual(pathlib.Path(f"{self.client_log}.signals").read_text(), f"{int(signal.SIGTERM)}\n")

    def test_a_scheduler_record_completed_before_a_supervision_failure_is_published_once_as_failure(self):
        self.inject(WAIT_FOR_CLIENT, COMPLETED_THEN_FAILURE, replace=True)
        done = self.run_listed()
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (70, 1, 0), done.stderr)
        self.assertNotIn("running it here", done.stderr)
        self.assertIn("not running it again", done.stderr)
        (record,) = self.records()
        self.assertEqual((record["step"], record["outcome"], record["exit_code"]), ("remote", "failure", 70))
        self.assertEqual(list(self.store.glob(".*.publish")), [])

    def test_a_term_followed_by_a_supervision_failure_is_delivered_once_with_one_cancelled_record(self):
        self.log_term_deliveries()
        self.inject(WAIT_FOR_CLIENT, TERM_THEN_FAILURE, replace=True)
        done = self.run_listed(env={"CLIENT_COUNT": "1"})
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (-signal.SIGTERM, 1, 0), done.stderr)
        self.assertEqual(self.term_deliveries(), 1, done.stderr)
        self.assertEqual(pathlib.Path(f"{self.client_log}.signals").read_text(), f"{int(signal.SIGTERM)}\n")
        (record,) = self.records()
        self.assertEqual((record["step"], record["outcome"], record["cancel_signal"]), ("remote", "cancelled", signal.SIGTERM))


OWNER_SCRIPT = textwrap.dedent(
    """
    import importlib.machinery, importlib.util, json, os, signal, subprocess, sys, time
    gate, mode, client, base = sys.argv[1:5]
    loader = importlib.machinery.SourceFileLoader("local_gate_owner", gate)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    if mode == "consuming":
        signal.signal(signal.SIGTERM, lambda number, frame: os._exit(7))
        process = subprocess.Popen([sys.executable, "-c", "pass"], preexec_fn=module.die_with_parent(-1))
        print(process.wait())
    elif mode == "held":
        real = module.die_with_parent
        def held(parent, own_group=False):
            inner = real(parent, own_group)
            def prepare():
                open(base + ".held", "w").write(str(os.getpid()))
                while not os.path.exists(base + ".go"):
                    time.sleep(0.02)
                inner()
            return prepare
        module.die_with_parent = held
        module.supervise_remote([client, "--status-file", base + ".status"], dict(os.environ))
    elif mode == "py310":
        real = subprocess.Popen
        seen = []
        class Legacy(real):
            def __init__(self, *args, **kwargs):
                if "process_group" in kwargs:
                    raise TypeError("Popen.__init__() got an unexpected keyword argument 'process_group'")
                super().__init__(*args, **kwargs)
                seen.append((self.pid, os.getpgid(self.pid)))
        module.subprocess.Popen = Legacy
        status, received, previous = module.supervise_remote([client, "--status-file", base + ".status"], dict(os.environ))
        print(json.dumps({"status": status, "pid": seen[0][0], "pgid": seen[0][1], "own": os.getpgrp()}))
    """
)

class TrustedWalkTests(RemoteCase):
    def setUp(self):
        super().setUp()
        loader = importlib.machinery.SourceFileLoader("local_gate_walk", str(self.gate_path()))
        self.module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(self.module)
        self.walk = self.tmp / "walk"
        for name in ("real", "near", "far", "mid"):
            (self.walk / name).mkdir(parents=True)
        self.target = self.walk / "real" / "tool"
        self.target.write_text("x\n")
        self.target.chmod(0o755)
        (self.walk / "mid" / "inner").symlink_to(self.target)
        (self.walk / "far" / "outer").symlink_to("../mid/inner")
        self.named = self.walk / "near" / "entry"
        self.named.symlink_to(os.path.join("..", "far", "outer"))

    def foreign(self, link):
        real = os.lstat

        def lstat(path, *args, **kwargs):
            result = real(path, *args, **kwargs)
            if os.fspath(path) == str(link):
                fields = list(result)
                fields[4] = os.geteuid() + 4242
                return os.stat_result(fields)
            return result

        return mock.patch.object(os, "lstat", lstat)

    def assert_trusted(self, expected=True):
        self.assertEqual(self.module.trusted(str(self.named)), str(self.target.resolve()) if expected else None)

    def test_a_chain_of_owned_hops_in_closed_directories_is_trusted(self):
        self.assert_trusted()

    def test_a_foreign_owned_symlink_in_any_hop_is_not_trusted(self):
        for link in (self.named, self.walk / "far" / "outer", self.walk / "mid" / "inner"):
            with self.subTest(link=link.name), self.foreign(link):
                self.assert_trusted(expected=False)

    def test_a_writable_directory_reached_only_through_a_hop_is_not_trusted(self):
        for directory in (self.walk / "far", self.walk / "mid"):
            for mode in (0o777, 0o775, 0o757):
                with self.subTest(directory=directory.name, mode=oct(mode)):
                    directory.chmod(mode)
                    self.addCleanup(directory.chmod, 0o755)
                    self.assert_trusted(expected=False)
                    directory.chmod(0o755)
        self.assert_trusted()

    def test_absolute_and_dotdot_targets_are_walked_hop_by_hop(self):
        (self.walk / "far" / "outer").unlink()
        (self.walk / "far" / "outer").symlink_to(self.walk / "far" / ".." / "mid" / "inner")
        self.assert_trusted()
        with self.foreign(self.walk / "mid" / "inner"):
            self.assert_trusted(expected=False)
        self.walk.joinpath("mid").chmod(0o777)
        self.addCleanup(self.walk.joinpath("mid").chmod, 0o755)
        self.assert_trusted(expected=False)

    def test_loops_missing_hops_and_missing_directories_fail_closed(self):
        (self.walk / "far" / "outer").unlink()
        (self.walk / "far" / "outer").symlink_to("../mid/missing")
        self.assert_trusted(expected=False)
        (self.walk / "mid" / "again").symlink_to("../far/outer")
        (self.walk / "far" / "outer").unlink()
        (self.walk / "far" / "outer").symlink_to("../mid/again")
        self.assert_trusted(expected=False)
        (self.walk / "far" / "outer").unlink()
        (self.walk / "far" / "outer").symlink_to("../absent/inner")
        self.assert_trusted(expected=False)

    def test_a_long_but_finite_chain_within_the_bound_is_trusted_and_beyond_it_is_not(self):
        previous = self.target
        for index in range(self.module.MAX_LINK_HOPS - 3):
            link = self.walk / "mid" / f"hop{index}"
            link.symlink_to(previous)
            previous = link
        self.named.unlink()
        self.named.symlink_to(previous)
        self.assertEqual(self.module.trusted(str(self.named)), str(self.target.resolve()))
        extra = self.walk / "mid" / "hop-extra"
        extra.symlink_to(previous)
        for index in range(5):
            link = self.walk / "mid" / f"more{index}"
            link.symlink_to(extra if index == 0 else self.walk / "mid" / f"more{index - 1}")
        self.named.unlink()
        self.named.symlink_to(self.walk / "mid" / "more4")
        self.assertIsNone(self.module.trusted(str(self.named)))

class HandoffBoundaryTests(RemoteCase):
    def owner(self, mode, env=None, wait=True):
        merged = dict(self.env)
        merged.update(env or {})
        args = [sys.executable, "-I", "-c", OWNER_SCRIPT, str(self.gate_path()), mode, str(self.client), str(self.tmp / "owner")]
        if not wait:
            return subprocess.Popen(args, env=merged, cwd=self.checkout, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return subprocess.run(args, env=merged, cwd=self.checkout, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def test_a_consuming_forward_handler_is_replaced_by_the_default_before_the_parent_check(self):
        done = self.owner("consuming")
        self.assertEqual((done.returncode, done.stdout.strip()), (0, str(-signal.SIGTERM)), done.stderr)

    def test_an_owner_killed_while_the_child_is_between_fork_and_exec_never_starts_the_client(self):
        process = self.owner("held", wait=False)
        self.addCleanup(self.reap_group, process)
        held = self.tmp / "owner.held"
        wait_for(held.exists)
        child = int(held.read_text())
        os.kill(process.pid, signal.SIGKILL)
        process.wait(timeout=20)
        (self.tmp / "owner.go").write_text("")
        wait_for(lambda: self.is_gone(child), seconds=10)
        time.sleep(0.5)
        self.assertEqual(self.dispatches(), [])

    def test_the_child_group_is_made_without_the_python_311_popen_keyword(self):
        self.assertNotIn("process_group", self.gate_path().read_text())
        done = self.owner("py310")
        self.assertEqual(done.returncode, 0, done.stderr)
        seen = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual(seen["status"], 0)
        self.assertEqual(seen["pgid"], seen["pid"])
        self.assertNotEqual(seen["pgid"], seen["own"])


class DeliveryTimingTests(RemoteCase):
    def load(self):
        loader = importlib.machinery.SourceFileLoader("local_gate_under_test", str(self.gate_path()))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        return module

    def test_a_signal_landing_between_the_spawn_and_the_startup_loop_reaches_the_child_once(self):
        module = self.load()
        lines, first = inspect.getsourcelines(module.supervise_remote)
        target = first + next(index for index, text in enumerate(lines) if "for number in dict.fromkeys(received)" in text)
        code = module.supervise_remote.__code__
        fired = []
        sent = []
        real_kill = os.kill

        def tracer(frame, event, arg):
            if frame.f_code is not code:
                return None

            def local(frame, event, arg):
                if event == "line" and frame.f_lineno == target and not fired:
                    fired.append(target)
                    signal.raise_signal(signal.SIGTERM)
                return local

            return local

        def recording(pid, number):
            sent.append((pid, number))
            real_kill(pid, number)

        with mock.patch.object(os, "kill", recording):
            sys.settrace(tracer)
            try:
                status, received, previous = module.supervise_remote(["sleep", "30"], dict(os.environ))
            finally:
                sys.settrace(None)
        module.release_signals(previous)
        self.assertEqual(fired, [target])
        self.assertEqual(received, [signal.SIGTERM])
        self.assertEqual([number for pid, number in sent if pid != os.getpid()], [signal.SIGTERM])
        self.assertEqual(status, -signal.SIGTERM)


if __name__ == "__main__":
    unittest.main()
