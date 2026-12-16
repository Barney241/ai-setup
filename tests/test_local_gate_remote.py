import json
import os
import pathlib
import shutil
import signal
import stat
import subprocess
import sys
import textwrap
import unittest

from test_local_gate import RUN_A, RUN_B, TOOL, Case, wait_for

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
            sys.exit(128 + number)
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(number, stop)
        open(out + ".ready", "w").close()
        time.sleep(30)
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
        self.unowned = source.replace(configured, f"GATE_CONFIG = {str(self.gate_config)!r}")
        owners = "ROOT_UIDS = (0, os.stat(os.sep).st_uid)"
        self.assertEqual(source.count(owners), 1)
        helper.write_text(self.unowned.replace(owners, f"ROOT_UIDS = ({os.getuid()},)"))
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

    def run_gate(self, command=UNIT, labels=("ai-setup", "unit", "test"), flags=(), env=None):
        return self.gate(*flags, *labels, "--", *command, env=env, cwd=self.checkout)

    def dispatches(self):
        if not self.client_log.exists():
            return []
        return [json.loads(line) for line in self.client_log.read_text().splitlines()]

    def local_runs(self):
        return len(self.local_log.read_text()) if self.local_log.exists() else 0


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


if __name__ == "__main__":
    unittest.main()
