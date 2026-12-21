import ast
import importlib.machinery
import importlib.util
import inspect
import json
import os
import pathlib
import re
import shutil
import signal
import stat
import subprocess
import sys
import textwrap
import time
import unittest
from unittest import mock

from test_local_gate import GATE, RUN_A, RUN_B, TOOL, Case, wait_for

STAGE = GATE.parent / "local-gate-stage"

UNIT = ("python3", "-I", "-m", "unittest", "discover", "-s", "tests", "-p", "test_ci.py")
ADMISSION = ("python3", "-I", "-m", "unittest", "discover", "-s", "tests", "-p", "test_ci_admission.py")
FILES = (
    "bin/ai-setup-ci",
    "skills/prove/scripts/local-gate",
    "tests/test_ci.py",
    "tests/test_ci_admission.py",
    "tests/ci/runs.json",
    "telemetry/schema.sql",
    "telemetry/reports/ci.sql",
)
CLIENT = textwrap.dedent(
    """
    import json, os, signal, sys, time
    out = os.environ["CLIENT_LOG"]
    with open(out, "a") as handle:
        handle.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "slot": "AI_SETUP_CI_SLOT" in os.environ}) + "\\n")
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
WAIT_FOR_CLIENT = "status = wait_bounded(process, started, grace)"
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
def product_result_environment():
    found = {}
    for node in ast.parse(GATE.read_text()).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and getattr(node.targets[0], "id", None) in ("RESULT_ENV", "RESULT_ENV_PREFIXES"):
            value = node.value
            if isinstance(value, ast.Call):
                value = value.args[0]
            found[node.targets[0].id] = ast.literal_eval(value)
    return tuple(found["RESULT_ENV"]), tuple(found["RESULT_ENV_PREFIXES"])


PRODUCT_NAMES, PRODUCT_PREFIXES = product_result_environment()
HOST_TOOLCHAIN = re.compile(
    "|".join(
        [re.escape(name) for name in PRODUCT_NAMES]
        + [re.escape(prefix) + ".*" for prefix in PRODUCT_PREFIXES]
        + [r"CPP|LD|AR|AS|NM|RANLIB|STRIP|GO[A-Z0-9_]*|RUST.*|NODE_.*|NIX_(CFLAGS|LDFLAGS|CC|BINTOOLS|HARDENING|ENFORCE|DONT_SET_RPATH|BUILD).*"]
    )
)
COMPLETED_THEN_FAILURE ="exec(\"process.wait()\\nraise OSError(5, 'injected')\")"
TERM_THEN_FAILURE = (
    "exec(\"while not os.path.exists(os.environ['CLIENT_LOG'] + '.ready'):\\n    time.sleep(0.01)\\n"
    "os.kill(os.getpid(), signal.SIGTERM)\\ntime.sleep(0.05)\\nraise OSError(5, 'injected')\")"
)
LOG_TERM_DELIVERIES_AFTER = 'ALTERNATE_ENV_KEY = "env_alt"\n'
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
LONG_PATH = "/" + "p" * 2047
ALTERNATE_LONG_PATH = "/" + "q" * 2047
GATES_FILE_LIMIT = 32768
STAGES_FILE_LIMIT = 16384
LEGACY_FILE_LIMIT = 4096


def exact_path(length, fill="s"):
    entries, number = [], 0
    while len(":".join(entries)) < length:
        entries.append(f"/alt/store/{number:02d}-py-env/lib/python3/site-packages/{fill * 6}")
        number += 1
    joined = ":".join(entries)[:length]
    return joined if not joined.endswith(":") else joined[:-1] + fill


REALISTIC_PYTHONPATH = exact_path(1074)


def padded_to(content, size):
    text = json.dumps(content)
    return text + " " * (size - len(text.encode()))


def filler_entries(template, count=10):
    entries = []
    for number in range(count):
        entries.append({
            **template,
            "job": f"filler-{number:02d}",
            "gate": f"demo-filler-{number:02d}",
            "argv": ["filler-tool", "run", *[f"--option-{index:02d}={'v' * 28}" for index in range(44)]],
            "env": {"GOWORK": "off", **{f"FILLER_{index}": "z" * 40 for index in range(6)}},
        })
    return entries


def realistic_manifest(target, template):
    fillers = filler_entries(template)
    return [*fillers[:5], target, *fillers[5:]]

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

EXAMPLE = ("go", "-C", "tools/example", "test", "-count=1", "./...")
EXAMPLE_GATE = {"project": "example", "gate": "example-unit", "argv": list(EXAMPLE)}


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
        self.gate_config = self.tmp / "etc" / "ci-gate.json"
        self.gate_config.parent.mkdir()
        source = source.replace(declared, f"REMOTE_CLIENT = {str(self.client)!r}")
        configured = 'GATE_CONFIG = "/etc/ai-setup/ci-gate.json"'
        self.assertEqual(source.count(configured), 1)
        self.gates_config = self.tmp / "etc" / "ci-gates.json"
        listed = 'GATES_CONFIG = "/etc/ai-setup/ci-gates.json"'
        self.assertEqual(source.count(listed), 1)
        source = source.replace(listed, f"GATES_CONFIG = {str(self.gates_config)!r}")
        self.stages_config = self.tmp / "etc" / "ci-stages.json"
        staged = 'STAGES_CONFIG = "/etc/ai-setup/ci-stages.json"'
        self.assertEqual(source.count(staged), 1)
        source = source.replace(staged, f"STAGES_CONFIG = {str(self.stages_config)!r}")
        self.stage_bin = self.tmp / "etc" / "ci-stage-bin"
        binned = 'STAGE_BIN = "/etc/ai-setup/ci-stage-bin"'
        self.assertEqual(source.count(binned), 1)
        source = source.replace(binned, f"STAGE_BIN = {str(self.stage_bin)!r}")
        self.unowned = source.replace(configured, f"GATE_CONFIG = {str(self.gate_config)!r}")
        owners = "ROOT_UIDS = (0, os.stat(os.sep).st_uid)"
        self.assertEqual(source.count(owners), 1)
        helper.write_text(self.unowned.replace(owners, f"ROOT_UIDS = ({os.getuid()},)"))
        self.stage_helper = helper.parent / "local-gate-stage"
        shutil.copy(STAGE, self.stage_helper)
        self.stage_helper.chmod(0o755)
        self.checkout = self.tmp / "checkout"
        for name in FILES:
            path = self.checkout / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(LOCAL_TEST if name.endswith(".py") else "x\n")
        (self.checkout / ".git").write_text("gitdir: elsewhere\n")
        self.client_log = self.tmp / "client.log"
        self.local_log = self.tmp / "local.log"
        self.env.update(
            AI_SETUP_CI_WORKERS="one,two",
            CLIENT_LOG=str(self.client_log),
            LOCAL_LOG=str(self.local_log),
            TMPDIR=str(self.out),
        )
        for name in [name for name in self.env if HOST_TOOLCHAIN.fullmatch(name)]:
            del self.env[name]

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

    @staticmethod
    def parent_of(pid):
        return int(pathlib.Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])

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
    def test_each_exact_gate_goes_to_the_client_once_and_never_runs_here(self):
        for command, gate in ((UNIT, "ai-setup-ci-unit"), (ADMISSION, "ai-setup-ci-admission")):
            self.client_log.unlink(missing_ok=True)
            done = self.run_gate(command)
            self.assertEqual((done.returncode, done.stdout), (0, "remote output\n"), done.stderr)
            (call,) = self.dispatches()
            self.assertEqual(call["argv"][:4], ["--root", str(self.checkout.resolve()), "--gate", gate])
            self.assertEqual(call["argv"][4], "--status-file")
            self.assertEqual((call["cwd"], call["slot"]), (str(self.checkout.resolve()), False))
            self.assertFalse(pathlib.Path(call["argv"][5]).parent.exists())
        self.assertEqual(self.local_runs(), 0)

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

    def assert_local(self, **kwargs):
        self.local_log.unlink(missing_ok=True)
        done = self.run_gate(**kwargs)
        self.assertEqual(done.returncode, 0, (kwargs, done.stderr))
        self.assertEqual((self.dispatches(), self.local_runs()), ([], 1), (kwargs, done.stderr))

    def test_anything_but_the_exact_private_opt_in_runs_here(self):
        for env in (
            {"AI_SETUP_LOCAL_GATE": None},
            {"AI_SETUP_LOCAL_GATE": "ON"},
            {"AI_SETUP_LOCAL_GATE": "off"},
            {"AI_SETUP_CI_WORKERS": None},
            {"AI_SETUP_CI_WORKERS": "  "},
            {"CI": "true"},
            {"GITHUB_ACTIONS": "true"},
            {"AI_SETUP_CI_PARENT": RUN_A, "AI_SETUP_CI_JOB_RUN": RUN_B},
            {"AI_SETUP_LOCAL_GATE_SCHEDULE": "off"},
            {"AI_SETUP_LOCAL_GATE_CPUS": "1"},
            {"AI_SETUP_LOCAL_GATE_MEMORY": "1G"},
        ):
            with self.subTest(env=env):
                self.assert_local(env=env)

    def test_near_misses_run_here(self):
        for kwargs in (
            {"command": (*UNIT, "-q")},
            {"command": (sys.executable, *UNIT[1:])},
            {"labels": ("other", "unit", "test")},
            {"labels": ("ai-setup", "unit", "lint")},
            {"flags": ("--cpus", "1")},
            {"flags": ("--exclusive",)},
        ):
            with self.subTest(**kwargs):
                self.assert_local(**kwargs)

    def test_a_heavy_gate_keeps_the_job_here(self):
        heavy = self.tmp / "heavy-gate.sh"
        heavy.write_text('#!/bin/sh\n"$@"\nexit $?\n')
        heavy.chmod(0o755)
        done = subprocess.run(
            [str(heavy), *self.gate_argv(self.tree, "ai-setup", "unit", "test", "--", *UNIT)],
            env=self.env, cwd=self.checkout, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.dispatches(), self.local_runs()), ([], 1))

    def test_a_directory_that_is_not_the_checkout_runs_here(self):
        (self.checkout / ".git").unlink()
        self.assert_local()
        (self.checkout / ".git").mkdir()
        identity = self.checkout / "skills" / "prove" / "scripts" / "local-gate"
        identity.unlink()
        self.assert_local()
        identity.write_text("x\n")
        fixture = self.checkout / "tests" / "ci" / "runs.json"
        fixture.unlink()
        self.assert_local()
        fixture.symlink_to(self.client)
        self.assert_local()

    def test_an_untrusted_or_absent_client_is_not_used(self):
        self.client.chmod(0o775)
        self.assert_local()
        self.client.chmod(0o644)
        self.assert_local()
        self.client.unlink()
        self.assert_local()


class ConfiguredGateTests(RemoteCase):
    def setUp(self):
        super().setUp()
        stand_in = self.tmp / "path" / "go"
        stand_in.parent.mkdir()
        stand_in.write_text('#!/bin/sh\nprintf x >>"$LOCAL_LOG"\n')
        stand_in.chmod(0o755)
        self.env.update(PATH=f"{stand_in.parent}{os.pathsep}{self.env['PATH']}", GOWORK="off")
        self.configure(EXAMPLE_GATE)

    def configure(self, content):
        self.gate_config.write_text(content if isinstance(content, str) else json.dumps(content))
        self.gate_config.chmod(0o644)

    def run_example(self, command=EXAMPLE, labels=("example", "unit", "test"), env=None):
        return self.run_gate(command, labels=labels, env=env)

    def assert_stays(self, **kwargs):
        self.local_log.unlink(missing_ok=True)
        done = self.run_example(**kwargs)
        self.assertEqual(done.returncode, 0, (kwargs, done.stderr))
        self.assertEqual((self.dispatches(), self.local_runs()), ([], 1), (kwargs, done.stderr))

    def test_the_configured_gate_goes_to_the_client_once(self):
        done = self.run_example()
        self.assertEqual((done.returncode, done.stdout), (0, "remote output\n"), done.stderr)
        (call,) = self.dispatches()
        self.assertEqual(call["argv"][:4], ["--root", str(self.checkout.resolve()), "--gate", "example-unit"])
        self.assertEqual(self.local_runs(), 0)

    def test_anything_but_the_exact_match_runs_here(self):
        for kwargs in (
            {"command": (*EXAMPLE, "-v")},
            {"labels": ("other", "unit", "test")},
            {"labels": ("example", "unit", "build")},
            {"env": {"GOWORK": None}},
            {"env": {"GOWORK": "auto"}},
            {"env": {"AI_SETUP_CI_WORKERS": None}},
        ):
            with self.subTest(**kwargs):
                self.assert_stays(**kwargs)

    def test_only_the_root_of_a_checkout_matches(self):
        (self.checkout / ".git").unlink()
        self.assert_stays()

    def test_a_config_that_is_not_exactly_right_is_ignored(self):
        for content in (
            "not json",
            "[]",
            "[" * 4000,
            {**EXAMPLE_GATE, "extra": 1},
            {"project": "example", "argv": list(EXAMPLE)},
            {**EXAMPLE_GATE, "gate": "../other"},
            {**EXAMPLE_GATE, "project": 1},
            {**EXAMPLE_GATE, "argv": " ".join(EXAMPLE)},
            {**EXAMPLE_GATE, "argv": []},
            {**EXAMPLE_GATE, "argv": [*EXAMPLE, ""]},
            json.dumps(EXAMPLE_GATE) + " " * 4096,
        ):
            with self.subTest(content=str(content)[:60]):
                self.configure(content)
                self.assert_stays()

    def test_the_legacy_file_keeps_its_4096_byte_bound(self):
        for size, expected in ((LEGACY_FILE_LIMIT, 1), (LEGACY_FILE_LIMIT + 1, 0)):
            with self.subTest(size=size):
                self.configure(padded_to(EXAMPLE_GATE, size))
                self.assertEqual(len(self.gate_config.read_bytes()), size)
                self.client_log.unlink(missing_ok=True)
                self.local_log.unlink(missing_ok=True)
                done = self.run_example()
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(len(self.dispatches()), expected, done.stderr)

    def test_a_writable_or_missing_config_is_ignored(self):
        self.gate_config.chmod(0o664)
        self.assert_stays()
        self.gate_config.unlink()
        self.assert_stays()

    def test_a_config_that_root_does_not_own_is_ignored(self):
        if os.getuid() in (0, os.stat(os.sep).st_uid):
            self.skipTest("this user owns the filesystem root")
        self.gate_path().write_text(self.unowned)
        self.assert_stays()

    def test_the_config_is_compared_and_never_run(self):
        witness = self.tmp / "witness"
        self.configure({**EXAMPLE_GATE, "argv": ["touch", str(witness)]})
        self.assert_stays()
        self.assertFalse(witness.exists())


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


LINT = ("go", "run", "main.go", "--lint-only", "alpha")
LISTED = {"project": "demo", "job": "lint", "phase": "lint", "gate": "demo-lint-alpha", "argv": list(LINT), "cwd": "ci", "env": {"GOWORK": "off"}}
SECOND = {"project": "demo", "job": "lint", "phase": "lint", "gate": "demo-lint-beta", "argv": [*LINT[:-1], "beta"], "cwd": "ci", "env": {"GOWORK": "off"}}


UNGUARDED_ALTERNATE = {**{"GOWORK": None, "CC": "alt-cc", "CXX": "alt-cxx", "LD_LIBRARY_PATH": "/alt/lib"}, "NIX_CFLAGS_COMPILE": "-O2"}
UNGUARDED_ALTERNATE_VALUES = dict(UNGUARDED_ALTERNATE)
ALTERNATE_VALUES = {"GOWORK": None, "CC": "alt-cc", "CXX": "alt-cxx", "LD_LIBRARY_PATH": "/alt/lib"}
ALTERNATE_PROFILE = {"GOWORK": None, "CC": "alt-cc", "CXX": "alt-cxx", "LD_LIBRARY_PATH": "/alt/lib"}


class ListedGateTests(RemoteCase):
    def setUp(self):
        super().setUp()
        stand_in = self.tmp / "path" / "go"
        stand_in.parent.mkdir()
        stand_in.write_text('#!/bin/sh\nprintf x >>"$LOCAL_LOG"\n')
        stand_in.chmod(0o755)
        self.env.update(PATH=f"{stand_in.parent}{os.pathsep}{self.env['PATH']}", GOWORK="off")
        self.service = self.checkout / "ci"
        self.service.mkdir()
        self.configure([LISTED, SECOND])

    def configure(self, content):
        self.gates_config.write_text(content if isinstance(content, str) else json.dumps(content))
        self.gates_config.chmod(0o644)

    def run_listed(self, command=LINT, labels=("demo", "lint", "lint"), env=None, cwd=None, flags=()):
        return self.run_gate(command, labels=labels, env=env, cwd=cwd or self.service, flags=flags)

    def assert_stays(self, **kwargs):
        self.local_log.unlink(missing_ok=True)
        self.client_log.unlink(missing_ok=True)
        done = self.run_listed(**kwargs)
        self.assertEqual(done.returncode, 0, (kwargs, done.stderr))
        self.assertEqual((self.dispatches(), self.local_runs()), ([], 1), (kwargs, done.stderr))
        self.assertEqual(done.stderr, "", kwargs)

    def test_each_entry_goes_to_the_client_with_its_gate_id_and_the_repo_root(self):
        for command, gate in ((LINT, "demo-lint-alpha"), ((*LINT[:-1], "beta"), "demo-lint-beta")):
            self.client_log.unlink(missing_ok=True)
            done = self.run_listed(command)
            self.assertEqual((done.returncode, done.stdout), (0, "remote output\n"), done.stderr)
            (call,) = self.dispatches()
            self.assertEqual(call["argv"][:4], ["--root", str(self.checkout.resolve()), "--gate", gate])
            self.assertEqual(call["argv"][4], "--status-file")
            self.assertEqual(len(call["argv"]), 6)
            self.assertFalse(call["slot"])
        self.assertEqual(self.local_runs(), 0)

    def test_the_record_is_one_remote_step_with_the_entry_phase(self):
        self.run_listed(env={"CLIENT_EXIT": "1"})
        (record,) = self.records()
        self.assertEqual((record["step"], record["phase"], record["job"]), ("remote", "lint", "lint"))

    def test_entries_that_differ_only_in_cwd_each_route_from_their_own_directory(self):
        other_directory = self.checkout / "other"
        other_directory.mkdir()
        self.configure([LISTED, {**LISTED, "gate": "demo-lint-other", "cwd": "other"}])
        for directory, gate in ((self.service, "demo-lint-alpha"), (other_directory, "demo-lint-other")):
            self.client_log.unlink(missing_ok=True)
            self.local_log.unlink(missing_ok=True)
            done = self.run_listed(cwd=directory)
            self.assertEqual((done.returncode, done.stdout, self.local_runs()), (0, "remote output\n", 0), (gate, done.stderr))
            self.assertEqual([call["argv"][3] for call in self.dispatches()], [gate])

    def test_a_directory_matching_no_entry_stays_local_when_cwds_differ(self):
        (self.checkout / "other").mkdir()
        (self.checkout / "third").mkdir()
        self.configure([LISTED, {**LISTED, "gate": "demo-lint-other", "cwd": "other"}])
        self.assert_stays(cwd=self.checkout / "third")

    def test_a_true_conflict_in_one_directory_stays_local(self):
        self.configure([LISTED, {**LISTED, "gate": "demo-lint-twin"}])
        self.assert_stays()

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

    def test_a_failure_to_start_the_client_runs_it_here_once_unless_a_signal_arrived(self):
        self.inject(SPAWN_FAILURE, SPAWN_FAILS_HERE, replace=True)
        done = self.run_listed()
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, 0, 1), done.stderr)
        self.local_log.unlink(missing_ok=True)
        self.inject(SIGNAL_AFTER_HANDLERS, KILL_SELF)
        done = self.run_listed()
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (-signal.SIGTERM, 0, 0), done.stderr)

    def test_a_root_level_entry_matches_only_at_the_root(self):
        self.configure([{**LISTED, "cwd": ""}])
        self.assert_stays(cwd=self.service)
        self.local_log.unlink(missing_ok=True)
        done = self.run_listed(cwd=self.checkout)
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, 1, 0), done.stderr)

    def test_anything_but_the_exact_match_stays_local_and_quiet(self):
        for kwargs in (
            {"command": (*LINT, "-v")},
            {"command": ("go", "run", "main.go", "--lint-only", "gamma")},
            {"labels": ("other", "lint", "lint")},
            {"labels": ("demo", "other", "lint")},
            {"labels": ("demo", "lint", "test")},
            {"flags": ("--cpus", "1")},
            {"env": {"GOWORK": None}},
            {"env": {"GOWORK": "auto"}},
            {"env": {"AI_SETUP_LOCAL_GATE": None}},
            {"env": {"AI_SETUP_LOCAL_GATE_SCHEDULE": "off"}},
            {"env": {"CI": "1"}},
            {"cwd": self.checkout},
        ):
            with self.subTest(**{key: str(value) for key, value in kwargs.items()}):
                self.assert_stays(**kwargs)

    def test_result_altering_environment_keeps_the_gate_here(self):
        for name in ("GOFLAGS", "GOTOOLCHAIN", "CGO_ENABLED", "LD_LIBRARY_PATH", "GOTESTSUM_FORMAT", "NODE_OPTIONS", "CARGO_BUILD_JOBS"):
            with self.subTest(name=name):
                self.assert_stays(env={name: "x"})

    def test_a_required_variable_that_is_listed_may_be_set(self):
        self.configure([{**LISTED, "env": {"GOWORK": "off", "GOFLAGS": "-mod=mod", "CGO_ENABLED": None}}])
        self.assert_stays()
        done = self.run_listed(env={"GOFLAGS": "-mod=mod"})
        self.assertEqual((done.returncode, len(self.dispatches())), (0, 1), done.stderr)

    def configure_alternate(self, entry=None):
        self.configure([{**(entry or LISTED), "env_alt": ALTERNATE_PROFILE}])

    def test_either_complete_profile_routes_and_a_missing_alternate_changes_nothing(self):
        self.configure_alternate()
        for env in ({}, ALTERNATE_VALUES):
            with self.subTest(env=str(env)):
                self.client_log.unlink(missing_ok=True)
                self.local_log.unlink(missing_ok=True)
                done = self.run_listed(env=env)
                self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, 1, 0), done.stderr)
                self.assertEqual(self.dispatches()[0]["argv"][3], "demo-lint-alpha")
        self.configure([LISTED])
        self.assert_stays(env=ALTERNATE_VALUES)

    def test_a_blend_or_a_partial_profile_keeps_the_gate_here(self):
        self.configure_alternate()
        for env in (
            {**ALTERNATE_VALUES, "GOWORK": "off"},
            {"GOWORK": "off", "CC": "alt-cc"},
            {"GOWORK": "off", "LD_LIBRARY_PATH": "/alt/lib"},
            {"GOWORK": None, "CC": "alt-cc", "CXX": "alt-cxx"},
            {"GOWORK": None, "CC": "alt-cc", "LD_LIBRARY_PATH": "/alt/lib"},
            {"GOWORK": None, "CXX": "alt-cxx", "LD_LIBRARY_PATH": "/alt/lib"},
            {"GOWORK": None},
            {**ALTERNATE_VALUES, "CC": "other-cc"},
            {**ALTERNATE_VALUES, "LD_LIBRARY_PATH": "/other/lib"},
            {**ALTERNATE_VALUES, "GOWORK": "auto"},
        ):
            with self.subTest(env=str(env)):
                self.assert_stays(env=env)

    def test_an_unlisted_result_variable_keeps_either_profile_here(self):
        self.configure_alternate()
        for name in ("GOFLAGS", "CGO_ENABLED", "CGO_CFLAGS", "LD_BIND_NOW", "GOTOOLCHAIN", "NODE_OPTIONS"):
            for profile in ({}, ALTERNATE_VALUES):
                with self.subTest(name=name, profile=bool(profile)):
                    self.assert_stays(env={**profile, name: "x"})

    def test_the_bypass_controls_still_win_under_the_alternate_profile(self):
        self.configure_alternate()
        for extra in (
            {"AI_SETUP_LOCAL_GATE": None},
            {"AI_SETUP_LOCAL_GATE": "off"},
            {"AI_SETUP_LOCAL_GATE_SCHEDULE": "off"},
            {"AI_SETUP_LOCAL_GATE_CPUS": "1"},
            {"AI_SETUP_LOCAL_GATE_MEMORY": "1G"},
            {"AI_SETUP_CI_WORKERS": None},
            {"CI": "1"},
            {"GITHUB_ACTIONS": ""},
        ):
            with self.subTest(extra=str(extra)):
                self.assert_stays(env={**ALTERNATE_VALUES, **extra})
        with self.subTest(extra="explicit slots"):
            self.assert_stays(env=ALTERNATE_VALUES, flags=("--cpus", "1"))
        with self.subTest(extra="explicit exclusive"):
            self.assert_stays(env=ALTERNATE_VALUES, flags=("--exclusive",))

    def test_a_malformed_alternate_disables_the_whole_list(self):
        for alternate in (
            None,
            [],
            "x",
            {},
            {"CC": "alt-cc"},
            {"GOWORK": "off", "CC": 1},
            {"GOWORK": "off", "bad name": "x"},
            {"GOWORK": "off", "CC": "a\0b"},
            {"GOWORK": "off", **{f"VAR_{index}": "x" for index in range(16)}},
            {"GOWORK": 1},
        ):
            with self.subTest(alternate=str(alternate)):
                self.configure([LISTED, {**SECOND, "env_alt": alternate}])
                self.assert_stays(env=ALTERNATE_VALUES)
                self.assert_stays()
        self.configure([{**LISTED, "env_alt": ALTERNATE_PROFILE, "extra": 1}])
        self.assert_stays()
        self.configure('[{"project":"demo","job":"lint","phase":"lint","gate":"demo-lint-alpha","argv":["go","run","main.go","--lint-only","alpha"],"cwd":"ci","env":{"GOWORK":"off"},"env_alt":{"GOWORK":null},"env_alt":{"GOWORK":null}}]')
        self.assert_stays(env={"GOWORK": None})

    def test_an_alternate_equal_to_the_base_and_a_second_entry_stay_unambiguous(self):
        self.configure([{**LISTED, "env_alt": dict(LISTED["env"])}, {**SECOND, "env_alt": ALTERNATE_PROFILE}])
        done = self.run_listed()
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, 1, 0), done.stderr)
        self.client_log.unlink(missing_ok=True)
        done = self.run_listed(command=(*LINT[:-1], "beta"), env=ALTERNATE_VALUES)
        self.assertEqual((done.returncode, [call["argv"][3] for call in self.dispatches()], self.local_runs()), (0, ["demo-lint-beta"], 0), done.stderr)

    def test_an_alternate_only_unguarded_variable_never_blends_into_the_primary_profile(self):
        self.configure([{**LISTED, "env_alt": UNGUARDED_ALTERNATE}])
        for env, expected in (
            ({}, 1),
            (UNGUARDED_ALTERNATE_VALUES, 1),
            ({"NIX_CFLAGS_COMPILE": "-O2"}, 0),
            ({"NIX_CFLAGS_COMPILE": ""}, 0),
            ({**UNGUARDED_ALTERNATE_VALUES, "GOWORK": "off"}, 0),
            ({**UNGUARDED_ALTERNATE_VALUES, "NIX_CFLAGS_COMPILE": ""}, 0),
            ({**UNGUARDED_ALTERNATE_VALUES, "NIX_CFLAGS_COMPILE": None}, 0),
            ({**UNGUARDED_ALTERNATE_VALUES, "NIX_CFLAGS_COMPILE": "-O3"}, 0),
        ):
            with self.subTest(env=str(env)):
                self.client_log.unlink(missing_ok=True)
                self.local_log.unlink(missing_ok=True)
                done = self.run_listed(env=env)
                self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, expected, 1 - expected), done.stderr)

    def test_an_alternate_that_requires_an_unguarded_variable_unset_distinguishes_the_empty_string(self):
        self.configure([{**LISTED, "env_alt": {"GOWORK": "off", "NIX_CFLAGS_COMPILE": None}}])
        for env, expected in (({}, 1), ({"NIX_CFLAGS_COMPILE": ""}, 0), ({"NIX_CFLAGS_COMPILE": "x"}, 0)):
            with self.subTest(env=str(env)):
                self.client_log.unlink(missing_ok=True)
                self.local_log.unlink(missing_ok=True)
                done = self.run_listed(env=env)
                self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, expected, 1 - expected), done.stderr)

    def test_an_inherited_host_toolchain_never_reaches_the_gate_under_test(self):
        for name in ("CC", "CXX", "PKG_CONFIG", "PKG_CONFIG_PATH", "NIX_CFLAGS_COMPILE", "LD_LIBRARY_PATH", "CGO_ENABLED", "GOFLAGS", "RUSTFLAGS"):
            self.assertTrue(HOST_TOOLCHAIN.fullmatch(name), name)
        for name in ("PATH", "HOME", "TMPDIR", "AI_SETUP_LOCAL_GATE", "LOCAL_LOG"):
            self.assertFalse(HOST_TOOLCHAIN.fullmatch(name), name)
        for name in PRODUCT_NAMES:
            self.assertTrue(HOST_TOOLCHAIN.fullmatch(name), name)
        for prefix in PRODUCT_PREFIXES:
            self.assertTrue(HOST_TOOLCHAIN.fullmatch(prefix + "SAMPLE"), prefix)
        self.assertEqual([name for name in self.env if HOST_TOOLCHAIN.fullmatch(name)], ["GOWORK"])
        self.assertEqual(self.env["GOWORK"], "off")

    def test_a_listed_alternate_and_a_legacy_entry_with_different_ids_route_alone_and_stay_local_together(self):
        listed = {
            "project": "example", "job": "unit", "phase": "test", "gate": "example-listed", "argv": list(EXAMPLE),
            "cwd": "", "env": {"GOWORK": "off"}, "env_alt": {"GOWORK": "off", "CC": "alt-cc", "CXX": "alt-cxx", "LD_LIBRARY_PATH": "/alt/lib"},
        }
        profiles = ({}, {"CC": "alt-cc", "CXX": "alt-cxx", "LD_LIBRARY_PATH": "/alt/lib"})

        def outcome(env):
            self.client_log.unlink(missing_ok=True)
            self.local_log.unlink(missing_ok=True)
            done = self.run_gate(EXAMPLE, labels=("example", "unit", "test"), env=env, cwd=self.checkout)
            self.assertEqual(done.returncode, 0, done.stderr)
            return [call["argv"][3] for call in self.dispatches()], self.local_runs()

        self.configure([listed])
        for profile in profiles:
            with self.subTest(listed_alone=str(profile)):
                self.assertEqual(outcome(profile), (["example-listed"], 0))
        self.gates_config.unlink()
        self.gate_config.write_text(json.dumps(EXAMPLE_GATE))
        self.gate_config.chmod(0o644)
        self.assertEqual(outcome({}), (["example-unit"], 0))
        self.configure([listed])
        for profile in profiles:
            with self.subTest(together=str(profile)):
                self.assertEqual(outcome(profile), ([], 1))

    def test_pkg_config_variables_keep_either_profile_here_unless_listed(self):
        self.configure_alternate()
        for name in ("PKG_CONFIG", "PKG_CONFIG_PATH", "PKG_CONFIG_LIBDIR", "PKG_CONFIG_SYSROOT_DIR", "PKG_CONFIG_ALLOW_SYSTEM_LIBS", "PKG_CONFIG_X86_64_UNKNOWN_LINUX_GNU_PATH"):
            for profile in ({}, ALTERNATE_VALUES):
                with self.subTest(name=name, profile=bool(profile)):
                    self.assert_stays(env={**profile, name: "x"})

    def test_a_listed_long_pkg_config_path_routes_exactly_and_nothing_else_widens(self):
        both = {"PKG_CONFIG_PATH": LONG_PATH}
        self.configure([{**LISTED, "env": {**LISTED["env"], **both}, "env_alt": {**ALTERNATE_PROFILE, "PKG_CONFIG_PATH": ALTERNATE_LONG_PATH}}])
        for env, expected in (
            ({"PKG_CONFIG_PATH": LONG_PATH}, 1),
            ({**ALTERNATE_VALUES, "PKG_CONFIG_PATH": ALTERNATE_LONG_PATH}, 1),
            ({"PKG_CONFIG_PATH": LONG_PATH[:-1]}, 0),
            ({"PKG_CONFIG_PATH": ALTERNATE_LONG_PATH}, 0),
            ({**ALTERNATE_VALUES, "PKG_CONFIG_PATH": LONG_PATH}, 0),
            ({}, 0),
        ):
            with self.subTest(env=str(env)[:60]):
                self.client_log.unlink(missing_ok=True)
                self.local_log.unlink(missing_ok=True)
                done = self.run_listed(env=env)
                self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, expected, 1 - expected), done.stderr)

    def routes(self, env):
        self.client_log.unlink(missing_ok=True)
        self.local_log.unlink(missing_ok=True)
        done = self.run_listed(env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(self.dispatches()) + self.local_runs(), 1, done.stderr)
        return len(self.dispatches())

    def realistic_target(self):
        return {**LISTED, "env": {"GOWORK": "off"}, "env_alt": {**ALTERNATE_PROFILE, "PYTHONPATH": REALISTIC_PYTHONPATH}}

    def test_a_realistic_manifest_with_a_long_exact_pythonpath_routes_either_profile_and_nothing_else(self):
        manifest = realistic_manifest(self.realistic_target(), LISTED)
        self.assertEqual(len(REALISTIC_PYTHONPATH), 1074)
        size = len(json.dumps(manifest).encode())
        self.assertTrue(16384 < size < GATES_FILE_LIMIT, size)
        self.assertGreater(len(manifest), 10)
        self.configure(manifest)
        drifted = REALISTIC_PYTHONPATH[:-1] + "!"
        for name, env, expected in (
            ("plain", {}, 1),
            ("alternate", {**ALTERNATE_VALUES, "PYTHONPATH": REALISTIC_PYTHONPATH}, 1),
            ("drift", {**ALTERNATE_VALUES, "PYTHONPATH": drifted}, 0),
            ("truncated", {**ALTERNATE_VALUES, "PYTHONPATH": REALISTIC_PYTHONPATH[:-1]}, 0),
            ("missing", dict(ALTERNATE_VALUES), 0),
            ("empty", {**ALTERNATE_VALUES, "PYTHONPATH": ""}, 0),
            ("blended-primary", {"PYTHONPATH": REALISTIC_PYTHONPATH}, 0),
            ("blended-alternate", {**ALTERNATE_VALUES, "GOWORK": "off", "PYTHONPATH": REALISTIC_PYTHONPATH}, 0),
            ("primary-with-other-path", {"PYTHONPATH": "/elsewhere"}, 0),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.routes(env), expected)

    def test_the_exact_pythonpath_bound_is_2048_and_the_manifest_bound_is_32768_bytes(self):
        for length, expected in ((2047, 1), (2048, 1), (2049, 0)):
            with self.subTest(length=length):
                path = exact_path(length)
                self.configure([{**LISTED, "env": {"GOWORK": "off"}, "env_alt": {**ALTERNATE_PROFILE, "PYTHONPATH": path}}])
                self.assertEqual(self.routes({**ALTERNATE_VALUES, "PYTHONPATH": path}), expected)
        for size, expected in ((GATES_FILE_LIMIT - 1, 1), (GATES_FILE_LIMIT, 1), (GATES_FILE_LIMIT + 1, 0)):
            with self.subTest(size=size):
                self.configure(padded_to([LISTED], size))
                self.assertEqual(len(self.gates_config.read_bytes()), size)
                self.assertEqual(self.routes({}), expected)

    def test_every_other_value_bound_and_name_stay_when_pythonpath_is_listed(self):
        long_path = exact_path(2048)
        self.configure([LISTED, SECOND])
        self.assertEqual(self.routes({}), 1)
        self.assertEqual(self.local_runs(), 0)
        for invalid in (
            {**SECOND, "env": {"GOWORK": "off", "PYTHONHOME": "/" + "p" * 512}},
            {**SECOND, "env": {"GOWORK": "off", "PYTHONSTARTUP": "/" + "p" * 512}},
            {**SECOND, "env": {"GOWORK": "off", "NODE_PATH": "/" + "p" * 512}},
            {**SECOND, "env": {"GOWORK": "off", "PYTHONPATH": long_path + "x"}},
            {**SECOND, "env": {"GOWORK": "off"}, "env_alt": {**ALTERNATE_PROFILE, "PYTHONPATH": long_path + "x"}},
            {**SECOND, "env": {"GOWORK": "off", "PYTHONPATH": long_path, **{f"V{i}": "x" for i in range(16)}}},
            {**SECOND, "env": {"GOWORK": "off", "PYTHONPATH": 1}},
            {**SECOND, "env": {"GOWORK": "off", "PYTHONPATH": "a\0b"}},
        ):
            with self.subTest(entry=str(invalid["env"])[:50] + str(invalid.get("env_alt", ""))[:30]):
                self.assertNotEqual(invalid["gate"], LISTED["gate"])
                self.assertNotEqual(invalid["argv"], LISTED["argv"])
                self.configure([LISTED, invalid])
                self.assert_stays()

    def test_a_listed_pythonpath_in_the_primary_map_alone_routes_exactly(self):
        path = exact_path(2048)
        self.configure([{**LISTED, "env": {"GOWORK": "off", "PYTHONPATH": path}}])
        self.assertEqual(self.routes({"PYTHONPATH": path}), 1)
        self.assertEqual(self.routes({"PYTHONPATH": path[:-1]}), 0)
        self.assertEqual(self.routes({}), 0)

    def test_the_value_bounds_stay_except_for_the_exact_pkg_config_path(self):
        accepted = {**LISTED, "env": {"GOWORK": "off", "PKG_CONFIG_PATH": "/" + "p" * 2047}}
        self.configure([accepted])
        done = self.run_listed(env={"PKG_CONFIG_PATH": accepted["env"]["PKG_CONFIG_PATH"]})
        self.assertEqual((done.returncode, len(self.dispatches())), (0, 1), done.stderr)
        for entry in (
            {**LISTED, "env": {"GOWORK": "off", "PKG_CONFIG_PATH": "/" + "p" * 2048}},
            {**LISTED, "env": {"GOWORK": "off", "PKG_CONFIG_LIBDIR": "/" + "p" * 512}},
            {**LISTED, "env": {"GOWORK": "off", "CC": "c" * 513}},
            {**LISTED, "env": {"GOWORK": "off"}, "env_alt": {"GOWORK": "off", "PKG_CONFIG_PATH": "/" + "p" * 2048}},
            {**LISTED, "env": {"GOWORK": "off"}, "env_alt": {"GOWORK": "off", "PKG_CONFIG_SYSROOT_DIR": "/" + "p" * 512}},
        ):
            with self.subTest(entry=str(entry["env"])[:40] + str(entry.get("env_alt", ""))[:40]):
                self.configure([entry])
                self.assert_stays()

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

    def test_a_failure_alone_stops_the_client_with_one_term(self):
        self.log_term_deliveries()
        self.fail_after_the_spawn()
        done = self.run_listed(env={"CLIENT_WAIT": "1"})
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (70, 1, 0), done.stderr)
        self.assertEqual(self.term_deliveries(), 1, done.stderr)
        self.assert_client_stopped_once()

    def test_a_nested_checkout_keeps_the_gate_here(self):
        (self.service / ".git").write_text("gitdir: elsewhere\n")
        self.assert_stays()

    def test_a_missing_root_marker_or_wrong_suffix_keeps_the_gate_here(self):
        (self.checkout / ".git").unlink()
        self.assert_stays()
        (self.checkout / ".git").write_text("x\n")
        self.configure([{**LISTED, "cwd": "other/ci"}])
        self.assert_stays()

    def test_a_config_that_is_not_exactly_right_is_ignored_whole(self):
        for content in (
            "not json",
            "{}",
            [],
            [LISTED, {**SECOND, "extra": 1}],
            [LISTED, {k: v for k, v in SECOND.items() if k != "env"}],
            [LISTED, LISTED],
            [LISTED, {**SECOND, "gate": "demo-lint-alpha"}],
            [{**LISTED, "cwd": "../ci"}],
            [{**LISTED, "cwd": "/ci"}],
            [{**LISTED, "cwd": "ci/"}],
            [{**LISTED, "cwd": "a//b"}],
            [{**LISTED, "cwd": "./ci"}],
            [{**LISTED, "cwd": "c\\i"}],
            [{**LISTED, "gate": "a b"}],
            [{**LISTED, "phase": "deploy"}],
            [{**LISTED, "argv": "go run"}],
            [{**LISTED, "argv": []}],
            [{**LISTED, "argv": [*LINT, ""]}],
            [{**LISTED, "env": {"GOWORK": 1}}],
            [{**LISTED, "env": {"bad name": "x"}}],
            [{**LISTED, "env": []}],
            [LISTED] * 33,
            '[{"project":"demo","project":"demo"}]',
            "[" * 4000,
            json.dumps([LISTED]) + " " * GATES_FILE_LIMIT,
        ):
            with self.subTest(content=str(content)[:60]):
                self.configure(content)
                self.assert_stays()

    def test_one_bad_entry_disables_the_whole_list(self):
        self.configure([LISTED, {**SECOND, "cwd": ".."}])
        self.assert_stays()

    def test_a_writable_missing_or_unowned_list_is_ignored(self):
        self.gates_config.chmod(0o664)
        self.assert_stays()
        self.gates_config.unlink()
        self.assert_stays()
        if os.getuid() not in (0, os.stat(os.sep).st_uid):
            self.configure([LISTED])
            self.gate_path().write_text(self.unowned)
            self.assert_stays()

    def watched_run(self, env):
        watched = (self.gates_config, self.gate_config, self.stages_config)
        log = self.tmp / "touched"
        log.unlink(missing_ok=True)
        launcher = textwrap.dedent(
            """\
            import builtins, io, os, runpy, sys
            watched = os.environ["WATCHED"].split(os.pathsep)
            fd = os.open(os.environ["WATCH_LOG"], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            def note(path):
                try:
                    text = os.fspath(path)
                except TypeError:
                    return
                if isinstance(text, bytes):
                    text = os.fsdecode(text)
                if os.path.abspath(text) in watched:
                    os.write(fd, (text + "\\n").encode())
            def wrap(module, name):
                real = getattr(module, name)
                def inner(path, *args, **kwargs):
                    if not isinstance(path, int):
                        note(path)
                    return real(path, *args, **kwargs)
                setattr(module, name, inner)
            for module, name in ((os, "stat"), (os, "lstat"), (os, "open"), (os, "access"), (os, "listdir"), (os, "readlink"), (builtins, "open"), (io, "open")):
                wrap(module, name)
            gate = sys.argv[1]
            sys.argv = [gate, *sys.argv[2:]]
            runpy.run_path(gate, run_name="__main__")
            """
        )
        self.local_log.unlink(missing_ok=True)
        merged = {k: v for k, v in dict(self.env, WATCHED=os.pathsep.join(map(str, watched)), WATCH_LOG=str(log), **env).items() if v is not None}
        done = subprocess.run(
            [sys.executable, "-IS", "-c", launcher, str(self.gate_path()), "demo", "lint", "lint", "--", *LINT],
            env=merged, cwd=self.service, capture_output=True, text=True, timeout=60,
        )
        return done, (log.read_text().split() if log.exists() else [])

    def test_the_manifests_are_not_touched_when_routing_is_not_enabled(self):
        self.gate_config.write_text("not json")
        self.stages_config.write_text("not json")
        self.gates_config.write_text("not json")
        control, touched = self.watched_run({})
        self.assertEqual(control.returncode, 0, control.stderr)
        self.assertTrue(touched, "the probe must see manifest access when routing is enabled")
        for name in (self.gates_config, self.gate_config):
            self.assertIn(str(name), touched)
        for env in (
            {"AI_SETUP_LOCAL_GATE": None},
            {"AI_SETUP_LOCAL_GATE": "off"},
            {"AI_SETUP_CI_WORKERS": None},
            {"AI_SETUP_LOCAL_GATE_SCHEDULE": "off"},
            {"AI_SETUP_LOCAL_GATE_CPUS": "1"},
            {"AI_SETUP_CI_PARENT": RUN_A, "AI_SETUP_CI_JOB_RUN": RUN_B},
        ):
            with self.subTest(env=env):
                done, touched = self.watched_run(env)
                self.assertEqual((done.returncode, touched), (0, []), done.stderr)
                self.assertEqual(self.local_runs(), 1)

    def test_an_entry_that_collides_with_another_source_stays_local(self):
        self.configure([{**LISTED, "project": "ai-setup", "job": "unit", "phase": "test", "gate": "other-id", "argv": list(UNIT), "cwd": ""}])
        self.local_log.unlink(missing_ok=True)
        (self.checkout / ".git").write_text("x\n")
        done = self.run_gate(UNIT, cwd=self.checkout)
        self.assertEqual((done.returncode, self.dispatches(), self.local_runs()), (0, [], 1), done.stderr)

    def test_the_list_is_compared_and_never_run(self):
        witness = self.tmp / "witness"
        self.configure([{**LISTED, "argv": ["touch", str(witness)]}])
        self.assert_stays()
        self.assertFalse(witness.exists())

    def test_a_status_code_without_a_prestart_receipt_never_falls_back(self):
        for marker in ("", "other\n"):
            with self.subTest(marker=marker):
                self.client_log.unlink(missing_ok=True)
                done = self.run_listed(env={"CLIENT_MARKER": marker, "CLIENT_EXIT": "69"})
                self.assertEqual((done.returncode, self.local_runs()), (69, 0), done.stderr)

    def test_a_prestart_without_the_refusal_status_or_a_cancelled_receipt_never_runs_here(self):
        for env, accepted in REFUSAL_WITHOUT_AFFIRMATION:
            with self.subTest(env=env):
                self.client_log.unlink(missing_ok=True)
                self.local_log.unlink(missing_ok=True)
                done = self.run_listed(env=env)
                self.assertIn(done.returncode, accepted, done.stderr)
                self.assertEqual(self.local_runs(), 0, done.stderr)
                self.assertNotIn("running it here", done.stderr)

    def test_a_prestart_receipt_runs_it_here_once_with_its_own_record(self):
        done = self.run_listed(env={"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "69"})
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, 1, 1), done.stderr)
        self.assertEqual([(record["step"], record["phase"]) for record in self.records()], [("lint", "lint")])

    def test_a_refusal_status_returned_after_a_cancel_never_runs_here(self):
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            with self.subTest(number=number):
                for suffix in (".ready", ".signal"):
                    pathlib.Path(f"{self.client_log}{suffix}").unlink(missing_ok=True)
                process = self.spawn(
                    "demo", "lint", "lint", "--", *LINT,
                    env={"CLIENT_WAIT": "1", "CLIENT_MARKER": "prestart\n", "CLIENT_STOP_EXIT": "69"},
                    cwd=self.service, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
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
        process = self.spawn(
            "demo", "lint", "lint", "--", *LINT,
            env={"CLIENT_WAIT": "1"}, cwd=self.service, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(process.kill)
        wait_for(lambda: os.path.exists(f"{self.client_log}.ready"))
        process.send_signal(signal.SIGTERM)
        self.assertIn(process.wait(timeout=40), (128 + signal.SIGTERM, -signal.SIGTERM))
        self.assertEqual((pathlib.Path(f"{self.client_log}.signal").read_text(), self.local_runs()), (str(int(signal.SIGTERM)), 0))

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
        def children():
            try:
                return pathlib.Path(f"/proc/{process.pid}/task/{process.pid}/children").read_text().split()
            except OSError:
                return []

        wait_for(lambda: bool(children()))
        return int(children()[0])

    @staticmethod
    def is_exec_scheduler(cmdline, script):
        argv = cmdline.rstrip(b"\0").split(b"\0")
        wanted = os.fsencode(script)
        return any(argument == wanted and following == b"run" for argument, following in zip(argv, argv[1:]))

    def test_the_readiness_identity_rejects_the_pre_exec_helper_and_accepts_only_the_exec_d_scheduler(self):
        script = str(self.tree / "bin" / "ai-setup-ci")
        helper = ["python3", "-IS", str(self.tree / "skills/prove/scripts/local-gate"), "demo", "lint", "lint", "--", *LINT]
        scheduler = ["python3", "-IS", script, "run", "--project", "demo", "--", *LINT]
        misplaced = ["python3", "-IS", script, "--project", "demo", "run"]
        other = ["python3", "-IS", "/elsewhere/bin/ai-setup-ci", "run"]

        def encoded(argv):
            return b"\0".join(os.fsencode(item) for item in argv) + b"\0"

        self.assertEqual(
            [self.is_exec_scheduler(encoded(argv), script) for argv in (helper, scheduler, misplaced, other)],
            [False, True, False, False],
        )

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

    def test_a_writable_directory_holding_the_list_keeps_the_gate_here(self):
        directory = self.gates_config.parent
        self.addCleanup(directory.chmod, 0o755)
        for mode in (0o777, 0o1777, 0o1775):
            with self.subTest(mode=oct(mode)):
                directory.chmod(mode)
                self.assert_stays()
        directory.chmod(0o755)
        self.client_log.unlink(missing_ok=True)
        done = self.run_listed()
        self.assertEqual((done.returncode, len(self.dispatches())), (0, 1), done.stderr)

    def test_a_symlinked_list_whose_own_directory_is_writable_keeps_the_gate_here(self):
        store = self.tmp / "store"
        store.mkdir()
        store.chmod(0o755)
        real = store / "gates.json"
        real.write_text(self.gates_config.read_text())
        real.chmod(0o644)
        self.gates_config.unlink()
        self.gates_config.symlink_to(real)
        done = self.run_listed()
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, 1, 0), done.stderr)
        directory = self.gates_config.parent
        self.addCleanup(directory.chmod, 0o755)
        directory.chmod(0o1777)
        self.assert_stays()

    def test_every_cgo_variable_keeps_the_gate_here_unless_listed_exactly(self):
        for name in ("CGO_CFLAGS_DISALLOW", "CGO_LDFLAGS_ALLOW", "CGO_CPPFLAGS"):
            with self.subTest(name=name):
                self.assert_stays(env={name: "x"})
        self.configure([{**LISTED, "env": {"GOWORK": "off", "CGO_CFLAGS_DISALLOW": "y"}}])
        self.assert_stays(env={"CGO_CFLAGS_DISALLOW": "x"})
        self.client_log.unlink(missing_ok=True)
        done = self.run_listed(env={"CGO_CFLAGS_DISALLOW": "y"})
        self.assertEqual((done.returncode, len(self.dispatches())), (0, 1), done.stderr)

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
            env=dict(self.env, **(env or {})), cwd=self.service, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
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
        marker = pathlib.Path(self.dispatches()[0]["argv"][5])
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

                scheduler_script = str(self.tree / "bin" / "ai-setup-ci")

                def handling():
                    try:
                        before = pathlib.Path(f"/proc/{scheduler}/cmdline").read_bytes()
                        status = pathlib.Path(f"/proc/{scheduler}/status").read_text()
                        after = pathlib.Path(f"/proc/{scheduler}/cmdline").read_bytes()
                    except OSError:
                        return True
                    if not (self.is_exec_scheduler(before, scheduler_script) and before == after):
                        return False
                    caught = next(int(line.split()[1], 16) for line in status.splitlines() if line.startswith("SigCgt:"))
                    return bool(caught >> (signal.SIGTERM - 1) & 1)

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
            env=self.env, cwd=self.service, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual((done.returncode, self.dispatches(), self.local_runs()), (0, [], 1), done.stderr)


STAGE_LINT = ("golangci-lint", "run", "./...")
OUTER = (
    sys.executable, "-c",
    "import os,subprocess,sys\nos.chdir('../svc')\nsys.exit(subprocess.call(['golangci-lint','run','./...']))",
)
TOOL_STAND_IN = textwrap.dedent(
    """\
    #!/bin/sh
    printf 'x' >>"$LOCAL_LOG"
    printf '%s|%s\\n' "$PWD" "$*" >>"$LOCAL_LOG.detail"
    exit "${TOOL_EXIT:-0}"
    """
)
ENTRY = {"project": "demo", "job": "lint-only", "phase": "lint", "gate": "demo-lint-svc", "argv": list(STAGE_LINT), "cwd": "svc", "env": {}}
STAGE_ENTRY = {"project": "demo", "job": "lint-only", "phase": "lint", "cwd": "ci", "tool": "golangci-lint"}


class StageBase(RemoteCase):
    def setUp(self):
        super().setUp()
        bins = self.tmp / "path"
        bins.mkdir()
        self.real_tool = bins / "golangci-lint"
        self.real_tool.write_text(TOOL_STAND_IN)
        self.real_tool.chmod(0o755)
        self.bins = bins
        self.env.update(PATH=f"{bins}{os.pathsep}{self.env['PATH']}")
        (self.checkout / "ci").mkdir()
        (self.checkout / "svc").mkdir()
        self.wrapper_dir = self.stage_bin / "golangci-lint"
        self.wrapper_dir.mkdir(parents=True)
        wrapper = self.wrapper_dir / "golangci-lint"
        wrapper.write_text(
            textwrap.dedent(
                f"""\
                #!/bin/sh
                D={str(self.wrapper_dir)!r}
                new=""
                IFS=:
                for part in $PATH; do
                  [ "$part" = "$D" ] || new="${{new:+$new:}}$part"
                done
                unset IFS
                PATH=$new
                export PATH
                exec "$AI_SETUP_CI_STAGE_HELPER" demo lint-only lint -- golangci-lint "$@"
                """
            )
        )
        wrapper.chmod(0o755)
        self.write_stages([STAGE_ENTRY])
        self.write_gates([ENTRY])

    def write(self, path, content):
        path.write_text(content if isinstance(content, str) else json.dumps(content))
        path.chmod(0o644)

    def write_stages(self, content):
        self.write(self.stages_config, content)

    def write_gates(self, content):
        self.write(self.gates_config, content)

    def run_outer(self, command=OUTER, labels=("demo", "lint-only", "lint"), env=None, cwd=None, flags=()):
        return self.run_gate(command, labels=labels, env=env, cwd=cwd or self.checkout / "ci", flags=flags)

    def child_view(self, **kwargs):
        script = "import os,json; print(json.dumps([os.environ.get('PATH'), os.environ.get('AI_SETUP_CI_STAGE_HELPER'), os.environ.get('AI_SETUP_CI_STAGE_ROOT')]))"
        done = self.run_outer((sys.executable, "-c", script), **kwargs)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def assert_unstaged(self, **kwargs):
        path, helper, root = self.child_view(**kwargs)
        self.assertEqual((helper, root), (None, None), kwargs)
        self.assertNotIn(str(self.wrapper_dir), path, kwargs)

    def stage_call(self, cwd, env=None, command=STAGE_LINT, parent=True, helper=True, root=None, labels=("demo", "lint-only", "lint"), binding="demo lint-only lint golangci-lint"):
        extra = {}
        if parent:
            extra.update(AI_SETUP_CI_PARENT=RUN_A, AI_SETUP_CI_JOB_RUN=RUN_B)
        if helper:
            extra.update(AI_SETUP_CI_STAGE_HELPER=str(self.stage_helper.resolve()), AI_SETUP_CI_STAGE_ROOT=root or str(self.checkout.resolve()), AI_SETUP_CI_STAGE_BINDING=binding)
        merged = dict(self.env)
        merged.update(extra)
        merged.update(env or {})
        merged = {k: v for k, v in merged.items() if v is not None}
        return subprocess.run(
            [str(self.stage_helper), *labels, "--", *command], env=merged, cwd=cwd, capture_output=True, text=True, timeout=60
        )

    def local_detail(self):
        return pathlib.Path(f"{self.local_log}.detail").read_text() if pathlib.Path(f"{self.local_log}.detail").exists() else ""

    def stage_outcome(self, env, binding="demo lint-only lint golangci-lint"):
        self.local_log.unlink(missing_ok=True)
        self.client_log.unlink(missing_ok=True)
        done = self.stage_call(self.checkout / "svc", env=env, binding=binding)
        self.assertEqual(done.returncode, 0, done.stderr)
        return len(self.dispatches()), self.local_runs()


class StageTests(StageBase):
    def test_the_matching_tool_runs_remote_once_under_one_slot_and_one_record(self):
        done = self.run_outer()
        self.assertEqual((done.returncode, done.stdout), (0, "remote output\n"), done.stderr)
        (call,) = self.dispatches()
        self.assertEqual(call["argv"][:4], ["--root", str(self.checkout.resolve()), "--gate", "demo-lint-svc"])
        self.assertEqual(len(call["argv"]), 6)
        self.assertEqual(self.local_runs(), 0)
        self.assertEqual([record["step"] for record in self.records()], ["lint-only"])

    def test_the_child_sees_the_prefix_and_both_variables_only_when_staged(self):
        path, helper, root = self.child_view()
        self.assertEqual(path.split(os.pathsep)[0], str(self.wrapper_dir))
        self.assertEqual((helper, root), (str(self.stage_helper.resolve()), str(self.checkout.resolve())))
        self.assertEqual(path.split(os.pathsep, 1)[1], self.env["PATH"])

    def test_exit_status_passes_through_and_nothing_reruns(self):
        for code in ("1", "3", "69", "70"):
            with self.subTest(code=code):
                self.client_log.unlink(missing_ok=True)
                done = self.run_outer(env={"CLIENT_EXIT": code})
                self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (int(code), 1, 0), done.stderr)

    def test_a_prestart_without_the_refusal_status_or_a_cancelled_receipt_never_runs_here(self):
        for env, accepted in REFUSAL_WITHOUT_AFFIRMATION:
            with self.subTest(env=env):
                self.client_log.unlink(missing_ok=True)
                self.local_log.unlink(missing_ok=True)
                done = self.run_outer(env=env)
                self.assertIn(done.returncode, accepted, done.stderr)
                self.assertEqual(self.local_runs(), 0, done.stderr)
                self.assertNotIn("running it here", done.stderr)

    def test_a_prestart_receipt_runs_the_real_tool_here_with_cwd_and_arguments(self):
        done = self.run_outer(env={"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "69", "TOOL_EXIT": "0"})
        self.assertEqual((done.returncode, self.local_runs(), len(self.dispatches())), (0, 1, 1), done.stderr)
        self.assertEqual(self.local_detail(), f"{self.checkout.resolve() / 'svc'}|run ./...\n")
        self.assertEqual([record["step"] for record in self.records()], ["lint-only"])

    def test_a_term_after_the_first_freeze_of_a_refused_stage_never_runs_the_tool(self):
        self.term_pending_after_the_first_freeze(1)
        done = self.run_outer(env={"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "69", "TOOL_EXIT": "0"})
        self.assertIn(done.returncode, (143, -signal.SIGTERM, 241), done.stderr)
        self.assertEqual((len(self.dispatches()), self.local_runs()), (1, 0), done.stderr)
        self.assertNotIn("running it here", done.stderr)

    def test_a_term_at_the_stage_fallback_handoff_never_runs_the_tool(self):
        self.term_pending_at_the_fallback_handoff(1)
        done = self.run_outer(env={"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "69", "TOOL_EXIT": "0"})
        self.assertIn(done.returncode, (143, -signal.SIGTERM, 241), done.stderr)
        self.assertEqual((len(self.dispatches()), self.local_runs()), (1, 0), done.stderr)

    def test_a_failure_after_the_stage_client_started_never_runs_the_tool(self):
        self.fail_after_the_spawn()
        done = self.run_outer(env={"CLIENT_WAIT": "1"})
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (70, 1, 0), done.stderr)
        self.assertNotIn("running it here", done.stderr)
        self.assert_client_stopped_once()

    def test_a_failure_to_start_the_stage_client_runs_the_tool_here_once_unless_a_signal_arrived(self):
        self.inject(SPAWN_FAILURE, SPAWN_FAILS_HERE, replace=True)
        done = self.run_outer(env={"TOOL_EXIT": "0"})
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, 0, 1), done.stderr)
        self.local_log.unlink(missing_ok=True)
        self.inject(SIGNAL_AFTER_HANDLERS, KILL_SELF)
        done = self.run_outer(env={"TOOL_EXIT": "0"})
        self.assertIn(done.returncode, (143, -signal.SIGTERM, 241), done.stderr)
        self.assertEqual((len(self.dispatches()), self.local_runs()), (0, 0), done.stderr)

    def test_the_local_tools_exit_status_is_the_gates(self):
        done = self.run_outer(env={"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "69", "TOOL_EXIT": "7"})
        self.assertEqual((done.returncode, self.local_runs()), (7, 1), done.stderr)

    def test_a_status_without_a_receipt_never_runs_the_tool(self):
        for marker, code, expected in (("", "0", 70), ("", "69", 69), ("other\n", "0", 70)):
            with self.subTest(marker=marker, code=code):
                done = self.run_outer(env={"CLIENT_MARKER": marker, "CLIENT_EXIT": code})
                self.assertEqual((done.returncode, self.local_runs()), (expected, 0), done.stderr)

    def test_a_refusal_status_returned_after_a_cancel_never_runs_here(self):
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            with self.subTest(number=number):
                for suffix in (".ready", ".signal"):
                    pathlib.Path(f"{self.client_log}{suffix}").unlink(missing_ok=True)
                process = self.spawn(
                    "demo", "lint-only", "lint", "--", *OUTER,
                    env={"CLIENT_WAIT": "1", "CLIENT_MARKER": "prestart\n", "CLIENT_STOP_EXIT": "69"},
                    cwd=self.checkout / "ci", stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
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

    def test_a_cancel_reaches_the_client_and_never_runs_the_tool(self):
        process = self.spawn(
            "demo", "lint-only", "lint", "--", *OUTER,
            env={"CLIENT_WAIT": "1"}, cwd=self.checkout / "ci", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(process.kill)
        wait_for(lambda: os.path.exists(f"{self.client_log}.ready"))
        process.send_signal(signal.SIGTERM)
        process.wait(timeout=40)
        wait_for(lambda: os.path.exists(f"{self.client_log}.signal"))
        self.assertEqual((pathlib.Path(f"{self.client_log}.signal").read_text(), self.local_runs()), (str(int(signal.SIGTERM)), 0))

    def test_a_bypass_set_inside_the_outer_gate_keeps_the_tool_here(self):
        for name, value in (("CI", "true"), ("CI", ""), ("GITHUB_ACTIONS", "true"), ("GITHUB_ACTIONS", "")):
            with self.subTest(name=name, value=value):
                self.assertEqual(self.stage_outcome({name: value}), (0, 1))

    def test_a_ci_variable_exported_by_the_outer_gate_itself_keeps_the_tool_here(self):
        for name in ("CI", "GITHUB_ACTIONS"):
            with self.subTest(name=name):
                self.client_log.unlink(missing_ok=True)
                self.local_log.unlink(missing_ok=True)
                command = (*OUTER[:-1], OUTER[-1].replace("os.chdir", f"os.environ[{name!r}]='true'\nos.chdir"))
                done = self.run_outer(command)
                self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, 0, 1), done.stderr)

    def test_opt_out_and_overrides_set_inside_the_outer_gate_keep_the_tool_here(self):
        for env in (
            {"AI_SETUP_LOCAL_GATE": "off"},
            {"AI_SETUP_LOCAL_GATE": ""},
            {"AI_SETUP_LOCAL_GATE": None},
            {"AI_SETUP_LOCAL_GATE_CPUS": "2"},
            {"AI_SETUP_LOCAL_GATE_MEMORY": "1G"},
            {"AI_SETUP_LOCAL_GATE_SCHEDULE": "off"},
            {"AI_SETUP_CI_WORKERS": ""},
        ):
            with self.subTest(env=env):
                self.assertEqual(self.stage_outcome(env), (0, 1))

    def test_empty_overrides_do_not_block_the_hand_off(self):
        self.assertEqual(self.stage_outcome({"AI_SETUP_LOCAL_GATE_CPUS": "", "AI_SETUP_LOCAL_GATE_MEMORY": ""}), (1, 0))

    def test_entries_that_differ_only_in_cwd_hand_off_the_one_under_the_root(self):
        (self.checkout / "other").mkdir()
        self.write_gates([ENTRY, {**ENTRY, "gate": "demo-lint-other", "cwd": "other"}])
        done = self.run_outer()
        self.assertEqual((done.returncode, self.local_runs()), (0, 0), done.stderr)
        self.assertEqual([call["argv"][3] for call in self.dispatches()], ["demo-lint-svc"])

    def test_a_foreign_owned_symlink_in_the_wrapper_path_is_not_injected(self):
        store = self.tmp / "store-copy"
        self.wrapper_dir.rename(store)
        self.stage_bin.rmdir()
        self.stage_bin.symlink_to(self.tmp)
        (self.tmp / "golangci-lint").symlink_to(store)
        link = self.stage_bin
        launcher = textwrap.dedent(
            """\
            import os, runpy, sys
            real = os.lstat
            link = sys.argv[1]
            def lstat(path, *args, **kwargs):
                result = real(path, *args, **kwargs)
                if os.fspath(path) == link:
                    fields = list(result)
                    fields[4] = os.geteuid() + 4242
                    return os.stat_result(fields)
                return result
            os.lstat = lstat
            gate = sys.argv[2]
            sys.argv = [gate, *sys.argv[3:]]
            runpy.run_path(gate, run_name="__main__")
            """
        )
        script = "import os,json; print(json.dumps([os.environ.get('PATH'), os.environ.get('AI_SETUP_CI_STAGE_HELPER')]))"
        for foreign in (False, True):
            with self.subTest(foreign=foreign):
                prefix = [sys.executable, "-c", launcher if foreign else "import runpy,sys\ngate=sys.argv[2]\nsys.argv=[gate,*sys.argv[3:]]\nrunpy.run_path(gate, run_name='__main__')", str(link), str(self.gate_path())]
                done = subprocess.run(
                    [*prefix, "demo", "lint-only", "lint", "--", sys.executable, "-c", script],
                    env=self.env, cwd=self.checkout / "ci", capture_output=True, text=True, timeout=60,
                )
                self.assertEqual(done.returncode, 0, done.stderr)
                path, helper = json.loads(done.stdout)
                self.assertEqual(path.startswith(str(self.wrapper_dir)), not foreign)
                self.assertEqual(helper is None, foreign)

    def composed_fallback(self, outer_marker, outer_exit, tool_exit="0"):
        script = (
            "import os,subprocess,sys\n"
            "open(os.environ['VIEW'],'w').write(repr([os.environ['PATH'], os.environ.get('AI_SETUP_CI_STAGE_HELPER'), os.environ.get('AI_SETUP_CI_STAGE_BINDING')]))\n"
            "os.chdir('../svc')\n"
            "sys.exit(subprocess.call(['golangci-lint','run','./...']))"
        )
        command = (sys.executable, "-c", script)
        client_source = CLIENT.replace(
            'write(os.environ.get("CLIENT_MARKER", "dispatched\\n"))',
            f'write({outer_marker!r} if sys.argv[4] == "demo-outer" else "dispatched\\n")',
        ).replace(
            'sys.exit(int(os.environ.get("CLIENT_EXIT", "0")))',
            f'sys.exit({outer_exit} if sys.argv[4] == "demo-outer" else 7)',
        )
        self.client.write_text(f"{self.client.read_text().splitlines()[0]}\n{client_source}")
        self.write_gates([ENTRY, {**ENTRY, "gate": "demo-outer", "cwd": "ci", "argv": list(command)}])
        view = self.tmp / "view"
        done = self.run_outer(command, env={"VIEW": str(view), "TOOL_EXIT": tool_exit})
        return done, eval(view.read_text()) if view.exists() else None

    def test_an_ordinary_gate_that_falls_back_stays_local_without_staging_or_redispatch(self):
        for outer_exit in ("69",):
            for tool_exit in ("0", "7"):
                with self.subTest(outer_exit=outer_exit, tool_exit=tool_exit):
                    self.client_log.unlink(missing_ok=True)
                    self.local_log.unlink(missing_ok=True)
                    for path in self.store.glob("*.json"):
                        path.unlink()
                    done, view = self.composed_fallback("prestart\n", outer_exit, tool_exit)
                    self.assertEqual([call["argv"][3] for call in self.dispatches()], ["demo-outer"], done.stderr)
                    self.assertEqual((done.returncode, self.local_runs()), (int(tool_exit), 1), done.stderr)
                    self.assertEqual(done.stderr.count("running it here"), 1, done.stderr)
                    self.assertEqual([(record["step"], record["exit_code"]) for record in self.records()], [("lint-only", int(tool_exit))])
                    self.assertEqual(view, [self.env["PATH"], None, None])

    def test_a_stage_only_parent_still_falls_back_on_its_own_inner_prestart(self):
        self.write_gates([ENTRY])
        done = self.run_outer(env={"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "69"})
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, 1, 1), done.stderr)
        self.assertEqual(done.stderr.count("running it here"), 1, done.stderr)
        self.assertEqual([(record["step"], record["exit_code"]) for record in self.records()], [("lint-only", 0)])

    def test_a_tool_that_does_not_match_runs_here(self):
        for command in (("golangci-lint", "run"), ("golangci-lint", "run", "./...", "-v"), ("golangci-lint", "version")):
            with self.subTest(command=command):
                self.local_log.unlink(missing_ok=True)
                done = self.stage_call(self.checkout / "svc", command=command)
                self.assertEqual((done.returncode, self.local_runs(), self.dispatches()), (0, 1, []), done.stderr)

    def test_the_same_names_in_a_foreign_checkout_run_here(self):
        other = self.tmp / "foreign"
        (other / "svc").mkdir(parents=True)
        (other / ".git").write_text("x\n")
        done = self.stage_call(other / "svc")
        self.assertEqual((done.returncode, self.local_runs(), self.dispatches()), (0, 1, []), done.stderr)

    def test_a_forged_or_incomplete_stage_environment_runs_here(self):
        for kwargs in (
            {"parent": False},
            {"helper": False},
            {"root": str(self.tmp)},
            {"root": str(self.checkout / "svc")},
            {"env": {"AI_SETUP_CI_STAGE_HELPER": str(self.real_tool)}},
            {"env": {"GOFLAGS": "-x"}},
            {"env": {"AI_SETUP_LOCAL_GATE": None}},
            {"env": {"AI_SETUP_CI_WORKERS": None}},
            {"env": {"AI_SETUP_LOCAL_GATE_SCHEDULE": "off"}},
            {"env": {"AI_SETUP_LOCAL_GATE_CPUS": "1"}},
            {"labels": ("other", "lint-only", "lint")},
            {"labels": ("demo", "lint-only", "test")},
        ):
            with self.subTest(**{k: str(v) for k, v in kwargs.items()}):
                self.local_log.unlink(missing_ok=True)
                done = self.stage_call(self.checkout / "svc", **kwargs)
                self.assertEqual((done.returncode, self.local_runs(), self.dispatches()), (0, 1, []), (kwargs, done.stderr))

    def test_the_helper_never_loops_through_the_wrapper(self):
        path = os.pathsep.join([str(self.bins), str(self.wrapper_dir), self.env["PATH"]])
        done = self.stage_call(self.checkout / "svc", env={"PATH": path, "AI_SETUP_LOCAL_GATE": None})
        self.assertEqual((done.returncode, self.local_runs()), (0, 1), done.stderr)
        only_wrapper = self.stage_call(self.checkout / "svc", env={"PATH": str(self.wrapper_dir), "AI_SETUP_LOCAL_GATE": None})
        self.assertEqual(only_wrapper.returncode, 127, only_wrapper.stderr)

    def test_a_missing_real_tool_after_the_wrapper_is_127(self):
        self.real_tool.unlink()
        done = self.stage_call(self.checkout / "svc", env={"AI_SETUP_LOCAL_GATE": None, "PATH": f"{self.wrapper_dir}{os.pathsep}/nonexistent"})
        self.assertEqual(done.returncode, 127, done.stderr)

    def test_ineligible_outer_gates_get_no_prefix_and_no_variables(self):
        heavy = self.tmp / "heavy-gate.sh"
        for kwargs in (
            {"env": {"AI_SETUP_LOCAL_GATE_SCHEDULE": "off"}},
            {"env": {"AI_SETUP_LOCAL_GATE_CPUS": "1"}},
            {"env": {"AI_SETUP_LOCAL_GATE_MEMORY": "1G"}},
            {"env": {"AI_SETUP_CI_WORKERS": None}},
            {"env": {"AI_SETUP_CI_STAGE_ROOT": "/tmp", "AI_SETUP_CI_STAGE_HELPER": "/tmp/x", "AI_SETUP_LOCAL_GATE_SCHEDULE": "off"}},
            {"flags": ("--cpus", "1")},
            {"labels": ("demo", "lint-only", "test")},
            {"labels": ("other", "lint-only", "lint")},
            {"labels": ("demo", "other", "lint")},
            {"cwd": self.checkout},
        ):
            with self.subTest(**{k: str(v) for k, v in kwargs.items()}):
                self.assert_unstaged(**kwargs)
        self.assertFalse(heavy.exists())

    def test_a_heavy_gate_outer_gets_no_prefix(self):
        heavy = self.tmp / "heavy-gate.sh"
        heavy.write_text('#!/bin/sh\n"$@"\nexit $?\n')
        heavy.chmod(0o755)
        script = "import os; print(os.environ.get('AI_SETUP_CI_STAGE_ROOT'))"
        done = subprocess.run(
            [str(heavy), *self.gate_argv(self.tree, "demo", "lint-only", "lint", "--", sys.executable, "-c", script)],
            env=self.env, cwd=self.checkout / "ci", capture_output=True, text=True, timeout=60,
        )
        self.assertEqual((done.returncode, done.stdout), (0, "None\n"), done.stderr)

    def test_inherited_stage_variables_are_dropped_from_an_ordinary_child(self):
        path, helper, root = self.child_view(env={"AI_SETUP_CI_STAGE_ROOT": "/tmp", "AI_SETUP_CI_STAGE_HELPER": "/tmp/x", "AI_SETUP_CI_WORKERS": None})
        self.assertEqual((helper, root), (None, None))

    def test_bad_stage_configs_are_ignored_whole_and_silently(self):
        for content in (
            "not json", "{}", [], [STAGE_ENTRY, {**STAGE_ENTRY, "cwd": "ci"}],
            [{**STAGE_ENTRY, "extra": 1}], [{**STAGE_ENTRY, "tool": "../x"}], [{**STAGE_ENTRY, "tool": "a/b"}],
            [{**STAGE_ENTRY, "cwd": "../ci"}], [{**STAGE_ENTRY, "phase": "deploy"}], [{**STAGE_ENTRY, "cwd": 1}],
            [STAGE_ENTRY] * 33, '[{"project":"a","project":"a"}]', "[" * 4000,
            json.dumps([STAGE_ENTRY]) + " " * 16384,
        ):
            with self.subTest(content=str(content)[:60]):
                self.write_stages(content)
                self.assert_unstaged()

    def test_untrusted_or_missing_pieces_leave_the_gate_unstaged(self):
        self.stages_config.chmod(0o664)
        self.assert_unstaged()
        self.stages_config.chmod(0o644)
        wrapper = self.wrapper_dir / "golangci-lint"
        wrapper.chmod(0o775)
        self.assert_unstaged()
        wrapper.chmod(0o755)
        wrapper.rename(self.wrapper_dir / "other")
        self.assert_unstaged()
        (self.wrapper_dir / "other").rename(wrapper)
        self.stage_helper.chmod(0o775)
        self.assert_unstaged()
        self.stage_helper.chmod(0o755)
        self.stage_helper.rename(self.stage_helper.with_name("moved"))
        self.assert_unstaged()
        self.stage_helper.with_name("moved").rename(self.stage_helper)
        self.client.chmod(0o644)
        self.assert_unstaged()
        self.client.chmod(0o755)
        self.real_tool.unlink()
        bare = str(pathlib.Path(sys.executable).parent)
        if shutil.which("golangci-lint", path=bare):
            self.skipTest("the interpreter directory holds the tool")
        self.assert_unstaged(env={"PATH": bare})

    def test_an_entry_whose_checkout_does_not_resolve_leaves_the_gate_unstaged(self):
        self.write_stages([{**STAGE_ENTRY, "cwd": ""}])
        self.assert_unstaged()
        self.write_stages([STAGE_ENTRY])
        (self.checkout / "ci" / ".git").write_text("x\n")
        self.assert_unstaged()
        (self.checkout / "ci" / ".git").unlink()
        (self.checkout / ".git").unlink()
        self.assert_unstaged()

    def test_a_store_style_symlinked_wrapper_directory_is_accepted(self):
        store = self.tmp / "store-copy"
        self.wrapper_dir.rename(store)
        self.stage_bin.rmdir()
        self.stage_bin.symlink_to(self.tmp)
        (self.tmp / "golangci-lint").symlink_to(store)
        self.assertEqual(self.child_view()[0].split(os.pathsep)[0], str(self.wrapper_dir))
        done = self.run_outer()
        self.assertEqual((done.returncode, done.stdout, self.local_runs()), (0, "remote output\n", 0), done.stderr)

    def test_an_older_install_without_the_stage_helper_never_stages(self):
        self.stage_helper.unlink()
        self.assert_unstaged()
        done = self.run_outer(env={"CLIENT_MARKER": "prestart\n"})
        self.assertEqual((done.returncode, self.local_runs(), self.dispatches()), (0, 1, []), done.stderr)

    def test_a_listed_outer_gate_is_still_routed_whole_before_any_stage(self):
        self.write_gates([ENTRY, {**ENTRY, "gate": "demo-outer", "cwd": "ci", "argv": list(OUTER)}])
        done = self.run_outer()
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, 1, 0), done.stderr)
        self.assertEqual(self.dispatches()[0]["argv"][3], "demo-outer")

    def test_duplicate_tools_or_conflicting_cwds_for_one_outer_gate_stage_nothing(self):
        other = {**STAGE_ENTRY, "tool": "eslint"}
        for entries in (
            [STAGE_ENTRY, {**STAGE_ENTRY, "cwd": "svc"}],
            [STAGE_ENTRY, {**other, "cwd": "svc"}],
            [STAGE_ENTRY, other, STAGE_ENTRY],
            [STAGE_ENTRY, other, {**other, "cwd": "ci/"}],
        ):
            with self.subTest(entries=entries):
                self.write_stages(entries)
                self.assert_unstaged()

    def test_a_stage_call_must_use_the_tool_its_entry_names(self):
        other = self.bins / "eslint"
        other.write_text(TOOL_STAND_IN)
        other.chmod(0o755)
        done = self.stage_call(self.checkout / "svc", command=("eslint", "run", "./..."))
        self.assertEqual((done.returncode, self.dispatches()), (0, []), done.stderr)

    def test_a_second_tool_is_bound_to_its_own_outer_gate_only(self):
        second = self.stage_bin / "eslint"
        second.mkdir()
        (second / "eslint").write_text((self.wrapper_dir / "golangci-lint").read_text().replace("golangci-lint", "eslint").replace("lint-only lint", "verify-fast test"))
        (second / "eslint").chmod(0o755)
        shim = self.bins / "eslint"
        shim.write_text(TOOL_STAND_IN)
        shim.chmod(0o755)
        self.write_stages([STAGE_ENTRY, {"project": "demo", "job": "verify-fast", "phase": "test", "cwd": "ci", "tool": "eslint"}])
        path, _, _ = self.child_view()
        self.assertEqual(path.split(os.pathsep)[0], str(self.wrapper_dir))
        self.assertNotIn(str(second), path)
        done = self.run_outer((sys.executable, "-c", "import os;print(os.environ['PATH'])"), labels=("demo", "verify-fast", "test"))
        self.assertEqual(done.stdout.split(os.pathsep)[0].strip(), str(second), done.stderr)
        self.assertNotIn(str(self.wrapper_dir), done.stdout)

    def test_an_outer_verify_gate_hands_off_its_inner_lint_step(self):
        self.write_stages([{**STAGE_ENTRY, "job": "verify-fast", "phase": "test"}])
        done = self.run_outer(labels=("demo", "verify-fast", "test"))
        self.assertEqual((done.returncode, done.stdout, self.local_runs()), (0, "remote output\n", 0), done.stderr)
        (call,) = self.dispatches()
        self.assertEqual(call["argv"][2:4], ["--gate", "demo-lint-svc"])
        self.assertEqual([record["step"] for record in self.records()], ["verify-fast"])

    def test_the_outer_binding_is_not_the_inner_label_pair(self):
        self.write_stages([{**STAGE_ENTRY, "job": "verify-fast", "phase": "test"}])
        self.assert_unstaged(labels=("demo", "lint-only", "lint"))
        for binding in ("demo lint-only lint golangci-lint", "demo verify-full test golangci-lint", "demo verify-fast test eslint", "demo verify-fast test", ""):
            with self.subTest(binding=binding):
                done = self.stage_call(self.checkout / "svc", binding=binding)
                self.assertEqual((done.returncode, self.local_runs(), self.dispatches()), (0, 1, []), done.stderr)
                self.local_log.unlink(missing_ok=True)
        done = self.stage_call(self.checkout / "svc", binding="demo verify-fast test golangci-lint")
        self.assertEqual((done.returncode, done.stdout, len(self.dispatches())), (0, "remote output\n", 1), done.stderr)

    def test_a_foreign_checkout_with_a_valid_binding_runs_here(self):
        other = self.tmp / "foreign"
        (other / "svc").mkdir(parents=True)
        (other / ".git").write_text("x\n")
        done = self.stage_call(other / "svc", binding="demo lint-only lint golangci-lint")
        self.assertEqual((done.returncode, self.local_runs(), self.dispatches()), (0, 1, []), done.stderr)

    def test_a_sibling_without_the_capability_prevents_injection(self):
        for body in ("#!/bin/sh\nexit 2\n", "#!/bin/sh\necho stage-v0\n", "#!/bin/sh\necho stage-v1\nexit 3\n"):
            with self.subTest(body=body):
                self.stage_helper.write_text(body)
                self.stage_helper.chmod(0o755)
                self.assert_unstaged()
                done = self.run_outer(env={"CLIENT_MARKER": "prestart\n"})
                self.assertEqual((done.returncode, self.local_runs(), self.dispatches()), (0, 1, []), done.stderr)
                self.local_log.unlink(missing_ok=True)

    def test_a_sibling_is_probed_without_python_on_the_default_path(self):
        shutil.copy2(STAGE, self.stage_helper)
        bare = f"{self.bins}{os.pathsep}/nonexistent"
        self.assertIsNone(shutil.which("python3", path=bare))
        child = self.child_view(env={"PATH": bare})
        self.assertEqual(child[1], str(self.stage_helper.resolve()))
        self.assertEqual(child[0].split(os.pathsep)[0], str(self.wrapper_dir))
        done = self.run_outer(env={"PATH": bare})
        self.assertEqual((done.returncode, done.stdout, self.local_runs()), (0, "remote output\n", 0), done.stderr)


    def test_a_missing_interpreter_runs_the_real_tool_through_the_sibling(self):
        shutil.copy2(STAGE, self.stage_helper)
        done = self.stage_call(self.checkout / "svc", env={"AI_SETUP_CI_STAGE_PYTHON": "/nonexistent/python", "PATH": str(self.bins)})
        self.assertEqual((done.returncode, self.local_runs(), self.dispatches()), (0, 1, []), done.stderr)
        done = subprocess.run([str(self.stage_helper), "--capability"], capture_output=True, text=True, env={"PATH": str(self.bins)})
        self.assertNotEqual(done.returncode, 0)

    def test_a_new_sibling_with_an_old_local_gate_reports_no_capability(self):
        old = self.stage_helper.parent / "local-gate"
        text = old.read_text().replace('if arguments[:1] == [STAGE_FLAG]:', 'if False:')
        old.write_text(text)
        done = subprocess.run([str(self.stage_helper), "--capability"], capture_output=True, text=True, env=self.env)
        self.assertNotEqual((done.returncode, done.stdout), (0, "stage-v1\n"))
        self.assert_unstaged()

    def test_go_variables_that_only_move_caches_do_not_block_but_outcome_ones_do(self):
        for name in ("GOCACHE", "GOMODCACHE", "GOPATH", "GOBIN", "GOTMPDIR", "GOMAXPROCS", "GOGC", "GOMEMLIMIT"):
            with self.subTest(name=name):
                self.assertEqual(self.stage_outcome({name: "/x"}), (1, 0))
        for name in ("GOFLAGS", "GOTOOLCHAIN", "GOENV", "GOVCS", "GOAUTH", "GOPROXY", "GOWORK", "GOROOT", "GODEBUG", "GOEXPERIMENT", "GOLANGCI_LINT_VERSION"):
            with self.subTest(name=name):
                self.assertEqual(self.stage_outcome({name: "x"}), (0, 1))

    def test_an_outcome_variable_listed_with_its_exact_value_still_stages(self):
        self.write_gates([{**ENTRY, "env": {"GOTOOLCHAIN": "local", "GOWORK": None}}])
        self.assertEqual(self.stage_outcome({"GOTOOLCHAIN": "local"}), (1, 0))
        self.assertEqual(self.stage_outcome({"GOTOOLCHAIN": "go1.99"}), (0, 1))
        self.assertEqual(self.stage_outcome({"GOTOOLCHAIN": "local", "GOWORK": "off"}), (0, 1))


class StageAlternateTests(StageBase):
    def setUp(self):
        super().setUp()
        self.write_gates([{**ENTRY, "env": {"GOWORK": "off"}, "env_alt": ALTERNATE_PROFILE}])

    def test_either_complete_profile_stages_and_a_blend_stays_local(self):
        for env in ({"GOWORK": "off"}, ALTERNATE_VALUES):
            with self.subTest(env=str(env)):
                self.assertEqual(self.stage_outcome(env), (1, 0))
        for env in (
            {},
            {"GOWORK": "off", "CC": "alt-cc"},
            {"GOWORK": "off", **{k: v for k, v in ALTERNATE_VALUES.items() if v}},
            {"CC": "alt-cc", "CXX": "alt-cxx"},
            {"CC": "alt-cc", "LD_LIBRARY_PATH": "/alt/lib"},
            {**ALTERNATE_VALUES, "CC": "other-cc"},
            {**ALTERNATE_VALUES, "GOFLAGS": "-x"},
            {**ALTERNATE_VALUES, "CGO_ENABLED": "1"},
        ):
            with self.subTest(env=str(env)):
                self.assertEqual(self.stage_outcome(env), (0, 1))

    def test_the_bypass_controls_still_win_under_the_alternate_profile(self):
        for extra in (
            {"AI_SETUP_LOCAL_GATE": None},
            {"AI_SETUP_LOCAL_GATE": "off"},
            {"AI_SETUP_LOCAL_GATE_SCHEDULE": "off"},
            {"AI_SETUP_LOCAL_GATE_CPUS": "1"},
            {"AI_SETUP_LOCAL_GATE_MEMORY": "1G"},
            {"AI_SETUP_CI_WORKERS": None},
            {"CI": "1"},
        ):
            with self.subTest(extra=str(extra)):
                self.assertEqual(self.stage_outcome({**ALTERNATE_VALUES, **extra}), (0, 1))

    def test_pkg_config_variables_keep_either_profile_here_unless_listed(self):
        for name in ("PKG_CONFIG", "PKG_CONFIG_PATH", "PKG_CONFIG_LIBDIR", "PKG_CONFIG_SYSROOT_DIR", "PKG_CONFIG_ALLOW_SYSTEM_LIBS"):
            for profile in ({"GOWORK": "off"}, ALTERNATE_VALUES):
                with self.subTest(name=name, profile=str(profile)):
                    self.assertEqual(self.stage_outcome({**profile, name: "x"}), (0, 1))
        self.write_gates([{**ENTRY, "env": {"GOWORK": "off", "PKG_CONFIG_PATH": LONG_PATH}, "env_alt": {**ALTERNATE_PROFILE, "PKG_CONFIG_PATH": ALTERNATE_LONG_PATH}}])
        self.assertEqual(self.stage_outcome({"GOWORK": "off", "PKG_CONFIG_PATH": LONG_PATH}), (1, 0))
        self.assertEqual(self.stage_outcome({**ALTERNATE_VALUES, "PKG_CONFIG_PATH": ALTERNATE_LONG_PATH}), (1, 0))
        self.assertEqual(self.stage_outcome({"GOWORK": "off", "PKG_CONFIG_PATH": ALTERNATE_LONG_PATH}), (0, 1))
        self.assertEqual(self.stage_outcome({**ALTERNATE_VALUES, "PKG_CONFIG_PATH": LONG_PATH}), (0, 1))
        self.assertEqual(self.stage_outcome({"GOWORK": "off"}), (0, 1))

    def test_an_alternate_only_unguarded_variable_never_blends_into_the_primary_profile(self):
        self.write_gates([{**ENTRY, "env": {"GOWORK": "off"}, "env_alt": UNGUARDED_ALTERNATE}])
        for env, expected in (
            ({"GOWORK": "off"}, (1, 0)),
            (UNGUARDED_ALTERNATE_VALUES, (1, 0)),
            ({"GOWORK": "off", "NIX_CFLAGS_COMPILE": "-O2"}, (0, 1)),
            ({"GOWORK": "off", "NIX_CFLAGS_COMPILE": ""}, (0, 1)),
            ({**UNGUARDED_ALTERNATE_VALUES, "GOWORK": "off"}, (0, 1)),
            ({**UNGUARDED_ALTERNATE_VALUES, "NIX_CFLAGS_COMPILE": ""}, (0, 1)),
        ):
            with self.subTest(env=str(env)):
                self.assertEqual(self.stage_outcome(env), expected)
        self.write_gates([{**ENTRY, "env": {"GOWORK": "off"}, "env_alt": {"GOWORK": "off", "NIX_CFLAGS_COMPILE": None}}])
        self.assertEqual(self.stage_outcome({"GOWORK": "off"}), (1, 0))
        self.assertEqual(self.stage_outcome({"GOWORK": "off", "NIX_CFLAGS_COMPILE": ""}), (0, 1))

    def realistic_stage_manifest(self):
        target = {**ENTRY, "env": {"GOWORK": "off"}, "env_alt": {**ALTERNATE_PROFILE, "PYTHONPATH": REALISTIC_PYTHONPATH}}
        return realistic_manifest(target, ENTRY)

    def test_a_realistic_manifest_with_a_long_exact_pythonpath_stages_either_profile_and_nothing_else(self):
        manifest = self.realistic_stage_manifest()
        self.assertTrue(16384 < len(json.dumps(manifest).encode()) < GATES_FILE_LIMIT)
        self.write_gates(manifest)
        drifted = REALISTIC_PYTHONPATH[:-1] + "!"
        for name, env, expected in (
            ("plain", {"GOWORK": "off"}, (1, 0)),
            ("alternate", {**ALTERNATE_VALUES, "PYTHONPATH": REALISTIC_PYTHONPATH}, (1, 0)),
            ("drift", {**ALTERNATE_VALUES, "PYTHONPATH": drifted}, (0, 1)),
            ("missing", dict(ALTERNATE_VALUES), (0, 1)),
            ("blended-primary", {"GOWORK": "off", "PYTHONPATH": REALISTIC_PYTHONPATH}, (0, 1)),
            ("blended-alternate", {**ALTERNATE_VALUES, "GOWORK": "off", "PYTHONPATH": REALISTIC_PYTHONPATH}, (0, 1)),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.stage_outcome(env), expected)

    def test_the_stage_manifest_keeps_its_16384_byte_bound_beside_the_larger_gates_manifest(self):
        listed = {**ENTRY, "env": {"GOWORK": "off"}}
        self.write_gates(padded_to([listed], GATES_FILE_LIMIT))
        self.assertEqual(self.stage_outcome({"GOWORK": "off"}), (1, 0))
        self.write_gates(padded_to([listed], GATES_FILE_LIMIT + 1))
        self.assertEqual(self.stage_outcome({"GOWORK": "off"}), (0, 1))
        self.write_gates([listed])
        for size, staged in ((STAGES_FILE_LIMIT, True), (STAGES_FILE_LIMIT + 1, False)):
            with self.subTest(size=size):
                self.write_stages(padded_to([STAGE_ENTRY], size))
                self.assertEqual(len(self.stages_config.read_bytes()), size)
                if staged:
                    self.assertIsNotNone(self.child_view()[1])
                else:
                    self.assert_unstaged()

    def test_a_term_followed_by_a_supervision_failure_is_delivered_once(self):
        self.log_term_deliveries()
        self.inject(WAIT_FOR_CLIENT, TERM_THEN_FAILURE, replace=True)
        done = self.run_outer(env={"CLIENT_COUNT": "1", "GOWORK": "off"})
        self.assertIn(done.returncode, (143, -signal.SIGTERM, 241), done.stderr)
        self.assertEqual((len(self.dispatches()), self.local_runs()), (1, 0), done.stderr)
        self.assertEqual(self.term_deliveries(), 1, done.stderr)
        self.assertEqual(pathlib.Path(f"{self.client_log}.signals").read_text(), f"{int(signal.SIGTERM)}\n")

    def test_a_malformed_alternate_disables_the_whole_list(self):
        for alternate in (None, [], {}, {"CC": "alt-cc"}, {"GOWORK": "off", "CC": 1}, {"GOWORK": "off", "bad name": "x"}):
            with self.subTest(alternate=str(alternate)):
                self.write_gates([{**ENTRY, "env": {"GOWORK": "off"}, "env_alt": alternate}])
                self.assertEqual(self.stage_outcome({"GOWORK": "off"}), (0, 1))


ESLINT_GATE = {"project": "demo", "job": "test-only", "phase": "test", "gate": "demo-eslint-svc", "argv": ["eslint", "run", "./..."], "cwd": "svc", "env": {}}
BOTH_TOOLS = (
    sys.executable, "-c",
    "import os,subprocess,sys\nos.chdir('../svc')\n"
    "first=subprocess.call(['golangci-lint','run','./...'])\n"
    "second=subprocess.call(['eslint','run','./...'])\n"
    "sys.exit(first or second)",
)
PATH_LOGGING_TOOL = textwrap.dedent(
    """\
    #!/bin/sh
    printf 'x' >>"$LOCAL_LOG"
    printf '%s\\n' "$PATH" >>"$LOCAL_LOG.path"
    exit "${TOOL_EXIT:-0}"
    """
)


class TwoToolStageTests(StageBase):
    def setUp(self):
        super().setUp()
        self.second_dir = self.stage_bin / "eslint"
        self.second_dir.mkdir()
        self.dirs = (self.wrapper_dir, self.second_dir)
        strip = "\n".join(f'  [ "$part" = {str(d)!r} ] && continue' for d in self.dirs)
        for tool, labels, directory in (("golangci-lint", "demo lint-only lint", self.wrapper_dir), ("eslint", "demo test-only test", self.second_dir)):
            (directory / tool).write_text(
                "#!/bin/sh\nnew=\"\"\nIFS=:\nfor part in $PATH; do\n" + strip.replace("&& continue", "&& continue")
                + f'\n  new="${{new:+$new:}}$part"\ndone\nunset IFS\nPATH=$new\nexport PATH\n'
                + f'exec "$AI_SETUP_CI_STAGE_HELPER" {labels} -- {tool} "$@"\n'
            )
            (directory / tool).chmod(0o755)
        shim = self.bins / "eslint"
        shim.write_text(PATH_LOGGING_TOOL)
        shim.chmod(0o755)
        self.write_stages([STAGE_ENTRY, {**STAGE_ENTRY, "tool": "eslint"}])
        self.write_gates([ENTRY, ESLINT_GATE])

    def view(self, **kwargs):
        script = "import os,json; print(json.dumps([os.environ.get('PATH'), os.environ.get('AI_SETUP_CI_STAGE_BINDING')]))"
        done = self.run_outer((sys.executable, "-c", script), **kwargs)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_both_tools_dispatch_from_one_outer_invocation_with_one_record(self):
        done = self.run_outer(BOTH_TOOLS)
        self.assertEqual((done.returncode, done.stdout, self.local_runs()), (0, "remote output\nremote output\n", 0), done.stderr)
        self.assertEqual([call["argv"][3] for call in self.dispatches()], ["demo-lint-svc", "demo-eslint-svc"])
        self.assertEqual([record["step"] for record in self.records()], ["lint-only"])

    def test_the_prefix_and_binding_are_sorted_and_repeat_free(self):
        path, binding = self.view()
        parts = path.split(os.pathsep)
        self.assertEqual(parts[:2], [str(self.second_dir), str(self.wrapper_dir)])
        self.assertEqual(os.pathsep.join(parts[2:]), self.env["PATH"])
        self.assertEqual(binding, "demo lint-only lint eslint golangci-lint")

    def test_a_tool_that_is_not_installed_is_not_injected(self):
        (self.bins / "eslint").unlink()
        path, binding = self.view()
        self.assertEqual((path.split(os.pathsep)[0], binding), (str(self.wrapper_dir), "demo lint-only lint golangci-lint"))
        self.assertNotIn(str(self.second_dir), path)
        (self.bins / "golangci-lint").unlink()
        bare = f"{self.bins}{os.pathsep}{os.path.dirname(sys.executable)}"
        if shutil.which("golangci-lint", path=bare) is None:
            self.assert_unstaged(env={"PATH": bare})

    def test_an_untrusted_wrapper_is_not_injected(self):
        (self.second_dir / "eslint").chmod(0o666)
        path, binding = self.view()
        self.assertNotIn(str(self.second_dir), path)
        self.assertEqual(binding, "demo lint-only lint golangci-lint")

    def test_bypasses_inject_nothing_for_either_tool(self):
        for env in ({"AI_SETUP_LOCAL_GATE": "off"}, {"AI_SETUP_LOCAL_GATE": None}, {"CI": "true"}, {"AI_SETUP_CI_WORKERS": None}, {"AI_SETUP_LOCAL_GATE_SCHEDULE": "off"}):
            with self.subTest(env=env):
                self.assert_unstaged(env=env)

    def test_each_tool_falls_back_alone_on_its_own_prestart_with_the_original_path(self):
        done = self.run_outer(BOTH_TOOLS, env={"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "69"})
        self.assertEqual((done.returncode, self.local_runs(), len(self.dispatches())), (0, 2, 2), done.stderr)
        logged = pathlib.Path(f"{self.local_log}.path").read_text().splitlines()
        self.assertEqual(logged, [self.env["PATH"]])

    def test_a_forged_or_drifted_binding_runs_here(self):
        for binding in (
            "demo lint-only lint eslint golangci-lint extra",
            "demo lint-only lint golangci-lint eslint",
            "demo lint-only lint eslint eslint golangci-lint",
            "demo lint-only lint eslint golangci-lint ",
            "demo lint-only lint golangci-lint ../x",
            "demo lint-only lint golangci-lint curl",
        ):
            with self.subTest(binding=binding):
                self.assertEqual(self.stage_outcome({}, binding=binding), (0, 1))
        self.assertEqual(self.stage_outcome({}, binding="demo lint-only lint eslint golangci-lint"), (1, 0))

    def test_one_stages_when_only_the_other_is_dropped_from_the_manifest(self):
        self.write_stages([STAGE_ENTRY])
        self.assertEqual(self.stage_outcome({}, binding="demo lint-only lint eslint golangci-lint"), (0, 1))
        self.assertEqual(self.stage_outcome({}, binding="demo lint-only lint golangci-lint"), (1, 0))


class StageSingleOwnerTests(StageBase):
    def run_counting(self):
        return ("demo", "lint-only", "lint"), OUTER, self.checkout / "ci"

    def test_a_burst_of_term_reaches_the_staged_client_once_without_escalation(self):
        self.assert_burst_reaches_client_once(*self.run_counting())

    def test_a_different_signal_after_term_is_still_forwarded_through_the_stage(self):
        self.assert_a_different_signal_is_still_forwarded(*self.run_counting())

    def stage_helper_above(self, process, client):
        pid = client
        for _ in range(8):
            pid = self.parent_of(pid)
            command = pathlib.Path(f"/proc/{pid}/cmdline").read_text().split("\0")
            if "--stage" in command:
                return pid
        self.fail("no stage helper above the client")

    def test_killing_the_stage_helper_does_not_orphan_the_client(self):
        self.assert_client_follows_a_killed_owner(*self.run_counting(), self.stage_helper_above)

    def test_a_term_then_a_genuine_kill_through_the_stage_keeps_the_kill_status(self):
        self.clear_client_files()
        exec_preserving = ("sh", "-c", "cd ../svc && exec golangci-lint run ./...")
        process = self.start_running(("demo", "lint-only", "lint"), exec_preserving, self.checkout / "ci", {"CLIENT_COUNT": "1"})
        process.send_signal(signal.SIGTERM)
        wait_for(lambda: self.client_signals() == [str(int(signal.SIGTERM))])
        os.kill(self.client_pid(), signal.SIGKILL)
        process.wait(timeout=40)
        self.assertEqual(self.local_runs(), 0)
        self.assertEqual(self.client_signals(), [str(int(signal.SIGTERM))])
        (record,) = self.records()
        self.assertEqual(
            (record["outcome"], record["cancel_signal"], record["signal"], record["exit_code"]),
            ("cancelled", signal.SIGTERM, signal.SIGKILL, None),
        )

    def start_helper(self, env):
        self.clear_client_files()
        merged = dict(self.env)
        merged.update(
            AI_SETUP_CI_PARENT=RUN_A, AI_SETUP_CI_JOB_RUN=RUN_B,
            AI_SETUP_CI_STAGE_HELPER=str(self.stage_helper.resolve()), AI_SETUP_CI_STAGE_ROOT=str(self.checkout.resolve()),
            AI_SETUP_CI_STAGE_BINDING="demo lint-only lint golangci-lint",
        )
        merged.update(env)
        process = subprocess.Popen(
            [str(self.stage_helper), "demo", "lint-only", "lint", "--", *STAGE_LINT],
            env=merged, cwd=self.checkout / "svc", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        self.addCleanup(self.reap_group, process)
        wait_for(lambda: os.path.exists(f"{self.client_log}.ready"))
        self.addCleanup(self.kill_client)
        return process

    def test_a_genuine_kill_after_term_is_the_actual_helper_status(self):
        process = self.start_helper({"CLIENT_COUNT": "1"})
        process.send_signal(signal.SIGTERM)
        wait_for(lambda: self.client_signals() == [str(int(signal.SIGTERM))])
        os.kill(self.client_pid(), signal.SIGKILL)
        self.assertEqual(process.wait(timeout=40), -signal.SIGKILL)
        self.assertEqual(self.local_runs(), 0)

    def test_a_term_to_the_helper_alone_is_bounded_by_the_configured_grace(self):
        process = self.start_helper({"CLIENT_STUBBORN": "1", "AI_SETUP_CI_GRACE_SECONDS": "2"})
        client = self.client_pid()
        started = time.monotonic()
        process.send_signal(signal.SIGTERM)
        code = process.wait(timeout=30)
        elapsed = time.monotonic() - started
        self.assertEqual(code, -signal.SIGKILL)
        self.assertGreaterEqual(elapsed, 1.5)
        self.assertLess(elapsed, 10)
        wait_for(lambda: self.is_gone(client), seconds=5)
        self.assertEqual(self.local_runs(), 0)

    def test_killing_the_helper_alone_tells_a_stubborn_client_to_stop_exactly_once(self):
        process = self.start_helper({"CLIENT_STUBBORN": "1"})
        client = self.client_pid()
        os.kill(process.pid, signal.SIGKILL)
        self.assertEqual(process.wait(timeout=20), -signal.SIGKILL)
        wait_for(lambda: self.client_signals() == [str(int(signal.SIGTERM))], seconds=10)
        time.sleep(0.5)
        self.assertEqual(self.client_signals(), [str(int(signal.SIGTERM))])
        self.assertEqual(self.local_runs(), 0)
        self.kill_client()
        wait_for(lambda: self.is_gone(client), seconds=5)

    def test_a_healthy_run_longer_than_the_grace_is_never_cut_short(self):
        done = self.stage_call(self.checkout / "svc", env={"CLIENT_SLOW": "3", "AI_SETUP_CI_GRACE_SECONDS": "1"})
        self.assertEqual((done.returncode, done.stdout, self.local_runs()), (0, "remote output\n", 0), done.stderr)

    def test_an_ambiguous_ordinary_match_suppresses_the_stages_too(self):
        command = (
            sys.executable, "-c",
            "import os,json; print(json.dumps([os.environ.get('AI_SETUP_CI_STAGE_HELPER'), os.environ.get('AI_SETUP_CI_STAGE_ROOT')]))",
        )
        labels = ("demo", "verify-fast", "test")
        self.write_stages([{**STAGE_ENTRY, "job": "verify-fast", "phase": "test", "cwd": ""}])
        listed = {**ENTRY, "job": "verify-fast", "phase": "test", "gate": "demo-outer-listed", "cwd": "", "argv": list(command), "env": {"GOWORK": "off"}}
        legacy = {"project": "demo", "gate": "demo-outer-legacy", "argv": list(command)}
        run = lambda: self.run_outer(command, labels=labels, cwd=self.checkout, env={"GOWORK": "off"})
        done = run()
        helper, root = json.loads(done.stdout)
        self.assertEqual((done.returncode, helper is None, root is None, self.dispatches()), (0, False, False, []), done.stderr)
        for entries, legacy_entry in (([ENTRY, listed], None), ([ENTRY], legacy)):
            with self.subTest(listed=len(entries), legacy=legacy_entry is not None):
                self.client_log.unlink(missing_ok=True)
                self.write_gates(entries)
                if legacy_entry:
                    self.write(self.gate_config, legacy_entry)
                done = run()
                self.assertEqual((done.returncode, done.stdout, len(self.dispatches())), (0, "remote output\n", 1), done.stderr)
        self.client_log.unlink(missing_ok=True)
        self.write_gates([ENTRY, listed])
        done = run()
        self.assertEqual((done.returncode, done.stdout, self.dispatches()), (0, "[null, null]\n", []), done.stderr)

    def test_an_ambiguous_inner_match_never_stages(self):
        self.write_gates([ENTRY, {**ENTRY, "gate": "demo-lint-twin"}])
        done = self.stage_call(self.checkout / "svc")
        self.assertEqual((done.returncode, self.dispatches(), self.local_runs()), (0, [], 1), done.stderr)

    def test_an_inner_match_in_the_list_and_the_legacy_file_under_different_ids_never_stages(self):
        listed = {**ENTRY, "phase": "test", "cwd": "", "env": {"GOWORK": "off"}}
        self.write_stages([{**STAGE_ENTRY, "phase": "test", "cwd": ""}])
        self.write_gates([listed])
        labels = ("demo", "lint-only", "test")
        binding = "demo lint-only test golangci-lint"

        def call():
            self.client_log.unlink(missing_ok=True)
            self.local_log.unlink(missing_ok=True)
            return self.stage_call(self.checkout, env={"GOWORK": "off"}, labels=labels, binding=binding)

        done = call()
        self.assertEqual((done.returncode, len(self.dispatches()), self.local_runs()), (0, 1, 0), done.stderr)
        self.write(self.gate_config, {"project": "demo", "gate": "demo-lint-legacy", "argv": list(STAGE_LINT)})
        done = call()
        self.assertEqual((done.returncode, self.dispatches(), self.local_runs()), (0, [], 1), done.stderr)

    def test_a_writable_stage_directory_or_manifest_directory_leaves_the_gate_unstaged(self):
        for directory in (self.wrapper_dir, self.stage_bin, self.stages_config.parent):
            for mode in (0o777, 0o1777):
                with self.subTest(directory=directory.name, mode=oct(mode)):
                    directory.chmod(mode)
                    self.addCleanup(directory.chmod, 0o755)
                    self.assert_unstaged()
                    directory.chmod(0o755)
        self.assertEqual(self.child_view()[0].split(os.pathsep)[0], str(self.wrapper_dir))


OWNER_SCRIPT = textwrap.dedent(
    """
    import importlib.machinery, importlib.util, inspect, json, os, signal, subprocess, sys, time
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
    else:
        lines, first = inspect.getsourcelines(module.run_stage)
        target = first + next(index for index, text in enumerate(lines) if text.strip() == "thaw_signals()")
        code = module.run_stage.__code__
        def tracer(frame, event, arg):
            if frame.f_code is not code:
                return None
            def local(frame, event, arg):
                if event == "line" and frame.f_lineno == target and mode == "fire":
                    signal.raise_signal(signal.SIGTERM)
                return local
            return local
        sys.settrace(tracer)
        module.run_stage((client, os.environ["STAGE_TEST_ROOT"], "gate"), dict(os.environ))
        sys.settrace(None)
        print("RETURNED")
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

    def assert_trusted(self, expected=True, parents=(0, 1, 2)):
        for count in parents:
            with self.subTest(closed_parents=count):
                result = self.module.trusted(str(self.named), count)
                self.assertEqual(result, str(self.target.resolve()) if expected else None)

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

    def test_a_closed_immediate_parent_is_required_even_through_a_link_to_a_sticky_writable_directory(self):
        sticky = self.walk / "sticky"
        sticky.mkdir()
        (sticky / "tool").write_text("x\n")
        (sticky / "tool").chmod(0o755)
        closed = self.walk / "closed"
        closed.mkdir()
        (closed / "tool").write_text("x\n")
        (closed / "tool").chmod(0o755)
        (self.walk / "via-sticky").symlink_to(sticky)
        (self.walk / "via-closed").symlink_to(closed)
        sticky.chmod(0o1777)
        self.addCleanup(sticky.chmod, 0o755)
        reached = self.walk / "via-sticky" / "tool"
        self.assertEqual(self.module.trusted(str(reached)), str(sticky / "tool"))
        self.assertIsNone(self.module.trusted(str(reached), 1))
        self.assertIsNone(self.module.trusted(str(sticky / "tool"), 1))
        self.assertEqual(self.module.trusted(str(self.walk / "via-closed" / "tool"), 1), str(closed / "tool"))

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
            return subprocess.Popen(args, env=merged, cwd=self.checkout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return subprocess.run(args, env=merged, cwd=self.checkout, capture_output=True, text=True, timeout=60)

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

    def stage_boundary(self, mode):
        env = {"CLIENT_MARKER": "prestart\n", "CLIENT_EXIT": "69", "STAGE_TEST_ROOT": str(self.checkout.resolve())}
        return self.owner(mode, env)

    def test_a_signal_after_the_stage_decision_is_not_replayed_by_a_local_run(self):
        control = self.stage_boundary("control")
        self.assertEqual(control.returncode, 0, control.stderr)
        self.assertTrue(control.stdout.endswith("RETURNED\n"), control.stdout)
        self.assertIn("running it here", control.stderr)
        fired = self.stage_boundary("fire")
        self.assertEqual(fired.returncode, -signal.SIGTERM, (fired.stdout, fired.stderr))
        self.assertNotIn("RETURNED", fired.stdout)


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
