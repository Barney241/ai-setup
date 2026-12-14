import gzip
import http.server
import importlib.util
import json
import os
import pathlib
import pty
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bin" / "ai-setup-ci.py"
FIXTURES = ROOT / "tests" / "ci" / "runs.json"

spec = importlib.util.spec_from_file_location("ai_setup_ci", SCRIPT)
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)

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

        result = self.ci("run", "--", "sh", "-c", "exit 42", preexec_fn=crowd, close_fds=False)
        self.assertEqual((result.returncode, result.stderr), (42, ""))

    def test_command_runs_when_supervision_breaks(self):
        driver = self.tmp / "driver.py"
        driver.write_text(
            "import importlib.util, sys\n"
            "spec = importlib.util.spec_from_file_location('ci', sys.argv.pop(1))\n"
            "ci = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(ci)\n"
            "def broken(*args, **kwargs): raise ValueError('boom')\n"
            "setattr(ci.Supervisor, sys.argv.pop(1), broken)\n"
            "ci.main()\n"
        )
        for method in ("supervise", "prepare"):
            with self.subTest(method=method):
                result = subprocess.run(
                    [sys.executable, str(driver), str(SCRIPT), method, "run", "--", "sh", "-c", "echo ran; exit 9"],
                    env=self.env, capture_output=True, text=True, timeout=60,
                )
                self.assertEqual((result.returncode, result.stdout), (9, "ran\n"), result.stderr)

    def test_shell_front_end_hands_the_environment_over_unchanged(self):
        base = {"HOME": str(self.tmp), "AI_SETUP_CI_DIR": str(self.store), "AI_SETUP_CI_PYTHON": sys.executable, "AI_SETUP_CI_SCRIPT": str(SCRIPT)}
        probe = "import json,sys; print(json.dumps(sorted(e.split('=')[0] + '=' + e.split('=', 1)[1] for e in open('/proc/self/environ').read().split(chr(0)) if e and not e.startswith(('_=', 'AI_SETUP_CI_')))))"
        rewritten = {"PATH": "", "SHLVL": "3", "PWD": "/not/the/cwd", "OLDPWD": "/not/a/directory", "IFS": "x", "UID": "nobody", "PPID": "0"}
        for extra in ({}, {"PATH": "/no-such-path"}, rewritten):
            with self.subTest(extra=extra):
                env = dict(base, **extra)
                front = 'export PATH="$PATH"; source "$0" "$@"'
                result = subprocess.run(
                    [shutil.which("bash"), "--norc", "-c", front, str(ROOT / "bin" / "ai-setup"), "ci", "run", "--", sys.executable, "-I", "-c", probe],
                    env=env, cwd=ROOT, capture_output=True, text=True, timeout=60,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                seen = dict(e.split("=", 1) for e in json.loads(result.stdout))
                seen.pop("LC_CTYPE", None)
                self.assertEqual(seen, dict({"HOME": str(self.tmp)}, **extra))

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
        env = dict(self.env, TOKEN="CANARY-env", GITHUB_RUN_ID="1", GITHUB_JOB="build", GITHUB_REPOSITORY="CANARY/repo")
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

        def read_until(token):
            nonlocal seen
            while token not in seen:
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


def entry_points():
    built = {name: os.environ.get(f"AI_SETUP_TEST_{name.upper()}") for name in ("package", "configured")}
    if any(built.values()):
        return {name: (path, {"package": 1, "configured": 2}[name]) for name, path in built.items() if path}
    return {"source": (str(ROOT / "bin" / "ai-setup"), 1)}


INHERITED = (
    {},
    {"AI_SETUP_REEXEC": "1"},
    {"SHELLOPTS": "braceexpand:hashall"},
    {"SHELLOPTS": "privileged"},
    {"PATH": None, "SHELL": "/bin/sh"},
    {"AI_SETUP_RUNTIME_PATH": "/inherited", "BASH_FUNC_printf%%": "() { echo hijacked; }"},
)


class StartupFileTests(Case):
    def setUp(self):
        super().setUp()
        self.work = self.tmp / "work"
        self.work.mkdir()
        self.count = self.tmp / "count"
        self.startup = self.tmp / "startup.sh"
        self.startup.write_text(f"echo x >>{self.count}\necho STARTUP\ncd /\n")
        self.shell_env = {
            "PATH": self.env["PATH"], "HOME": str(self.tmp), "PWD": str(self.work), "SHLVL": "1", "BASH_ENV": str(self.startup),
            "MARKER": "kept", "AI_SETUP_CI_DIR": str(self.store), "AI_SETUP_CI_PYTHON": sys.executable,
            "AI_SETUP_CI_SCRIPT": str(SCRIPT),
        }

    def observe(self, argv, extra):
        self.count.write_text("")
        env = {key: value for key, value in dict(self.shell_env, **extra).items() if value is not None}
        result = subprocess.run(argv, env=env, cwd=self.work, input="", capture_output=True, text=True, timeout=60)
        output = [line for line in result.stdout.splitlines() if not line.startswith(("AI_SETUP_CI_PARENT=", "AI_SETUP_CI_JOB_RUN=", "AI_SETUP_CI_DEPTH=", "_="))]
        return result.returncode, sorted(output), result.stderr, len(self.count.read_text().split())

    def test_startup_file_affects_the_job_exactly_as_without_the_wrapper(self):
        jobs = {
            "not bash": [sys.executable, "-I", "-c", "import os; print(os.getcwd()); print(*(f'{k}={v}' for k, v in os.environ.items() if k != 'LC_CTYPE'), sep=chr(10)); raise SystemExit(3)"],
            "bash": [shutil.which("bash"), "-c", "pwd; echo PWD=$PWD; echo MARKER=$MARKER; exit 3"],
        }
        for entry, (binary, _) in entry_points().items():
            for name, job in jobs.items():
                for extra in INHERITED:
                    with self.subTest(entry=entry, job=name, extra=extra):
                        direct = self.observe(job, extra)
                        self.assertEqual(self.observe([binary, "ci", "run", "--", *job], extra), direct)
                        self.assertEqual(direct[0], 3)

    def test_other_commands_start_as_they_did_before(self):
        for entry, (binary, startups) in entry_points().items():
            for extra in INHERITED:
                with self.subTest(entry=entry, extra=extra):
                    code, output, _, seen = self.observe([binary, "path"], extra)
                    expected = 0 if extra.get("SHELLOPTS") == "privileged" else startups
                    self.assertEqual((code, seen, output.count("STARTUP")), (0, expected, expected))

    def test_startup_file_fallback_wins_over_the_default_directory(self):
        self.startup.write_text('export AI_SETUP_DIR="${AI_SETUP_DIR:-/from-startup}"\n')
        for entry, (binary, _) in entry_points().items():
            for extra, expected in (({}, "/from-startup"), ({"AI_SETUP_REEXEC": "1"}, "/from-startup"), ({"AI_SETUP_DIR": "/explicit"}, "/explicit")):
                with self.subTest(entry=entry, extra=extra):
                    self.assertEqual(self.observe([binary, "path"], extra)[:2], (0, [expected]))


class TreeTests(Case):
    def test_cheap_walk_finds_the_same_tree_as_a_full_scan(self):
        process = subprocess.Popen(["sh", "-c", "sh -c 'sleep 30 & wait' & wait"], start_new_session=True)
        self.addCleanup(process.wait)
        self.addCleanup(os.killpg, process.pid, signal.SIGKILL)
        wait_for(lambda: len(ci.walk_descendants(process.pid, set())) == 2)
        full = ci.descendants(ci.process_table(), process.pid, set())
        self.assertEqual(set(ci.walk_descendants(process.pid, set())), set(full))


class LimitTests(Case):
    def limits(self, files, membership="0::/a/b\n"):
        root = self.tmp / "cg"
        (root / "a" / "b").mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            (root / name).write_text(text)
        (self.tmp / "membership").write_text(membership)
        return ci.cgroup_limits(str(root), str(self.tmp / "membership"))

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
        self.end_headers()

    def log_message(self, *args):
        pass


def sent_ids(payload):
    records = payload["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
    return sorted(a["value"]["stringValue"] for r in records for a in r["attributes"] if a["key"] == "run_id")


class ExportTests(Case):
    def collector(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), Collector)
        server.received, server.status = [], 200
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
        self.assertEqual(self.ci("export", "--endpoint", url).stdout, "exported 6 runs\n")
        self.assertEqual(self.ci("export", "--endpoint", url).stdout, "exported 0 runs\n")
        self.assertEqual(len(server.received), 1)
        self.assertEqual(self.ci("export", "--all", "--endpoint", url).stdout, "exported 6 runs\n")
        self.assertEqual(sent_ids(server.received[0]), sent_ids(server.received[1]))


class ReportTests(Case):
    def test_local_report_keeps_unknowns_and_skips_bad_records(self):
        self.seed()
        (self.store / "junk.json").write_text("{")
        (self.store / "future.json").write_text(json.dumps({"schema": 2}))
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
        (self.tmp / "rows.jsonl").write_text("\n".join(lines * 2) + "\n")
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
