import json
import re
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "verify" / "verify"
PYTHON = sys.executable
ROOT_UID_SEEN_HERE = os.stat("/").st_uid
ROOT_USER_SEEN_HERE = ROOT_UID_SEEN_HERE or "root"
ROOT_CHECKS = {
    "verify": {"st_uid in (0, ": f"st_uid in ({ROOT_UID_SEEN_HERE}, ", "st_uid == 0": f"st_uid == {ROOT_UID_SEEN_HERE}"},
    "sh": {"-user root": f"-user {ROOT_USER_SEEN_HERE}"},
}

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


def rewrite(path, replacements):
    text = path.read_text()
    for old, new in replacements.items():
        if old not in text:
            raise AssertionError(f"{path.name} no longer contains {old!r}")
        text = text.replace(old, new)
    path.write_text(text)


def install(template, target):
    shutil.copy(template, target)
    rewrite(target, ROOT_CHECKS[template.name])


class ProjectCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name)
        subprocess.run(["git", "init", "-q"], cwd=self.project, check=True)
        self.script = self.project / "verify"
        install(TEMPLATE, self.script)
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



class VerifyTemplate(ProjectCase):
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
                install(TEMPLATE, self.script)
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


MAKE_DIR = Path(__file__).resolve().parent.parent / "templates" / "make"
HELPER_STUB = (
    "#!/usr/bin/env python3\n"
    "import json, os, sys\n"
    "with open(os.environ['STUB_LOG'], 'a') as handle:\n"
    "    handle.write(json.dumps({'argv': sys.argv[1:], 'active': os.environ.get('AI_SETUP_GATE_ACTIVE')}) + '\\n')\n"
    "code = int(os.environ.get('STUB_REFUSE', '0'))\n"
    "if code:\n"
    "    sys.exit(code)\n"
    "split = sys.argv.index('--')\n"
    "os.execv(sys.argv[split + 1], sys.argv[split + 1:])\n"
)


class SchedulingHome(ProjectCase):
    def setUp(self):
        super().setUp()
        self.home = self.project / "home"
        self.helper = self.home / ".agents" / "skills" / "prove" / "scripts" / "local-gate"
        self.helper.parent.mkdir(parents=True)
        self.helper.write_text(HELPER_STUB)
        self.helper.chmod(0o755)
        self.log = self.project / "helper.log"
        self.environment = {k: v for k, v in os.environ.items() if k not in ("CI", "GITHUB_ACTIONS") and not k.startswith("AI_SETUP_")}
        self.environment.update(HOME=str(self.home), STUB_LOG=str(self.log), AI_SETUP_LOCAL_GATE="on")
        self.configure_sample()

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def label(self, name="demo"):
        text = self.script.read_text().replace('GATE_PROJECT = ""', f'GATE_PROJECT = "{name}"', 1)
        self.script.write_text(text)

    def run_verify(self, *args, **extra):
        return subprocess.run([str(self.script), *args], cwd=self.project, capture_output=True, text=True, timeout=120, env=dict(self.environment, **extra))


class ScheduledVerifyTests(SchedulingHome):
    def test_a_labelled_project_takes_one_slot_for_the_whole_run_and_keeps_stdout_and_status(self):
        self.label()
        done = self.run_verify("full", "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["verdict"], "pass")
        (call,) = self.calls()
        self.assertEqual(call["argv"][:4], ["demo", "verify-full", "test", "--"])
        self.assertNotIn(self.project.name, json.dumps(call["argv"][:3]))

    def test_the_label_is_the_project_constant_never_the_directory_name(self):
        done = self.run_verify("fast")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.calls(), [])
        self.label("chosen.name")
        self.run_verify("fast")
        self.assertEqual(self.calls()[0]["argv"][0], "chosen.name")

    def test_an_invalid_label_runs_plainly(self):
        for bad in ("a b", "x/y", "", "$(id)", "a" * 65):
            with self.subTest(bad=bad):
                install(TEMPLATE, self.script)
                self.configure_sample()
                self.label(bad)
                self.assertEqual(self.run_verify("fast").returncode, 0)
                self.assertEqual(self.calls(), [])

    def test_the_inner_run_does_not_schedule_again(self):
        self.label()
        self.run_verify("fast")
        self.assertEqual(len(self.calls()), 1)
        self.log.unlink()
        self.assertEqual(self.run_verify("fast", AI_SETUP_GATE_ACTIVE="1").returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_ci_nesting_and_the_off_switch_run_plainly(self):
        self.label()
        for extra in ({"CI": ""}, {"GITHUB_ACTIONS": "true"}, {"AI_SETUP_CI_PARENT": "a" * 32, "AI_SETUP_CI_JOB_RUN": "b" * 32}, {"AI_SETUP_LOCAL_GATE": "off"}):
            with self.subTest(extra=extra):
                self.assertEqual(self.run_verify("fast", **extra).returncode, 0)
                self.assertEqual(self.calls(), [])

    def test_explain_and_help_never_schedule(self):
        self.label()
        for args in (("explain",), ("explain", "--json"), ("-h",), ("bogus",)):
            self.run_verify(*args)
        self.assertEqual(self.calls(), [])

    def test_a_missing_helper_runs_plainly_with_no_new_output(self):
        baseline = self.run_verify("full", "--json")
        self.label()
        self.helper.unlink()
        plain = self.run_verify("full", "--json")
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertEqual((plain.stdout, plain.stderr.count("\n")), (baseline.stdout, baseline.stderr.count("\n")))
        self.assertEqual(json.loads(plain.stdout)["verdict"], "pass")

    def test_an_untrusted_helper_is_never_run(self):
        self.label()
        self.helper.chmod(0o777)
        self.assertEqual(self.run_verify("fast").returncode, 0)
        self.assertEqual(self.calls(), [])
        self.helper.chmod(0o644)
        self.assertEqual(self.run_verify("fast").returncode, 0)
        self.assertEqual(self.calls(), [])
        self.helper.chmod(0o755)
        self.helper.parent.chmod(0o777)
        self.addCleanup(self.helper.parent.chmod, 0o755)
        self.assertEqual(self.run_verify("fast").returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_a_helper_in_a_directory_owned_by_another_user_is_never_run(self):
        self.label()
        rewrite(self.script, {"os.geteuid()": "os.geteuid() + 1"})
        self.assertEqual(self.run_verify("fast").returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_a_refused_slot_gives_the_insufficient_verdict_in_json_and_text(self):
        self.label()
        for code in (70, 75):
            with self.subTest(code=code):
                done = self.run_verify("fast", "--json", STUB_REFUSE=str(code))
                self.assertEqual(done.returncode, 3)
                report = json.loads(done.stdout)
                self.assertEqual((report["verdict"], report["exit"]), ("insufficient", 3))
                self.assertEqual(report["checks"][0]["status"], "unrunnable")
                text = self.run_verify("fast", STUB_REFUSE=str(code))
                self.assertEqual(text.returncode, 3)
                self.assertIn("insufficient: fast", text.stdout)

    def test_failure_and_missing_check_statuses_pass_through_the_helper(self):
        self.label()
        self.configure(FULL_EXTRA=argv(PYTHON, "-c", "raise SystemExit(4)"))
        self.assertEqual(self.run_verify("full").returncode, 1)
        install(TEMPLATE, self.script)
        self.label()
        self.assertEqual(self.run_verify("fast", "--json").returncode, 3)

    def test_a_signal_gives_the_signal_status_even_when_the_helper_reports_a_kill(self):
        self.label()
        self.helper.write_text(
            "#!/usr/bin/env python3\nimport os, signal, sys, time\n"
            "signal.signal(signal.SIGTERM, lambda *_: os._exit(137))\n"
            "print('ready', file=sys.stderr, flush=True)\ntime.sleep(60)\n"
        )
        process = subprocess.Popen([str(self.script), "fast"], cwd=self.project, stderr=subprocess.PIPE, text=True, env=self.environment)
        self.addCleanup(process.kill)
        self.assertEqual(process.stderr.readline().strip(), "ready")
        process.send_signal(signal.SIGTERM)
        process.communicate(timeout=60)
        self.assertEqual(process.returncode, 128 + signal.SIGTERM)

    def test_a_signal_reaches_the_inner_run_and_gives_the_signal_status(self):
        install(TEMPLATE, self.script)
        self.label()
        pidfile = self.project / "stubborn.pid"
        (self.project / "stubborn.py").write_text(
            "import os, signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            f"open({str(pidfile)!r}, 'w').write(str(os.getpid()))\nprint('ready', flush=True)\ntime.sleep(60)\n"
        )
        self.configure(QUICK=argv(PYTHON, "stubborn.py"))
        process = subprocess.Popen([str(self.script), "fast"], cwd=self.project, stderr=subprocess.PIPE, text=True, env=self.environment)
        self.addCleanup(process.kill)
        self.assertEqual(process.stderr.readline().strip(), "ready")
        process.send_signal(signal.SIGTERM)
        process.communicate(timeout=60)
        self.assertEqual(process.returncode, 128 + signal.SIGTERM)
        child = int(pidfile.read_text())
        deadline = time.time() + 10
        while Path(f"/proc/{child}").exists() and time.time() < deadline:
            time.sleep(0.05)
        self.assertFalse(Path(f"/proc/{child}").exists())

    def test_a_helper_that_cannot_start_falls_back_to_a_plain_run(self):
        self.label()
        self.helper.write_text("#!/nonexistent/interpreter\n")
        self.assertEqual(self.run_verify("fast").returncode, 0)
        self.assertEqual(self.calls(), [])


class OptInTests(SchedulingHome):
    def test_verify_schedules_only_on_the_exact_word_on(self):
        self.label()
        for value in (None, "", "ON", "1", "true", "yes", "off", " on"):
            with self.subTest(value=value):
                env = {k: v for k, v in self.environment.items() if k != "AI_SETUP_LOCAL_GATE"}
                if value is not None:
                    env["AI_SETUP_LOCAL_GATE"] = value
                self.log.unlink(missing_ok=True)
                done = subprocess.run([str(self.script), "fast"], cwd=self.project, capture_output=True, text=True, timeout=120, env=env)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(self.calls(), [])

    def test_make_skips_the_wrapper_entirely_and_keeps_its_shell_unless_on(self):
        shutil.copy(MAKE_DIR / "gate.mk", self.project / "gate.mk")
        (self.project / "scripts" / "gate").mkdir(parents=True)
        install(MAKE_DIR / "gate" / "sh", self.project / "scripts" / "gate" / "sh")
        (self.project / "Makefile").write_text(
            "GATE_PROJECT := demo\ninclude gate.mk\n.PHONY: test\n$(eval $(call gate_target,test,test))\ntest:\n\t@echo $(SHELL)\n"
        )
        for value, scheduled in ((None, False), ("", False), ("ON", False), ("off", False), ("on", True)):
            with self.subTest(value=value):
                env = {k: v for k, v in self.environment.items() if k != "AI_SETUP_LOCAL_GATE"}
                if value is not None:
                    env["AI_SETUP_LOCAL_GATE"] = value
                self.log.unlink(missing_ok=True)
                done = subprocess.run(["make", "--no-print-directory", "test"], cwd=self.project, capture_output=True, text=True, timeout=60, env=env)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(bool(self.calls()), scheduled)
                self.assertEqual("gate/sh" in done.stdout, scheduled, done.stdout)


class SchedulingEdgeTests(SchedulingHome):
    def test_labels_the_helper_would_reject_run_plainly(self):
        for name in (".demo", "-demo", "_demo"):
            with self.subTest(name=name):
                self.script.write_text(re.sub(r'GATE_PROJECT = ".*"', f'GATE_PROJECT = "{name}"', self.script.read_text(), count=1))
                done = self.run_verify("fast", "--json")
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(self.calls(), [])

    def test_a_lone_or_malformed_parent_marker_does_not_suppress_scheduling(self):
        self.label()
        for extra in ({"AI_SETUP_CI_PARENT": ""}, {"AI_SETUP_CI_JOB_RUN": "nope"}, {"AI_SETUP_CI_PARENT": "a" * 32}):
            with self.subTest(extra=extra):
                self.assertEqual(self.run_verify("fast", **extra).returncode, 0)
                self.assertEqual(len(self.calls()), 1)
                self.log.unlink()

    def test_a_valid_parent_pair_keeps_it_plain(self):
        self.label()
        self.assertEqual(self.run_verify("fast", AI_SETUP_CI_PARENT="a" * 32, AI_SETUP_CI_JOB_RUN="b" * 32).returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_a_helper_reached_through_a_group_writable_original_ancestor_is_not_run(self):
        self.label()
        real = self.project / "real-scripts"
        self.helper.parent.rename(real)
        self.helper.parent.symlink_to(real)
        self.helper.parent.parent.chmod(0o775)
        done = self.run_verify("fast")
        self.helper.parent.parent.chmod(0o755)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.calls(), [])


    def test_a_symlink_hop_through_a_group_writable_directory_is_not_run(self):
        self.label()
        shared = self.project / "shared"
        shared.mkdir()
        real = self.project / "real-scripts"
        self.helper.parent.rename(real)
        (shared / "hop").symlink_to(real)
        self.helper.parent.symlink_to(shared / "hop")
        shared.chmod(0o775)
        done = self.run_verify("fast")
        shared.chmod(0o755)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.calls(), [])


class MakeGateTests(SchedulingHome):
    def setUp(self):
        super().setUp()
        scripts = self.project / "scripts"
        (scripts / "gate").mkdir(parents=True)
        install(MAKE_DIR / "gate" / "sh", scripts / "gate" / "sh")
        shutil.copy(MAKE_DIR / "gate.mk", self.project / "gate.mk")
        self.write_makefile('GATE_PROJECT := demo\n')

    def write_makefile(self, head):
        (self.project / "Makefile").write_text(
            head
            + "include gate.mk\n.PHONY: test fmt\n$(eval $(call gate_target,test,test))\n"
            + "test:\n\t@echo one\n\t@x=1; if [ \"$$x\" = 1 ]; then echo compound; fi\n\t@exit $(TEST_EXIT)\nfmt:\n\t@echo plain\n"
        )

    def make(self, *args, **extra):
        return subprocess.run(["make", "--no-print-directory", *args], cwd=self.project, capture_output=True, text=True, timeout=60, env=dict(self.environment, **extra))

    def test_the_ordinary_make_command_is_scheduled_with_fixed_labels_and_unchanged_recipes(self):
        done = self.make("test", TEST_EXIT="0")
        self.assertEqual((done.returncode, done.stdout), (0, "one\ncompound\n"))
        self.assertTrue(self.calls())
        for call in self.calls():
            self.assertEqual(call["argv"][:4], ["demo", "test", "test", "--"])

    def test_make_status_and_other_targets_are_untouched(self):
        self.assertEqual(self.make("test", TEST_EXIT="3").returncode, 2)
        self.log.unlink()
        self.assertEqual(self.make("fmt").stdout, "plain\n")
        self.assertEqual(self.calls(), [])

    def test_without_a_project_label_make_is_exactly_as_before(self):
        self.write_makefile("")
        done = self.make("test", TEST_EXIT="0")
        self.assertEqual((done.returncode, done.stdout), (0, "one\ncompound\n"))
        self.assertEqual(self.calls(), [])

    def test_an_absent_or_untrusted_helper_or_launcher_leaves_make_as_before(self):
        for breakage in ("missing", "writable", "launcher"):
            with self.subTest(breakage=breakage):
                self.helper.chmod(0o755)
                self.helper.parent.chmod(0o755)
                if breakage == "missing":
                    self.helper.unlink()
                if breakage == "writable":
                    self.helper.chmod(0o777)
                if breakage == "launcher":
                    (self.project / "scripts" / "gate" / "sh").unlink()
                done = self.make("test", TEST_EXIT="0")
                self.assertEqual((done.returncode, done.stdout), (0, "one\ncompound\n"), breakage)
                self.assertEqual(self.calls(), [])
                self.helper.write_text(HELPER_STUB)
                self.helper.chmod(0o755)
                install(MAKE_DIR / "gate" / "sh", self.project / "scripts" / "gate" / "sh")

    def test_ci_nesting_and_the_off_switch_keep_make_plain(self):
        for extra in ({"CI": "1"}, {"AI_SETUP_CI_PARENT": "a" * 32, "AI_SETUP_CI_JOB_RUN": "b" * 32}, {"AI_SETUP_GATE_ACTIVE": "1"}, {"AI_SETUP_LOCAL_GATE": "off"}):
            with self.subTest(extra=extra):
                self.assertEqual(self.make("test", TEST_EXIT="0", **extra).returncode, 0)
                self.assertEqual(self.calls(), [])

    def test_a_label_that_is_not_plain_is_refused_by_the_launcher(self):
        self.write_makefile("GATE_PROJECT := bad name\n")
        self.assertEqual(self.make("test", TEST_EXIT="0").returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_a_recipe_that_needs_oneshell_or_another_shell_is_never_changed(self):
        for extra in ({}, {"CI": "1"}):
            with self.subTest(extra=extra):
                (self.project / "Makefile").write_text(
                    "GATE_PROJECT := demo\ninclude gate.mk\n.ONESHELL:\n.PHONY: test\n$(eval $(call gate_target,test,test))\n"
                    "test:\n\t@echo one\n\t@echo two\n"
                )
                done = self.make("test", **extra)
                self.assertEqual((done.returncode, done.stdout), (0, "one\ntwo\n"), done.stderr)
        (self.project / "Makefile").write_text(
            "SHELL := $(shell command -v bash)\nGATE_PROJECT := demo\ninclude gate.mk\n.PHONY: test\n$(eval $(call gate_target,test,test))\ntest:\n\t@[[ 1 == 1 ]] && echo bash\n"
        )
        self.log.unlink(missing_ok=True)
        done = self.make("test")
        self.assertEqual((done.returncode, done.stdout), (0, "bash\n"), done.stderr)
        self.assertEqual(self.calls(), [])

    def test_prerequisites_never_borrow_the_parent_targets_slot_or_labels(self):
        (self.project / "Makefile").write_text(
            "GATE_PROJECT := demo\ninclude gate.mk\n.PHONY: test prereq\n$(eval $(call gate_target,test,test))\n"
            "test: prereq\n\t@echo main\nprereq:\n\t@echo pre\n"
        )
        done = self.make("test")
        self.assertEqual((done.returncode, done.stdout), (0, "pre\nmain\n"), done.stderr)
        self.assertEqual([call["argv"][:3] for call in self.calls()], [["demo", "test", "test"]])

    def test_a_symlink_hop_through_a_group_writable_directory_and_a_missing_env_program_leave_make_plain(self):
        self.helper.write_text("#!/usr/bin/env -S nonexistent-program-xyz -I\n")
        done = self.make("test", TEST_EXIT="0")
        self.assertEqual((done.returncode, done.stdout), (0, "one\ncompound\n"), done.stderr)
        self.helper.write_text(HELPER_STUB)
        self.helper.chmod(0o755)
        shared = self.project / "shared"
        shared.mkdir()
        real = self.project / "real-scripts"
        self.helper.parent.rename(real)
        (shared / "hop").symlink_to(real)
        self.helper.parent.symlink_to(shared / "hop")
        shared.chmod(0o775)
        done = self.make("test", TEST_EXIT="0")
        shared.chmod(0o755)
        self.assertEqual((done.returncode, done.stdout), (0, "one\ncompound\n"), done.stderr)
        self.assertEqual(self.calls(), [])

    def test_a_helper_started_through_env_with_split_flags_is_still_used(self):
        self.helper.write_text(HELPER_STUB.replace("#!/usr/bin/env python3", "#!/usr/bin/env -S python3 -I", 1))
        done = self.make("test", TEST_EXIT="0")
        self.assertEqual((done.returncode, done.stdout), (0, "one\ncompound\n"), done.stderr)
        self.assertTrue(self.calls())

    def test_a_prerequisite_keeps_the_callers_own_gate_variables(self):
        (self.project / "Makefile").write_text(
            "GATE_PROJECT := demo\ninclude gate.mk\n.PHONY: test prereq\n$(eval $(call gate_target,test,test))\n"
            "test: prereq\n\t@true\nprereq:\n\t@echo $$GATE_JOB\n"
        )
        done = self.make("test", GATE_JOB="mine")
        self.assertEqual((done.returncode, done.stdout), (0, "mine\n"), done.stderr)

    def test_a_group_writable_original_ancestor_or_a_missing_interpreter_leaves_make_plain(self):
        self.helper.write_text("#!/nonexistent/interpreter\n")
        done = self.make("test", TEST_EXIT="0")
        self.assertEqual((done.returncode, done.stdout), (0, "one\ncompound\n"), done.stderr)
        self.helper.write_text(HELPER_STUB)
        self.helper.chmod(0o755)
        real = self.project / "real-scripts"
        self.helper.parent.rename(real)
        self.helper.parent.symlink_to(real)
        self.helper.parent.parent.chmod(0o775)
        done = self.make("test", TEST_EXIT="0")
        self.helper.parent.parent.chmod(0o755)
        self.assertEqual((done.returncode, done.stdout), (0, "one\ncompound\n"), done.stderr)
        self.assertEqual(self.calls(), [])

    def test_a_helper_in_a_directory_owned_by_another_user_leaves_make_plain(self):
        rewrite(self.project / "scripts" / "gate" / "sh", {"me=$(id -u)": "me=$(($(id -u) + 1))"})
        self.assertEqual(self.make("test", TEST_EXIT="0").returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_the_helper_refusal_ends_the_make_recipe_with_its_status(self):
        done = self.make("test", TEST_EXIT="0", STUB_REFUSE="75")
        self.assertEqual(done.returncode, 2)
        self.assertEqual(done.stdout, "")
