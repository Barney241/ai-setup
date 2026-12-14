import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "verify" / "verify"
PYTHON = sys.executable

CALC = "def add(a, b):\n    return a + b\n"
CALC_CLI = (
    "import sys\n"
    "from calc import add\n"
    "print('LOGNOISE')\n"
    "print(add(int(sys.argv[1]), int(sys.argv[2])))\n"
)
CALC_TEST = (
    "import unittest\n"
    "from calc import add\n"
    "class Add(unittest.TestCase):\n"
    "    def test_add(self):\n"
    "        self.assertEqual(add(2, 3), 5)\n"
)
JOURNEY = (
    "import subprocess, sys\n"
    "out = subprocess.run([sys.executable, 'calc_cli.py', '40', '2'], capture_output=True, text=True, check=True).stdout\n"
    "assert out.split()[-1] == '42', out\n"
)


def argv(*items):
    return "[" + ", ".join(json.dumps(item) for item in items) + "]"


class VerifyTemplate(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name)
        subprocess.run(["git", "init", "-q"], cwd=self.project, check=True)
        self.script = self.project / "verify"
        self.script.write_text(TEMPLATE.read_text())
        self.script.chmod(0o755)
        for name, text in {"calc.py": CALC, "calc_cli.py": CALC_CLI, "test_calc.py": CALC_TEST, "journey.py": JOURNEY}.items():
            (self.project / name).write_text(text)

    def configure(self, **commands):
        text = self.script.read_text()
        for name, value in commands.items():
            text = text.replace(f"\n{name} = []\n", f"\n{name} = {value}\n", 1)
        self.script.write_text(text)

    def configure_sample(self):
        self.configure(
            QUICK=argv(PYTHON, "-m", "unittest", "-q"),
            JOURNEY=argv(PYTHON, "journey.py"),
        )

    def verify(self, *args):
        return subprocess.run([str(self.script), *args], cwd=self.project, capture_output=True, text=True, timeout=60)

    def test_template_is_executable(self):
        self.assertTrue(os.access(TEMPLATE, os.X_OK))

    def test_fresh_project_proves_nothing(self):
        for mode in ("fast", "full"):
            result = self.verify(mode, "--json")
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertEqual(json.loads(result.stdout)["verdict"], "insufficient")

    def test_sample_project_journey_passes(self):
        self.configure_sample()
        result = self.verify("full", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["verdict"], "pass")
        self.assertEqual([c["status"] for c in report["checks"]], ["pass", "skipped", "pass"])
        self.assertNotIn("LOGNOISE", result.stdout)

    def test_check_output_never_reaches_json_stdout(self):
        self.configure(QUICK=argv(PYTHON, "-c", "print('LOG' + 'NOISE'); raise SystemExit(1)"))
        result = self.verify("fast", "--json")
        self.assertEqual(json.loads(result.stdout)["verdict"], "fail")
        self.assertNotIn("LOGNOISE", result.stdout)
        self.assertIn("LOGNOISE", result.stderr)

    def test_failed_assertion_fails(self):
        self.configure_sample()
        (self.project / "calc.py").write_text("def add(a, b):\n    return a - b\n")
        result = self.verify("full", "--json")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["verdict"], "fail")

    def test_failed_journey_fails_when_quick_passes(self):
        self.configure_sample()
        (self.project / "journey.py").write_text("assert False, 'journey broke'\n")
        result = self.verify("full")
        self.assertEqual(result.returncode, 1)
        self.assertIn("journey broke", result.stderr)

    def test_missing_tool_is_insufficient(self):
        self.configure(QUICK=argv("no-such-tool-for-verify"), JOURNEY=argv(PYTHON, "journey.py"))
        result = self.verify("full", "--json")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(json.loads(result.stdout)["checks"][0]["status"], "missing-tool")

    def test_failure_outranks_missing_tool(self):
        self.configure(QUICK=argv("no-such-tool-for-verify"), JOURNEY=argv(PYTHON, "-c", "raise SystemExit(1)"))
        self.assertEqual(self.verify("full").returncode, 1)

    def test_full_requires_journey_but_fast_does_not(self):
        self.configure(QUICK=argv(PYTHON, "-m", "unittest", "-q"))
        self.assertEqual(self.verify("fast").returncode, 0)
        self.assertEqual(self.verify("full").returncode, 3)

    def test_full_extra_runs_when_set(self):
        self.configure_sample()
        self.configure(FULL_EXTRA=argv(PYTHON, "-c", "raise SystemExit(1)"))
        self.assertEqual(self.verify("full").returncode, 1)

    def test_explain_runs_nothing_and_shows_config(self):
        marker = self.project / "ran"
        self.configure(QUICK=argv(PYTHON, "-c", f"open({str(marker)!r}, 'w')"))
        result = self.verify("explain")
        self.assertEqual(result.returncode, 0)
        self.assertFalse(marker.exists())
        self.assertIn("UNSET, edit JOURNEY", result.stdout)
        self.assertIn("full-extra: not set, skipped", result.stdout)
        self.assertIn("quick", json.loads(self.verify("explain", "--json").stdout)["fast"][0]["name"])

    def test_help_and_usage(self):
        helped = self.verify("--help")
        self.assertEqual(helped.returncode, 0)
        self.assertIn("QUICK", helped.stdout)
        for args in ([], ["bogus"], ["fast", "--nope"], ["fast", "full"]):
            result = self.verify(*args)
            self.assertEqual(result.returncode, 2, args)
            self.assertIn("usage:", result.stderr)

    def test_unstartable_command_is_insufficient(self):
        broken = self.project / "broken.sh"
        broken.write_text("#!/no/such/interpreter\n")
        broken.chmod(0o755)
        self.configure(QUICK=argv("./broken.sh"))
        result = self.verify("fast", "--json")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(json.loads(result.stdout)["checks"][0]["status"], "unrunnable")

    def test_malformed_config_is_insufficient(self):
        for config in ('[["true"], ["true"]]', '[b"true"]', '["tr\\u0000ue"]', '"true"'):
            with self.subTest(config=config):
                self.script.write_text(TEMPLATE.read_text())
                self.configure(QUICK=config)
                result = self.verify("fast", "--json")
                self.assertEqual(result.returncode, 3, result.stderr)
                self.assertEqual(json.loads(result.stdout)["checks"][0]["status"], "invalid")
                self.assertEqual(self.verify("explain").returncode, 0)
                self.assertEqual(self.verify("explain", "--json").returncode, 0)

    def interrupt_stubborn(self, *signals, pause=0.3):
        pidfile = self.project / "stubborn.pid"
        stubborn = (
            "import os, signal, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            f"open({str(pidfile)!r}, 'w').write(str(os.getpid()))\n"
            "print('ready', flush=True)\n"
            "time.sleep(60)\n"
        )
        (self.project / "stubborn.py").write_text(stubborn)
        self.configure(QUICK=argv(PYTHON, "stubborn.py"))
        process = subprocess.Popen([str(self.script), "fast"], cwd=self.project, stderr=subprocess.PIPE, text=True)
        self.addCleanup(process.kill)
        self.assertEqual(process.stderr.readline().strip(), "ready")
        for signum in signals:
            process.send_signal(signum)
            time.sleep(pause)
        process.communicate(timeout=20)
        child = int(pidfile.read_text())
        self.addCleanup(self.kill_quietly, child)
        deadline = time.time() + 10
        while self.running(child) and time.time() < deadline:
            time.sleep(0.05)
        self.assertFalse(self.running(child), "check process survived interruption")
        return process.returncode

    def test_interrupt_kills_process_that_ignores_term(self):
        self.assertEqual(self.interrupt_stubborn(signal.SIGTERM), 128 + signal.SIGTERM)

    def test_signal_burst_during_teardown_still_kills_the_group(self):
        burst = [signal.SIGTERM, signal.SIGINT, signal.SIGHUP] * 30
        code = self.interrupt_stubborn(*burst, pause=0.005)
        self.assertEqual(code, 128 + signal.SIGTERM)

    def test_repeated_signal_still_finishes_teardown(self):
        code = self.interrupt_stubborn(signal.SIGINT, signal.SIGINT, signal.SIGTERM)
        self.assertEqual(code, 128 + signal.SIGINT)

    def test_hangup_is_an_interrupt(self):
        self.assertEqual(self.interrupt_stubborn(signal.SIGHUP), 128 + signal.SIGHUP)

    def test_interrupt_stops_descendants(self):
        pidfile = self.project / "grandchild.pid"
        hang = (
            "import subprocess, sys, time\n"
            f"child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            f"open({str(pidfile)!r}, 'w').write(str(child.pid))\n"
            "time.sleep(60)\n"
        )
        (self.project / "hang.py").write_text(hang)
        self.configure(QUICK=argv(PYTHON, "hang.py"))
        process = subprocess.Popen([str(self.script), "fast"], cwd=self.project, stderr=subprocess.PIPE, text=True)
        deadline = time.time() + 20
        while not pidfile.exists() or not pidfile.read_text():
            self.assertLess(time.time(), deadline)
            time.sleep(0.05)
        grandchild = int(pidfile.read_text())
        self.addCleanup(self.kill_quietly, grandchild)
        process.send_signal(signal.SIGTERM)
        process.communicate(timeout=20)
        self.assertEqual(process.returncode, 128 + signal.SIGTERM)
        deadline = time.time() + 10
        while time.time() < deadline:
            if not self.running(grandchild):
                return
            time.sleep(0.05)
        self.fail("grandchild survived interruption")

    def running(self, pid):
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except FileNotFoundError:
            return False
        return state != "Z"

    def kill_quietly(self, pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


if __name__ == "__main__":
    unittest.main()
