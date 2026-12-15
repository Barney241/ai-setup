import gzip
import http.server
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import pty
import resource
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bin" / "ai-setup-ci"
FIXTURES = ROOT / "tests" / "ci" / "runs.json"

loader = importlib.machinery.SourceFileLoader("ai_setup_ci", str(SCRIPT))
ci = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(ci)

COUNTER = """
import os, pathlib, signal, subprocess, sys, time
out = pathlib.Path(sys.argv[1])
role = sys.argv[2]
def note(number, _):
    with open(out / role, "a") as handle:
        handle.write(f"{number}\\n")
    globals()["stop_at"] = time.monotonic() + 0.6
stop_at = time.monotonic() + 30
for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
    signal.signal(number, note)
if role == "child":
    subprocess.Popen([sys.executable, __file__, str(out), "grandchild"])
(out / f"{role}.pid").write_text(str(os.getpid()))
while time.monotonic() < stop_at:
    time.sleep(0.02)
"""


def alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as handle:
            return handle.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def wait_for(predicate, seconds=20):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition not reached")


class Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = pathlib.Path(temporary.name)
        self.store = self.tmp / "store"
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("AI_SETUP_", "GITHUB_", "RUNNER_"))}
        self.env = dict(clean, AI_SETUP_CI_DIR=str(self.store))

    def ci(self, *args, **kwargs):
        kwargs.setdefault("env", self.env)
        return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], timeout=60, capture_output=True, text=True, **kwargs)

    def spawn(self, *args, **kwargs):
        kwargs.setdefault("env", self.env)
        return subprocess.Popen([sys.executable, "-I", str(SCRIPT), *args], **kwargs)

    def records(self):
        return [json.loads(p.read_text()) for p in sorted(self.store.glob("*.json"))]

    def seed(self):
        self.store.mkdir(parents=True, exist_ok=True)
        records = json.loads(FIXTURES.read_text())
        for record in records:
            record["started_at"] = time.time() - record.pop("age_days", 0) * 86400 - 60
            (self.store / f"{record['run_id']}.json").write_text(json.dumps(record))
        return records


class RunTests(Case):
    def test_streams_exit_code_cwd_and_environment_pass_through(self):
        work = self.tmp / "work"
        work.mkdir()
        probe = "import json,os,sys; print(json.dumps([os.getcwd(), dict(os.environ)])); sys.stderr.write('err'); sys.exit(7)"
        env = {"PATH": self.env["PATH"], "AI_SETUP_CI_DIR": str(self.store), "LANG": "C", "MARKER": "a b\nc"}
        direct = subprocess.run([sys.executable, "-c", probe], env=env, cwd=work, capture_output=True, text=True)
        wrapped = self.ci("run", "--", sys.executable, "-c", probe, env=env, cwd=work)
        self.assertEqual((wrapped.returncode, wrapped.stderr), (7, "err"))
        expected_cwd, expected_env = json.loads(direct.stdout)
        cwd, seen = json.loads(wrapped.stdout)
        added = {k: seen.pop(k) for k in list(seen) if k.startswith("AI_SETUP_CI_") and k not in env}
        self.assertEqual((cwd, seen), (expected_cwd, expected_env))
        self.assertEqual(sorted(added), ["AI_SETUP_CI_DEPTH", "AI_SETUP_CI_JOB_RUN", "AI_SETUP_CI_PARENT"])
        self.assertEqual(self.records()[0]["outcome"], "failure")

    def test_exit_code_survives_many_inherited_descriptors(self):
        def crowd():
            resource.setrlimit(resource.RLIMIT_NOFILE, (4096, resource.getrlimit(resource.RLIMIT_NOFILE)[1]))
            null = os.open(os.devnull, os.O_RDONLY)
            for fd in range(3, 1100):
                os.dup2(null, fd)

        probe = "import os, sys; os.fstat(1099); sys.exit(42)"
        result = self.ci("run", "--", sys.executable, "-I", "-c", probe, preexec_fn=crowd, close_fds=False)
        self.assertEqual((result.returncode, result.stderr), (42, ""))

    def test_output_arrives_while_the_command_still_runs(self):
        gate = self.tmp / "gate"
        probe = f"import pathlib, time; print('first', flush=True)\nwhile not pathlib.Path({str(gate)!r}).exists(): time.sleep(0.02)"
        process = self.spawn("run", "--", sys.executable, "-I", "-c", probe, stdout=subprocess.PIPE)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(gate.touch)
        self.assertTrue(select.select([process.stdout], [], [], 20)[0], "no output before the command ended")
        self.assertEqual(os.read(process.stdout.fileno(), 64), b"first\n")
        self.assertIsNone(process.poll())

    def test_ignored_sigchld_stays_ignored_in_the_command(self):
        probe = "import signal, sys; sys.exit(0 if signal.getsignal(signal.SIGCHLD) == signal.SIG_IGN else 5)"
        result = self.ci("run", "--", sys.executable, "-I", "-c", probe, preexec_fn=lambda: signal.signal(signal.SIGCHLD, signal.SIG_IGN))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_tampered_records_are_not_reported_or_exported(self):
        self.ci("run", "--step", "honest", "--", "true")
        honest = self.records()[0]
        token = "ghp_" + "a1" * 20
        changes = ({"step": token}, {"unavailable": {"read_bytes": "fake-private-value"}}, {"elapsed_seconds": 10**400}, {"depth": "1"}, {"elapsed_seconds": float("nan")}, {"outcome": token}, {"unavailable": {"read_bytes": token}}, {"run_id": "../escape"})
        for number, change in enumerate(changes):
            record = dict(honest, run_id=f"{number:032x}", **{k: v for k, v in change.items() if k != "run_id"})
            record.update({k: v for k, v in change.items() if k == "run_id"})
            (self.store / f"tampered-{number}.json").write_text(json.dumps(record))
        extra = dict(honest, run_id="e" * 32, argv=["/private/path", token])
        (self.store / "extra.json").write_text(json.dumps(extra))
        report = json.loads(self.ci("report", "--json").stdout)
        payload = self.ci("export", "--dry-run").stdout
        self.assertEqual((report["skipped_records"], sum(row["runs"] for row in report["rows"])), (len(changes), 2))
        for text in (token, "fake-private-value", "/private/path", "argv", "escape"):
            self.assertNotIn(text, payload)

    def test_unusable_grace_periods_fall_back_to_the_default(self):
        for text in ("nan", "inf", "-1", "soon", None):
            self.assertEqual(ci.grace_seconds(text), ci.DEFAULT_GRACE_SECONDS, text)
        self.assertEqual(ci.grace_seconds("0.5"), 0.5)

    def test_command_runs_when_supervision_breaks(self):
        driver = self.tmp / "driver.py"
        driver.write_text(
            "import functools, importlib.machinery, importlib.util, sys\n"
            "loader = importlib.machinery.SourceFileLoader('ci', sys.argv.pop(1))\n"
            "ci = importlib.util.module_from_spec(importlib.util.spec_from_loader('ci', loader))\n"
            "loader.exec_module(ci)\n"
            "failure = {'ValueError': ValueError, 'MemoryError': MemoryError, 'OSError': OSError}[sys.argv.pop(1)]\n"
            "def broken(*args, **kwargs): raise failure('boom')\n"
            "*path, method = sys.argv.pop(1).split('.')\n"
            "setattr(functools.reduce(getattr, path, ci), method, broken)\n"
            "ci.main()\n"
        )
        cases = (
            ("ValueError", "Supervisor.supervise"),
            ("ValueError", "Supervisor.prepare"),
            ("MemoryError", "Supervisor.run"),
            ("MemoryError", "subprocess.Popen"),
            ("OSError", "Sentinel.close"),
            ("MemoryError", "read_io"),
            ("MemoryError", "identity"),
        )
        job = (
            "import os, sys\n"
            "print('ran', flush=True)\n"
            "try: os.waitpid(-1, os.WNOHANG); print('inherited a child')\n"
            "except ChildProcessError: pass\n"
            "sys.exit(9)\n"
        )
        for failure, target in cases:
            with self.subTest(target=target):
                result = subprocess.run(
                    [sys.executable, str(driver), str(SCRIPT), failure, target, "run", "--", sys.executable, "-I", "-c", job],
                    env=self.env, capture_output=True, text=True, timeout=60,
                )
                self.assertEqual((result.returncode, result.stdout), (9, "ran\n"), result.stderr)

    @unittest.skipUnless(os.path.exists("/usr/bin/env"), "needs /usr/bin/env")
    def test_executable_hands_the_environment_over_unchanged(self):
        base = {"HOME": str(self.tmp), "AI_SETUP_CI_DIR": str(self.store), "PATH": self.env["PATH"]}
        probe = "import json; print(json.dumps(dict(e.split('=', 1) for e in open('/proc/self/environ').read().split(chr(0)) if e and not e.startswith(('_=', 'AI_SETUP_CI_')))))"
        rewritten = {"SHLVL": "3", "PWD": "/not/the/cwd", "OLDPWD": "/not/a/directory", "IFS": "x", "UID": "nobody", "PPID": "0", "LANG": "C"}
        for extra in ({}, rewritten):
            with self.subTest(extra=extra):
                env = dict(base, **extra)
                result = subprocess.run([str(SCRIPT), "run", "--", sys.executable, "-I", "-c", probe], env=env, cwd=ROOT, capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr)
                seen = json.loads(result.stdout)
                seen.pop("LC_CTYPE", None)
                expected = {k: v for k, v in env.items() if not k.startswith("AI_SETUP_CI_")}
                self.assertEqual(seen, expected)

    def test_hosted_ci_variables_are_not_collected(self):
        env = dict(self.env, GITHUB_RUN_ID="4242", GITHUB_JOB="hosted-job", RUNNER_NAME="hosted-runner")
        self.ci("run", "--", "true", env=env)
        record = self.records()[0]
        self.assertEqual((record["job_run_id"], record["job"]), (record["run_id"], None))
        self.assertNotIn("hosted", json.dumps(record))

    def test_exit_code_survives_descriptor_shortage(self):
        for free in range(2, 9):
            with self.subTest(free=free):
                def starve():
                    null = os.open(os.devnull, os.O_RDONLY)
                    for fd in range(3, 40):
                        os.dup2(null, fd)
                    resource.setrlimit(resource.RLIMIT_NOFILE, (40 + free, resource.getrlimit(resource.RLIMIT_NOFILE)[1]))

                result = self.ci("run", "--", "sh", "-c", "exit 42", preexec_fn=starve, close_fds=False)
                self.assertEqual(result.returncode, 42, result.stderr)

    def test_closed_stderr_keeps_status_and_stdout(self):
        result = self.ci("run", "--phase", "nope", "--", "sh", "-c", "echo only; exit 5", preexec_fn=lambda: os.close(2))
        self.assertEqual((result.returncode, result.stdout), (5, "only\n"))

    def test_other_token_shapes_and_unsafe_hosts_are_not_exported(self):
        for token in ("npm_" + "a1B2" * 9, "glpat-" + "x9Y8z7" * 4, "4f9a2c1e" * 4):
            with self.subTest(token=token[:4]):
                self.ci("run", "--step", token, "--", "true")
                self.assertEqual({r["step"] for r in self.records()}, {None})
        self.ci("run", "--job", "integration-tests-linux", "--step", "py3.12-unit", "--", "true")
        self.assertIn(("integration-tests-linux", "py3.12-unit"), {(r["job"], r["step"]) for r in self.records()})
        for host in (str(self.tmp), "npm_" + "a1B2" * 9, "glpat-" + "x9Y8z7" * 4, "glpat-" + "abcd-" * 5, "4f9a2c1e" * 4):
            result = self.ci("export", "--dry-run", "--host", host)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(host, result.stdout + result.stderr)

    def test_credential_shaped_labels_are_dropped(self):
        token = "ghp_" + "a1" * 20
        result = self.ci("run", "--job", token, "--step", "AKIA" + "Q" * 16, "--", "true", env=dict(self.env, AI_SETUP_CI_PROJECT="sk-" + "z9" * 16))
        record = self.records()[0]
        self.assertEqual((result.returncode, record["job"], record["step"], record["project"]), (0, None, None, None))
        self.assertNotIn(token, result.stderr + json.dumps(record))

    def test_stdin_passes_through(self):
        self.assertEqual(self.ci("run", "--", "cat", input="piped").stdout, "piped")

    def test_signal_death_is_mirrored(self):
        result = self.ci("run", "--", "sh", "-c", "kill -KILL $$")
        self.assertEqual(result.returncode, -signal.SIGKILL)
        self.assertEqual((self.records()[0]["signal"], self.records()[0]["outcome"]), (9, "failure"))

    def test_missing_and_unexecutable_commands(self):
        plain = self.tmp / "plain"
        plain.write_text("x")
        self.assertEqual(self.ci("run", "--", "no-such-command-here").returncode, 127)
        self.assertEqual(self.ci("run", "--", str(plain)).returncode, 126)
        self.assertEqual({r["outcome"] for r in self.records()}, {"spawn_error"})

    def test_broken_store_keeps_job_status(self):
        self.store.write_text("not a directory")
        for code in (0, 5):
            result = self.ci("run", "--", "sh", "-c", f"exit {code}")
            self.assertEqual(result.returncode, code)
            self.assertIn("metrics not recorded", result.stderr)

    def test_bad_labels_warn_and_still_run(self):
        result = self.ci("run", "--job", "../secret path", "--phase", "nope", "--queued-at", "yesterday", "--", "true")
        self.assertEqual(result.returncode, 0)
        record = self.records()[0]
        self.assertEqual((record["job"], record["phase"], record["queue_seconds"]), (None, None, None))
        self.assertEqual(record["unavailable"]["queue_seconds"], "invalid_timestamp")
        self.assertNotIn("secret", result.stderr)

    def test_record_and_payload_hold_no_arguments_paths_environment_or_output(self):
        work = self.tmp / "CANARY-dir"
        work.mkdir()
        env = dict(self.env, TOKEN="CANARY-env", AI_SETUP_CI_JOB="build", GITHUB_RUN_ID="1", GITHUB_JOB="CANARY-job", GITHUB_REPOSITORY="CANARY/repo")
        self.ci("run", "--", "sh", "-c", "echo CANARY-out; echo CANARY-err >&2", "CANARY-arg", env=env, cwd=work)
        payload = self.ci("export", "--dry-run", "--host", "h", env=env).stdout
        stored = "".join(p.read_text() for p in self.store.iterdir())
        for text in (stored, payload):
            self.assertNotIn("CANARY", text)
            self.assertNotIn(str(self.tmp), text)
        self.assertEqual(self.records()[0]["job"], "build")
        self.assertEqual(next(self.store.glob("*.json")).stat().st_mode & 0o777, 0o600)

    def test_queue_time_cpu_and_memory_are_measured(self):
        burn = "import time\nx=bytearray(150_000_000)\nwhile time.process_time()<0.6: pass\ntime.sleep(0.5)"
        self.ci("run", "--queued-at", str(time.time() - 100), "--", sys.executable, "-c", burn)
        record = self.records()[0]
        self.assertGreater(record["cpu_user_seconds"] + record["cpu_system_seconds"], 0.55)
        self.assertGreater(record["max_process_rss_bytes"], 140_000_000)
        self.assertGreater(record["tree_rss_peak_bytes"], 140_000_000)
        self.assertAlmostEqual(record["queue_seconds"], 100, delta=5)

    def test_nested_runs_link_to_parent_and_are_marked(self):
        inner = [sys.executable, "-I", str(SCRIPT), "run", "--step", "inner", "--", "sleep", "0.3"]
        self.ci("run", "--step", "outer", "--", *inner)
        records = {r["step"]: r for r in self.records()}
        self.assertEqual(records["inner"]["parent_run_id"], records["outer"]["run_id"])
        self.assertEqual(records["inner"]["job_run_id"], records["outer"]["job_run_id"])
        self.assertEqual((records["outer"]["depth"], records["inner"]["depth"]), (0, 1))
        rows = json.loads(self.ci("report", "--json").stdout)["rows"]
        self.assertEqual({r["step"]: r["nested"] for r in rows}, {"outer": 0, "inner": 1})

    def test_concurrent_runs_all_recorded(self):
        running = [self.spawn("run", "--step", f"s{i}", "--", "sh", "-c", f"sleep 0.2; exit {i % 3}") for i in range(24)]
        self.assertEqual([p.wait(timeout=60) for p in running], [i % 3 for i in range(24)])
        self.assertEqual(sorted(r["step"] for r in self.records()), sorted(f"s{i}" for i in range(24)))
        self.assertEqual(len({r["run_id"] for r in self.records()}), 24)
        self.assertEqual(list(self.store.glob(".*")), [])


class SentinelTests(Case):
    def test_an_unmatched_notification_is_kept_for_the_next_signal(self):
        reader, writer = os.pipe()
        self.addCleanup(os.close, reader)
        self.addCleanup(os.close, writer)
        sentinel = ci.Sentinel.__new__(ci.Sentinel)
        sentinel.reader, sentinel.unmatched = reader, bytearray()
        os.write(writer, bytes([signal.SIGHUP, signal.SIGTERM]))
        self.assertEqual([sentinel.saw(signal.SIGTERM), sentinel.saw(signal.SIGHUP), sentinel.saw(signal.SIGTERM)], [True, True, False])
        os.write(writer, bytes([signal.SIGTERM, signal.SIGTERM]))
        self.assertEqual([sentinel.saw(signal.SIGTERM), sentinel.saw(signal.SIGTERM)], [True, False])
        os.write(writer, bytes([signal.SIGTERM, signal.SIGTERM]))
        self.assertEqual([sentinel.saw(signal.SIGTERM, 1), sentinel.saw(signal.SIGTERM)], [True, True])


class CancellationTests(Case):
    def start(self):
        script = self.tmp / "counter.py"
        script.write_text(COUNTER)
        process = self.spawn("run", "--", sys.executable, str(script), str(self.tmp), "child", start_new_session=True)
        pids = [self.tmp / "child.pid", self.tmp / "grandchild.pid"]
        wait_for(lambda: all(p.exists() and p.read_text() for p in pids))
        return process, [int(p.read_text()) for p in pids]

    def check(self, process, pids, signum):
        process.wait(timeout=30)
        for role in ("child", "grandchild"):
            self.assertEqual((self.tmp / role).read_text().split(), [str(int(signum))], role)
        self.assertEqual([p for p in pids if alive(p)], [])
        record = self.records()[0]
        self.assertEqual((record["outcome"], record["cancel_signal"]), ("cancelled", signum))

    def test_direct_signal_reaches_the_whole_tree_once(self):
        for signum in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signum=signum):
                for path in (*self.tmp.glob("*child*"), *self.store.glob("*")):
                    path.unlink()
                process, pids = self.start()
                os.kill(process.pid, signum)
                self.check(process, pids, signum)

    def test_group_signal_is_not_delivered_twice(self):
        process, pids = self.start()
        os.killpg(process.pid, signal.SIGTERM)
        self.check(process, pids, signal.SIGTERM)

    def test_a_detached_job_under_a_nested_run_is_signalled_once(self):
        counter = self.tmp / "counter.py"
        counter.write_text(COUNTER)
        outer = self.spawn("run", "--", sys.executable, "-I", str(SCRIPT), "run", "--", "setsid", sys.executable, str(counter), str(self.tmp), "grandchild")
        self.addCleanup(outer.wait)
        wait_for(lambda: (self.tmp / "grandchild.pid").exists())
        time.sleep(0.2)
        outer.send_signal(signal.SIGTERM)
        outer.wait(timeout=30)
        self.assertEqual((self.tmp / "grandchild").read_text().split(), [str(int(signal.SIGTERM))])

    def test_descendants_of_oddly_named_processes_are_still_signalled(self):
        counter = self.tmp / "counter.py"
        counter.write_text(COUNTER)
        for number, comm in enumerate((b"ai-setup-ci", b"\xff")):
            with self.subTest(comm=comm):
                role = f"grandchild{number}"
                parent = (
                    "import ctypes, signal, subprocess, sys\n"
                    f"ctypes.CDLL(None).prctl(15, {comm!r})\n"
                    "signal.signal(signal.SIGTERM, lambda *_: None)\n"
                    "subprocess.Popen([sys.executable, *sys.argv[1:]], start_new_session=True).wait()\n"
                )
                process = self.spawn("run", "--", sys.executable, "-I", "-c", parent, str(counter), str(self.tmp), role)
                self.addCleanup(process.wait)
                wait_for(lambda: (self.tmp / f"{role}.pid").exists())
                time.sleep(0.2)
                process.send_signal(signal.SIGTERM)
                process.wait(timeout=30)
                self.assertEqual((self.tmp / role).read_text().split(), [str(int(signal.SIGTERM))])

    def test_cancellation_is_enforced_when_supervision_breaks(self):
        driver = self.tmp / "driver.py"
        driver.write_text(
            "import sys\n"
            "from importlib.machinery import SourceFileLoader\n"
            "ci = SourceFileLoader('ci', sys.argv.pop(1)).load_module()\n"
            "def broken(*args, **kwargs): raise ValueError('boom')\n"
            "ci.Supervisor.supervise = broken\n"
            "ci.main()\n"
        )
        ready = self.tmp / "ready"
        stubborn = f"import pathlib, signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); pathlib.Path({str(ready)!r}).touch(); time.sleep(60)"
        env = dict(self.env, AI_SETUP_CI_GRACE_SECONDS="0.2")
        process = subprocess.Popen(
            [sys.executable, str(driver), str(SCRIPT), "run", "--", sys.executable, "-I", "-c", stubborn], env=env, stderr=subprocess.DEVNULL
        )
        self.addCleanup(process.wait)
        wait_for(ready.exists)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=20), -signal.SIGKILL)

    def test_stubborn_grandchild_is_killed_after_grace(self):
        marker = self.tmp / "pid"
        script = f"sh -c 'trap \"\" TERM; echo $$ > {marker}; exec sleep 60' & wait"
        process = self.spawn("run", "--", "sh", "-c", script, env=dict(self.env, AI_SETUP_CI_GRACE_SECONDS="0.5"))
        wait_for(lambda: marker.exists() and marker.read_text().strip())
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=30), -signal.SIGTERM)
        wait_for(lambda: not alive(int(marker.read_text())), 5)

    def test_background_process_survives_a_normal_exit(self):
        marker = self.tmp / "pid"
        self.ci("run", "--", "sh", "-c", f"sleep 30 >/dev/null 2>&1 & echo $! > {marker}")
        pid = int(marker.read_text())
        self.addCleanup(os.kill, pid, signal.SIGKILL)
        self.assertTrue(alive(pid))
        self.assertEqual(self.records()[0]["processes_left_running"], 1)

    def test_ignored_signal_stays_ignored(self):
        result = self.ci("run", "--", "sh", "-c", "kill -HUP $$; echo survived", preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
        self.assertEqual(result.stdout, "survived\n")

    def test_terminal_stdin_and_single_interrupt(self):
        script = self.tmp / "tty.py"
        script.write_text(
            "import signal, time\n"
            "count = []\n"
            "print('got ' + input('ready> '), flush=True)\n"
            "signal.signal(signal.SIGINT, lambda *_: count.append(1))\n"
            "print('waiting', flush=True)\n"
            "deadline = time.monotonic() + 30\n"
            "while not count and time.monotonic() < deadline: time.sleep(0.02)\n"
            "time.sleep(0.6)\n"
            "print(f'interrupts={len(count)};', flush=True)\n"
        )
        pid, master = pty.fork()
        if pid == 0:
            os.execve(sys.executable, [sys.executable, "-I", str(SCRIPT), "run", "--", sys.executable, str(script)], self.env)
        self.addCleanup(os.close, master)
        seen = b""

        self.addCleanup(lambda: alive(pid) and os.kill(pid, signal.SIGKILL))

        def read_until(token):
            nonlocal seen
            while token not in seen:
                if not select.select([master], [], [], 30)[0]:
                    self.fail(f"terminal stayed silent: {seen!r}")
                try:
                    seen += os.read(master, 1024)
                except OSError:
                    self.fail(f"terminal closed early: {seen!r} {os.waitpid(pid, 0)}")

        read_until(b"ready> ")
        os.write(master, b"hello\n")
        read_until(b"waiting")
        os.write(master, b"\x03")
        read_until(b";")
        _, status = os.waitpid(pid, 0)
        self.assertIn(b"got hello", seen)
        self.assertIn(b"interrupts=1;", seen)
        self.assertEqual(os.waitstatus_to_exitcode(status), 0)


INHERITED = (
    {},
    {"AI_SETUP_REEXEC": "1"},
    {"SHELLOPTS": "braceexpand:hashall"},
    {"SHELLOPTS": "privileged"},
    {"PWD": "/not/the/cwd", "OLDPWD": "/not/a/directory"},
    {"PATH": None, "SHELL": "/bin/sh"},
    {"BASH_FUNC_printf%%": "() { echo hijacked; }"},
)


class ParityTests(Case):
    def test_bash_and_other_jobs_behave_as_without_the_wrapper(self):
        built = os.environ.get("AI_SETUP_TEST_CI")
        command = [built] if built else [sys.executable, "-IS", str(SCRIPT)]
        work = self.tmp / "work"
        work.mkdir()
        count = self.tmp / "count"
        startup = self.tmp / "startup.sh"
        startup.write_text(f'echo x >>{count}\necho "STARTUP $# $*"\nexport AI_SETUP_DIR="${{AI_SETUP_DIR:-/from-startup}}"\ncd /\n')
        base = {"PATH": self.env["PATH"], "HOME": str(self.tmp), "PWD": str(work), "SHLVL": "1", "BASH_ENV": str(startup), "AI_SETUP_CI_DIR": str(self.store)}
        jobs = {
            "not bash": [sys.executable, "-I", "-c", "import os; print(os.getcwd()); print(*(f'{k}={v}' for k, v in os.environ.items() if k != 'LC_CTYPE'), sep=chr(10)); raise SystemExit(3)"],
            "bash": [shutil.which("bash"), "-c", "pwd; echo PWD=$PWD; echo DIR=$AI_SETUP_DIR; echo ARGS=$# $*; exit 3"],
        }

        def observe(argv, env):
            count.write_text("")
            result = subprocess.run(argv, env=env, cwd=work, input="", capture_output=True, text=True, timeout=60)
            output = sorted(line for line in result.stdout.splitlines() if not line.startswith(("AI_SETUP_CI_PARENT=", "AI_SETUP_CI_JOB_RUN=", "AI_SETUP_CI_DEPTH=", "_=")))
            return result.returncode, output, result.stderr, len(count.read_text().split())

        for name, job in jobs.items():
            for extra in INHERITED:
                with self.subTest(job=name, extra=extra):
                    env = {key: value for key, value in dict(base, **extra).items() if value is not None}
                    direct = observe(job, env)
                    before = len(list(self.store.glob("*.json")))
                    self.assertEqual(observe([*command, "run", "--", *job], env), direct)
                    self.assertEqual(direct[0], 3)
                    self.assertEqual(len(list(self.store.glob("*.json"))), before + 1)


class TreeTests(Case):
    def test_cheap_walk_finds_the_same_tree_as_a_full_scan(self):
        process = subprocess.Popen(["sh", "-c", "sh -c 'sleep 30 & wait' & wait"], start_new_session=True)
        self.addCleanup(process.wait)
        self.addCleanup(os.killpg, process.pid, signal.SIGKILL)
        wait_for(lambda: len(ci.walk_descendants(process.pid, set())) == 2)
        full = ci.descendants(ci.process_table(), process.pid, set())
        self.assertEqual(set(ci.walk_descendants(process.pid, set())), set(full))


class LimitTests(Case):
    def limits(self, files, membership="0::/a/b\n", mounted="/"):
        root = self.tmp / "cg"
        (root / "a" / "b").mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            (root / name).write_text(text)
        (self.tmp / "membership").write_text(membership)
        (self.tmp / "mounts").write_text(f"36 35 0:30 {mounted} {root} rw - cgroup2 cgroup rw\n")
        return ci.cgroup_limits(str(root), str(self.tmp / "membership"), str(self.tmp / "mounts"))

    def test_partial_mounts_read_the_leaf_and_never_claim_unlimited(self):
        spaced = self.limits({"cpu.max": "200000 100000", "memory.max": "268435456"}, "0::/some job\n", "/some\\040job")
        self.assertEqual(spaced, {"cpu": ("limited", 2.0), "memory": ("limited", 268435456)})
        capped = self.limits({"cpu.max": "200000 100000", "memory.max": "268435456"}, "0::/outer/leaf\n", "/outer/leaf")
        self.assertEqual(capped, {"cpu": ("limited", 2.0), "memory": ("limited", 268435456)})
        open_ended = self.limits({"cpu.max": "max 100000", "memory.max": "max"}, "0::/outer/leaf\n", "/outer/leaf")
        self.assertEqual(open_ended, {"cpu": ("unavailable", None), "memory": ("unavailable", None)})
        outside = self.limits({"cpu.max": "200000 100000"}, "0::/elsewhere\n", "/outer/leaf")
        self.assertEqual(outside, {"cpu": ("unavailable", None), "memory": ("unavailable", None)})

    def test_tightest_ancestor_wins(self):
        limits = self.limits({"a/cpu.max": "200000 100000", "a/b/cpu.max": "max 100000", "a/memory.max": "max", "a/b/memory.max": "max"})
        self.assertEqual(limits, {"cpu": ("limited", 2.0), "memory": ("unlimited", None)})

    def test_missing_controllers_are_unavailable(self):
        for membership in ("0::/a/b\n", "4:memory:/x\n"):
            self.assertEqual(self.limits({}, membership), {"cpu": ("unavailable", None), "memory": ("unavailable", None)})


class Collector(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(gzip.decompress(self.rfile.read(int(self.headers["Content-Length"]))))
        self.server.received.append(body)
        self.send_response(self.server.status)
        self.send_header("Content-Length", str(len(self.server.body)))
        self.end_headers()
        self.wfile.write(self.server.body)

    def log_message(self, *args):
        pass


def sent_ids(payload):
    records = payload["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
    return sorted(a["value"]["stringValue"] for r in records for a in r["attributes"] if a["key"] == "run_id")


class ExportTests(Case):
    def collector(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), Collector)
        server.received, server.status, server.body = [], 200, b""
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server, f"http://127.0.0.1:{server.server_port}"

    def test_repeat_export_sends_nothing_and_failure_retries(self):
        self.seed()
        server, url = self.collector()
        server.status = 500
        self.assertNotEqual(self.ci("export", "--endpoint", url).returncode, 0)
        server.status = 200
        server.received.clear()
        self.assertEqual(self.ci("export", "--endpoint", url).stdout, "exported 7 runs\n")
        self.assertEqual(self.ci("export", "--endpoint", url).stdout, "exported 0 runs\n")
        self.assertEqual(len(server.received), 1)
        self.assertEqual(self.ci("export", "--all", "--endpoint", url).stdout, "exported 7 runs\n")
        self.assertEqual(sent_ids(server.received[0]), sent_ids(server.received[1]))

    def test_rejected_records_are_reported_and_not_retried(self):
        self.seed()
        server, url = self.collector()
        server.body = json.dumps({"partialSuccess": {"rejectedLogRecords": "2"}}).encode()
        result = self.ci("export", "--endpoint", url)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("rejected 2 of 7 runs", result.stderr)
        self.assertEqual(list(self.store.glob("*.exported")), [])
        server.body = b"{}"
        self.assertEqual(self.ci("export", "--endpoint", url).stdout, "exported 0 runs\n")
        self.assertEqual(self.ci("export", "--all", "--endpoint", url).stdout, "exported 7 runs\n")


class ReportTests(Case):
    def test_local_report_keeps_unknowns_and_skips_bad_records(self):
        self.seed()
        (self.store / "junk.json").write_text("{")
        future = json.loads(FIXTURES.read_text())[0]
        (self.store / "future.json").write_text(json.dumps(dict(future, schema=2, run_id="f" * 32, started_at=time.time())))
        report = json.loads(self.ci("report", "--json").stdout)
        self.assertEqual(report["skipped_records"], 2)
        rows = {r["step"]: r for r in report["rows"]}
        test = rows["go-test"]
        self.assertEqual((test["runs"], test["failed"], test["cancelled"], test["cpu_measured"], test["cpu_seconds"]), (3, 1, 1, 2, 40.0))
        self.assertEqual((test["p50_seconds"], test["p95_seconds"], test["cores_used"], test["p50_queue_seconds"]), (20.0, 30.0, 1.33, 15.0))
        opaque = rows["opaque"]
        for column in ("cpu_seconds", "cores_used", "sampled_tree_rss_bytes", "max_process_rss_bytes", "read_bytes", "p50_queue_seconds"):
            self.assertIsNone(opaque[column], column)
        self.assertIn("?", self.ci("report").stdout)


@unittest.skipUnless(shutil.which("clickhouse"), "clickhouse is not installed")
class ClickHouseTests(Case):
    def test_view_and_report_match_the_local_report_after_repeat_exports(self):
        self.seed()
        payload = json.loads(self.ci("export", "--dry-run", "--host", "h").stdout)
        lines = [
            json.dumps({
                "Timestamp": int(record["timeUnixNano"]) / 1e9,
                "ServiceName": "ai-setup",
                "Body": record["body"]["stringValue"],
                "ResourceAttributes": {"host.name": "h"},
                "LogAttributes": {a["key"]: a["value"]["stringValue"] for a in record["attributes"]},
            })
            for record in payload["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
        ]
        future = json.loads(lines[0])
        future["LogAttributes"].update(schema="2", run_id="f" * 32)
        (self.tmp / "rows.jsonl").write_text("\n".join(lines * 2 + [json.dumps(future)]) + "\n")
        columns = "Timestamp DateTime64(9), ServiceName String, Body String, ResourceAttributes Map(String, String), LogAttributes Map(String, String)"
        schema = (ROOT / "telemetry" / "schema.sql").read_text()
        view = next(s for s in schema.split(";\n") if "VIEW ai.ci_runs" in s)
        report = (ROOT / "telemetry" / "reports" / "ci.sql").read_text()
        sql = f"""
            CREATE DATABASE otel;
            CREATE DATABASE ai;
            CREATE TABLE otel.otel_logs ({columns}) ENGINE = Memory;
            INSERT INTO otel.otel_logs SELECT * FROM file('rows.jsonl', JSONEachRow, '{columns}');
            {view};
            {report} FORMAT JSONEachRow;
        """
        result = subprocess.run(
            ["clickhouse", "local", "--multiquery", "--param_days=7", "--output_format_json_quote_64bit_integers=0", "--query", sql],
            cwd=self.tmp, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        remote = [json.loads(line) for line in result.stdout.splitlines()]
        local = json.loads(self.ci("report", "--json").stdout)["rows"]

        def key(row):
            return (row["step"], row["nested"])

        self.assertEqual(sorted(remote, key=key), sorted(local, key=key))


if __name__ == "__main__":
    unittest.main()
