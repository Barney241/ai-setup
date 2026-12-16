import importlib.machinery
import importlib.util
import json
import os
import pathlib
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
GATE = ROOT / "skills" / "prove" / "scripts" / "local-gate"
TOOL = ROOT / "bin" / "ai-setup-ci"
RUN_A = "a" * 32
RUN_B = "b" * 32

STUB = textwrap.dedent(
    """
    import json, os, sys
    out = os.environ["STUB_OUT"]
    if sys.argv[1:2] == ["status"]:
        with open(out + ".status", "a") as handle:
            handle.write(json.dumps(sys.argv[1:]) + "\\n")
        mode = os.environ.get("STUB_STATUS")
        if mode == "bad":
            sys.exit(1)
        if mode in ("slow", "delay2"):
            import time
            if os.environ.get("STUB_PID"):
                open(os.environ["STUB_PID"], "w").write(str(os.getpid()))
            time.sleep(30 if mode == "slow" else 2)
        cpus = {"zero": 0, "bool": True}.get(mode, int(os.environ.get("STUB_CPUS", "8")))
        print(json.dumps({"cpu_budget": cpus, "memory_budget_bytes": int(os.environ.get("STUB_MEMORY", str(16 << 30)))}))
        sys.exit(1 if mode == "failjson" else 0)
    if "--help" in sys.argv:
        mode = os.environ.get("STUB_SCHEDULES")
        if mode == "1":
            print("usage: run [--cpus N] [--memory SIZE] [--exclusive] [--max-wait SECONDS]")
        elif mode == "2":
            print("usage: run [--exclusive] [--max-wait SECONDS]")
        elif mode == "nomemory":
            print("usage: run [--cpus N] [--max-wait SECONDS]")
        elif mode == "prefix":
            print("usage: run [--exclusive_x] [--max-wait SECONDS]")
        elif mode == "badflags":
            sys.stdout.buffer.write(b"\\xff --exclusive --max-wait")
        elif mode == "bad":
            sys.stdout.buffer.write(b"\\xff\\xfe")
        else:
            print("usage: run [--job J] [--step S]")
        sys.exit(0)
    with open(out, "a") as handle:
        handle.write(json.dumps({
            "argv": sys.argv[1:],
            "isolated": bool(sys.flags.isolated),
            "no_site": bool(sys.flags.no_site),
            "grace": os.environ.get("AI_SETUP_CI_GRACE_SECONDS"),
        }) + "\\n")
    sys.exit(int(os.environ.get("STUB_EXIT", "0")))
    """
)

SPAWNER = textwrap.dedent(
    """
    import os, signal, subprocess, sys, time
    out = sys.argv[1]
    if sys.argv[2] == "stubborn":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    child = subprocess.Popen(["sleep", "300"])
    detached = subprocess.Popen(["sleep", "301"], start_new_session=True)
    for name, pid in (("cmd", os.getpid()), ("child", child.pid), ("detached", detached.pid)):
        with open(os.path.join(out, name), "w") as handle:
            handle.write(str(pid))
    while True:
        time.sleep(0.05)
    """
)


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


def load_gate(path):
    loader = importlib.machinery.SourceFileLoader("local_gate", str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


class Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = pathlib.Path(temporary.name)
        self.store = self.tmp / "store"
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.stub_log = self.tmp / "stub.log"
        clean = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("AI_SETUP_", "GITHUB_", "RUNNER_", "STUB_")) and k != "CI"
        }
        self.env = dict(
            clean,
            AI_SETUP_LOCAL_GATE="on",
            AI_SETUP_CI_DIR=str(self.store),
            AI_SETUP_CI_QUEUE_DIR=str(self.tmp / "default-queue"),
            XDG_CACHE_HOME=str(self.tmp / "cache"),
            STUB_OUT=str(self.stub_log),
        )
        self.tree = self.make_tree(self.tmp / "tree", TOOL)

    def make_tree(self, root, tool_source=None, tool_text=None):
        scripts = root / "skills" / "prove" / "scripts"
        scripts.mkdir(parents=True)
        shutil.copy(GATE, scripts / "local-gate")
        (scripts / "local-gate").chmod(0o755)
        if tool_source or tool_text:
            (root / "bin").mkdir()
            target = root / "bin" / "ai-setup-ci"
            if tool_text is not None:
                target.write_text(tool_text)
            else:
                shutil.copy(tool_source, target)
            target.chmod(0o755)
        return root

    def stub_tree(self, name="stubbed"):
        return self.make_tree(self.tmp / name, tool_text=STUB)

    def gate_path(self, tree=None):
        return (tree or self.tree) / "skills" / "prove" / "scripts" / "local-gate"

    def gate_argv(self, tree, *args):
        return [sys.executable, "-IS", str(self.gate_path(tree)), *args]

    def gate(self, *args, tree=None, env=None, **kwargs):
        merged = {k: v for k, v in dict(self.env, **(env or {})).items() if v is not None}
        return subprocess.run(
            self.gate_argv(tree or self.tree, *args), env=merged, capture_output=True, text=True, timeout=60, **kwargs
        )

    def spawn(self, *args, tree=None, env=None, **kwargs):
        merged = dict(self.env, **(env or {}))
        return subprocess.Popen(self.gate_argv(tree or self.tree, *args), env=merged, **kwargs)

    def records(self):
        return [json.loads(path.read_text()) for path in sorted(self.store.glob("*.json"))]

    def stub_calls(self):
        if not self.stub_log.exists():
            return []
        return [json.loads(line) for line in self.stub_log.read_text().splitlines()]

    def marker(self, name="ran"):
        return self.out / name

    def gate_without_tools(self, tree, *args):
        launcher = self.tmp / "launcher.py"
        launcher.write_text(
            textwrap.dedent(
                f"""
                import importlib.machinery, importlib.util, sys
                path = {str(self.gate_path(tree))!r}
                loader = importlib.machinery.SourceFileLoader("gate", path)
                module = importlib.util.module_from_spec(importlib.util.spec_from_loader("gate", loader))
                loader.exec_module(module)
                module.packaged_candidates = lambda: []
                module.main(sys.argv[1:], path)
                """
            )
        )
        return subprocess.run(
            [sys.executable, "-IS", str(launcher), *args], env=self.env, capture_output=True, text=True, timeout=60
        )


class RecordingTests(Case):
    def test_one_safe_record_per_gate_with_the_approved_labels(self):
        done = self.gate("demo", "unit", "test", "--", "sh", "-c", "exit 0")
        self.assertEqual(done.returncode, 0, done.stderr)
        (record,) = self.records()
        self.assertEqual(
            (record["project"], record["job"], record["step"], record["phase"], record["exit_code"]),
            ("demo", "unit", "unit", "test", 0),
        )
        self.assertNotIn("argv", record)

    def test_exit_status_streams_and_cwd_are_the_commands(self):
        work = self.tmp / "work"
        work.mkdir()
        script = "import os,sys; sys.stdout.write(sys.stdin.read().upper()); sys.stderr.write(os.getcwd()); sys.exit(7)"
        done = self.gate("demo", "unit", "test", "--", sys.executable, "-c", script, cwd=work, input="abc")
        self.assertEqual(done.returncode, 7)
        self.assertEqual(done.stdout, "ABC")
        self.assertEqual(done.stderr, str(work.resolve()))
        self.assertEqual(self.records()[0]["exit_code"], 7)

    def test_arguments_are_native_and_never_evaluated(self):
        hostile = f"$(touch {self.marker()}) ; touch {self.marker()} `touch {self.marker()}` 'q\"uote"
        script = "import sys; print(sys.argv[1], end='')"
        done = self.gate("demo", "unit", "test", "--", sys.executable, "-c", script, hostile)
        self.assertEqual(done.stdout, hostile)
        self.assertFalse(self.marker().exists())

    def test_added_environment_is_only_the_ci_linkage_and_a_default_grace(self):
        script = "import os,json; print(json.dumps(sorted(k for k in os.environ if k.startswith('AI_SETUP_'))))"
        done = self.gate("demo", "unit", "test", "--", sys.executable, "-c", script, env={"AI_SETUP_LOCAL_GATE_SCHEDULE": "off"})
        added = set(json.loads(done.stdout)) - {"AI_SETUP_CI_DIR", "AI_SETUP_CI_QUEUE_DIR", "AI_SETUP_LOCAL_GATE", "AI_SETUP_LOCAL_GATE_SCHEDULE"}
        self.assertEqual(
            added, {"AI_SETUP_CI_JOB_RUN", "AI_SETUP_CI_PARENT", "AI_SETUP_CI_DEPTH", "AI_SETUP_CI_GRACE_SECONDS"}
        )
        reserved = self.gate("demo", "unit", "test", "--", sys.executable, "-c", script)
        self.assertEqual(
            set(json.loads(reserved.stdout)) - {"AI_SETUP_CI_DIR", "AI_SETUP_CI_QUEUE_DIR", "AI_SETUP_LOCAL_GATE"},
            added | {"AI_SETUP_CI_SLOT"},
        )

    def test_default_grace_is_25_seconds_and_a_configured_one_wins(self):
        script = "import os; print(os.environ['AI_SETUP_CI_GRACE_SECONDS'], end='')"
        default = self.gate("demo", "unit", "test", "--", sys.executable, "-c", script)
        configured = self.gate(
            "demo", "unit", "test", "--", sys.executable, "-c", script, env={"AI_SETUP_CI_GRACE_SECONDS": "3"}
        )
        self.assertEqual((default.stdout, configured.stdout), ("25", "3"))

    def test_an_inherited_job_run_survives(self):
        script = "import os; print(os.environ['AI_SETUP_CI_JOB_RUN'], end='')"
        done = self.gate(
            "demo", "unit", "test", "--", sys.executable, "-c", script, env={"AI_SETUP_CI_JOB_RUN": RUN_A}
        )
        self.assertEqual(done.stdout, RUN_A)
        self.assertEqual(self.records()[0]["job_run_id"], RUN_A)

    def test_sentinels_stay_out_of_the_private_spool(self):
        sentinel = "SENTINEL-" + "7f3a9c1e5b2d4086"
        script = "import sys; print(sys.argv[1]); sys.stderr.write(sys.argv[1])"
        done = self.gate(
            "demo", "unit", "test", "--", sys.executable, "-c", script, sentinel, env={"SENTINEL_ENV": sentinel}
        )
        self.assertIn(sentinel, done.stdout)
        spool = b"".join(path.read_bytes() for path in self.store.iterdir())
        self.assertNotIn(sentinel.encode(), spool)
        self.assertEqual(stat.S_IMODE(self.store.stat().st_mode), 0o700)
        for path in self.store.iterdir():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)


class PlainRunTests(Case):
    def assert_plain(self, env=None, labels=("demo", "unit", "test")):
        script = f"import os,sys; open({str(self.marker())!r}, 'a').write('x'); print(os.environ.get('AI_SETUP_CI_JOB_RUN', '-'), end=''); sys.exit(5)"
        done = self.gate(*labels, "--", sys.executable, "-c", script, env=env)
        self.assertEqual(done.returncode, 5, done.stderr)
        self.assertEqual(self.marker().read_text(), "x")
        self.assertFalse(self.store.exists() and list(self.store.iterdir()))
        return done

    def test_disabled(self):
        self.assert_plain({"AI_SETUP_LOCAL_GATE": "off"})

    def test_ci(self):
        self.assert_plain({"CI": "true"})

    def test_github_actions(self):
        self.assert_plain({"GITHUB_ACTIONS": "true"})

    def test_a_valid_nested_parent_adds_no_second_run(self):
        done = self.assert_plain({"AI_SETUP_CI_PARENT": RUN_A, "AI_SETUP_CI_JOB_RUN": RUN_B})
        self.assertEqual(done.stdout, RUN_B)

    def test_an_empty_ci_value_still_counts_as_ci(self):
        self.assert_plain({"CI": ""})

    def test_an_explicitly_empty_grace_is_left_to_the_tool(self):
        script = "import os; print(repr(os.environ['AI_SETUP_CI_GRACE_SECONDS']), end='')"
        done = self.gate(
            "demo", "unit", "test", "--", sys.executable, "-c", script, env={"AI_SETUP_CI_GRACE_SECONDS": ""}
        )
        self.assertEqual(done.stdout, "''")

    def test_sigpipe_starts_at_its_default_in_the_command_with_or_without_metrics(self):
        script = "grep SigIgn /proc/self/status"
        for env in ({}, {"AI_SETUP_LOCAL_GATE": "off"}):
            done = self.gate(
                "demo", "unit", "test", "--", "sh", "-c", script, env=env,
                preexec_fn=lambda: signal.signal(signal.SIGPIPE, signal.SIG_IGN),
            )
            ignored = int(done.stdout.split()[1], 16)
            self.assertFalse(ignored & (1 << (signal.SIGPIPE - 1)), (env, done.stdout))

    def test_a_malformed_parent_is_not_nested(self):
        done = self.gate(
            "demo", "unit", "test", "--", "true", env={"AI_SETUP_CI_PARENT": "nope", "AI_SETUP_CI_JOB_RUN": RUN_B}
        )
        self.assertEqual(done.returncode, 0)
        self.assertEqual(len(self.records()), 1)

    def test_a_missing_tool_runs_the_command_with_a_warning(self):
        bare = self.make_tree(self.tmp / "bare")
        done = self.gate_without_tools(bare, "demo", "unit", "test", "--", "sh", "-c", "echo ran; exit 4")
        self.assertEqual((done.returncode, done.stdout), (4, "ran\n"))
        self.assertIn("without metrics", done.stderr)

    def test_the_plain_command_is_the_process_itself(self):
        process = self.spawn(
            "demo", "unit", "test", "--", sys.executable, "-c", f"import os,time; open({str(self.marker())!r},'w').write(str(os.getpid())); time.sleep(60)",
            env={"AI_SETUP_LOCAL_GATE": "off"},
        )
        self.addCleanup(process.kill)
        wait_for(self.marker().exists)
        wait_for(lambda: self.marker().read_text() != "")
        self.assertEqual(int(self.marker().read_text()), process.pid)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=10), -signal.SIGTERM)

    def test_a_command_that_cannot_start_exits_127(self):
        done = self.gate("demo", "unit", "test", "--", "no-such-binary-for-local-gate", env={"CI": "1"})
        self.assertEqual(done.returncode, 127)


class UsageTests(Case):
    def assert_refused(self, *args):
        done = self.gate(*args)
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("usage:", done.stderr)
        self.assertFalse(self.marker().exists())

    def test_the_double_dash_is_required(self):
        self.assert_refused("demo", "unit", "test", "touch", str(self.marker()))

    def test_a_command_is_required(self):
        self.assert_refused("demo", "unit", "test", "--")

    def test_labels_must_be_stable_and_safe(self):
        self.assert_refused("de mo", "unit", "test", "--", "touch", str(self.marker()))
        self.assert_refused("demo", "../x", "test", "--", "touch", str(self.marker()))
        self.assert_refused("demo", "x" * 65, "test", "--", "touch", str(self.marker()))

    def test_the_phase_must_be_known(self):
        self.assert_refused("demo", "unit", "everything", "--", "touch", str(self.marker()))

    def test_three_labels_exactly(self):
        self.assert_refused("demo", "unit", "--", "touch", str(self.marker()))
        self.assert_refused("demo", "unit", "test", "extra", "--", "touch", str(self.marker()))

    def test_max_wait_alone_is_refused(self):
        self.assert_refused("--max-wait", "5", "demo", "unit", "test", "--", "touch", str(self.marker()))

    def test_unknown_options_are_refused(self):
        self.assert_refused("--bogus", "demo", "unit", "test", "--", "touch", str(self.marker()))
        self.assert_refused("--cpus", "demo", "unit", "test", "--")


class ResolutionTests(Case):
    def test_the_tool_is_resolved_relative_to_the_script_and_run_isolated(self):
        tree = self.stub_tree()
        done = self.gate("demo", "unit", "test", "--", "true", tree=tree)
        self.assertEqual(done.returncode, 0, done.stderr)
        (call,) = self.stub_calls()
        self.assertTrue(call["isolated"] and call["no_site"])
        self.assertEqual(
            call["argv"],
            ["run", "--project", "demo", "--job", "unit", "--step", "unit", "--phase", "test", "--", "true"],
        )

    def test_a_symlinked_skill_directory_resolves_to_the_checkout(self):
        tree = self.stub_tree()
        link = self.tmp / "home" / ".agents" / "skills"
        link.mkdir(parents=True)
        (link / "prove").symlink_to(tree / "skills" / "prove")
        done = subprocess.run(
            [sys.executable, "-IS", str(link / "prove" / "scripts" / "local-gate"), "demo", "unit", "test", "--", "true"],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(self.stub_calls()), 1)

    def test_a_tool_other_users_can_write_is_not_trusted(self):
        tree = self.stub_tree()
        (tree / "bin" / "ai-setup-ci").chmod(0o775)
        done = self.gate("demo", "unit", "test", "--", "true", tree=tree)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(self.stub_calls(), [])

    def test_a_tool_below_a_world_writable_ancestor_is_not_trusted(self):
        shared = self.tmp / "shared"
        shared.mkdir()
        tree = self.make_tree(shared / "tree", tool_text=STUB)
        shared.chmod(0o777)
        done = self.gate("demo", "unit", "test", "--", "true", tree=tree)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(self.stub_calls(), [])

    def test_a_tool_reached_through_a_symlink_into_a_writable_directory_is_not_trusted(self):
        shared = self.tmp / "shared"
        (shared / "bin").mkdir(parents=True)
        (shared / "bin" / "ai-setup-ci").write_text(STUB)
        (shared / "bin" / "ai-setup-ci").chmod(0o755)
        shared.chmod(0o777)
        tree = self.make_tree(self.tmp / "linked")
        (tree / "bin").symlink_to(shared / "bin")
        done = self.gate("demo", "unit", "test", "--", "true", tree=tree)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(self.stub_calls(), [])

    def test_a_tool_in_a_world_writable_directory_is_not_trusted(self):
        tree = self.stub_tree()
        (tree / "bin").chmod(0o777)
        done = self.gate("demo", "unit", "test", "--", "true", tree=tree)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(self.stub_calls(), [])

    def test_the_packaged_fallback_is_used_when_the_checkout_has_no_tool_and_loses_to_it_otherwise(self):
        packaged = self.tmp / "packaged"
        packaged.mkdir()
        (packaged / "ai-setup-ci").write_text(STUB.replace('"argv": sys.argv[1:]', '"argv": ["packaged"]'))
        (packaged / "ai-setup-ci").chmod(0o755)
        module = load_gate(GATE)
        module.packaged_candidates = lambda: [str(packaged / "ai-setup-ci")]
        bare = self.make_tree(self.tmp / "bare")
        full = self.stub_tree("full")
        self.assertEqual(module.find_tool(str(self.gate_path(bare))), str(packaged / "ai-setup-ci"))
        self.assertEqual(module.find_tool(str(self.gate_path(full))), str(full / "bin" / "ai-setup-ci"))

    def test_a_missing_file_or_a_directory_is_not_a_tool(self):
        module = load_gate(GATE)
        self.assertIsNone(module.trusted(str(self.tmp / "missing")))
        self.assertIsNone(module.trusted(str(self.tmp)))


class SchedulingTests(Case):
    def test_nothing_is_scheduled_unless_asked(self):
        tree = self.stub_tree()
        self.gate("demo", "unit", "test", "--", "true", tree=tree, env={"STUB_SCHEDULES": "1", "AI_SETUP_LOCAL_GATE_SCHEDULE": "off"})
        (call,) = self.stub_calls()
        for flag in ("--cpus", "--memory", "--exclusive", "--max-wait"):
            self.assertNotIn(flag, call["argv"])

    def test_an_explicit_request_is_passed_to_a_tool_that_can_schedule(self):
        tree = self.stub_tree()
        for flags in (["--exclusive", "--max-wait", "30"], ["--cpus", "2", "--memory", "4G", "--max-wait", "5"]):
            self.stub_log.unlink(missing_ok=True)
            done = self.gate(*flags, "demo", "bench", "test", "--", "true", tree=tree, env={"STUB_SCHEDULES": "1"})
            self.assertEqual(done.returncode, 0, done.stderr)
            (call,) = self.stub_calls()
            self.assertEqual(call["argv"][call["argv"].index("--phase") + 2 : call["argv"].index("--")], flags)

    def test_a_tool_that_lacks_the_requested_option_fails_closed(self):
        tree = self.stub_tree()
        done = self.gate(
            "--cpus", "2", "demo", "bench", "test", "--", "touch", str(self.marker()),
            tree=tree, env={"STUB_SCHEDULES": "2"},
        )
        self.assertEqual(done.returncode, 70)
        self.assertFalse(self.marker().exists())
        self.assertEqual(self.stub_calls(), [])

    def test_option_names_must_match_in_full_and_help_must_decode(self):
        tree = self.stub_tree()
        for mode in ("prefix", "badflags"):
            done = self.gate(
                "--exclusive", "demo", "bench", "test", "--", "touch", str(self.marker()),
                tree=tree, env={"STUB_SCHEDULES": mode},
            )
            self.assertEqual(done.returncode, 70, mode)
        self.assertFalse(self.marker().exists())

    def test_help_that_cannot_be_decoded_fails_closed_without_a_traceback(self):
        tree = self.stub_tree()
        done = self.gate(
            "--exclusive", "demo", "bench", "test", "--", "touch", str(self.marker()),
            tree=tree, env={"STUB_SCHEDULES": "bad"},
        )
        self.assertEqual(done.returncode, 70)
        self.assertNotIn("Traceback", done.stderr)
        self.assertFalse(self.marker().exists())

    def test_a_request_the_tool_cannot_honour_fails_closed(self):
        tree = self.stub_tree()
        done = self.gate("--exclusive", "demo", "bench", "test", "--", "touch", str(self.marker()), tree=tree)
        self.assertEqual(done.returncode, 70)
        self.assertFalse(self.marker().exists())
        self.assertEqual(self.stub_calls(), [])

    def test_a_request_with_no_tool_fails_closed(self):
        bare = self.make_tree(self.tmp / "bare")
        done = self.gate_without_tools(
            bare, "--cpus", "1", "demo", "bench", "test", "--", "touch", str(self.marker())
        )
        self.assertEqual(done.returncode, 70, done.stderr)
        self.assertFalse(self.marker().exists())

    def test_the_checkout_tool_either_schedules_or_refuses(self):
        help_text = subprocess.run(
            [sys.executable, "-IS", str(TOOL), "run", "--help"], capture_output=True, text=True, timeout=60
        ).stdout
        done = self.gate("--exclusive", "demo", "bench", "test", "--", "touch", str(self.marker()))
        if "--max-wait" in help_text and "--exclusive" in help_text:
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue(self.marker().exists())
        else:
            self.assertEqual(done.returncode, 70, done.stderr)
            self.assertFalse(self.marker().exists())

    def test_scheduler_exit_codes_pass_through_and_nothing_retries(self):
        tree = self.stub_tree()
        for code in (2, 70, 75):
            self.stub_log.unlink(missing_ok=True)
            done = self.gate(
                "--exclusive", "demo", "bench", "test", "--", "true",
                tree=tree, env={"STUB_SCHEDULES": "1", "STUB_EXIT": str(code)},
            )
            self.assertEqual(done.returncode, code)
            self.assertEqual(len(self.stub_calls()), 1)

    def test_ci_and_a_nested_parent_run_plainly_even_when_scheduling_was_asked(self):
        tree = self.stub_tree()
        for env in ({"CI": "1"}, {"AI_SETUP_CI_PARENT": RUN_A, "AI_SETUP_CI_JOB_RUN": RUN_B}):
            done = self.gate("--exclusive", "demo", "bench", "test", "--", "sh", "-c", "exit 6", tree=tree, env=env)
            self.assertEqual(done.returncode, 6)
        self.assertEqual(self.stub_calls(), [])


class OptInTests(Case):
    def setUp(self):
        super().setUp()
        self.stubbed = self.stub_tree()

    def run_gate(self, value, *flags, tree=None):
        env = {"AI_SETUP_LOCAL_GATE": value, "STUB_SCHEDULES": "1"}
        script = f"open({str(self.marker())!r}, 'a').write('x')"
        self.stub_log.unlink(missing_ok=True)
        return self.gate(*flags, "demo", "unit", "test", "--", sys.executable, "-c", script, tree=tree or self.stubbed, env=env)

    def test_anything_but_the_exact_word_on_runs_plainly_with_a_trusted_tool_installed(self):
        for value in (None, "", "ON", "On", "1", "true", "yes", "enabled", "off", " on", "on ", "on on"):
            with self.subTest(value=value):
                self.marker().unlink(missing_ok=True)
                done = self.run_gate(value)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(self.marker().read_text(), "x")
                self.assertEqual(self.stub_calls(), [])
                self.assertEqual(done.stderr, "")

    def test_the_exact_word_on_schedules_and_records(self):
        done = self.run_gate("on")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(self.stub_calls())

    def test_a_manual_flag_keeps_its_contract_without_the_variable(self):
        done = self.run_gate(None, "--cpus", "1")
        self.assertEqual(done.returncode, 0, done.stderr)
        (call,) = self.stub_calls()
        self.assertIn("--cpus", call["argv"])

    def test_not_enabled_never_validates_labels_and_always_runs_the_command(self):
        script = f"open({str(self.marker())!r}, 'a').write('x')"
        for labels in (("bad label", "x", "nope"), ("a",), ()):
            with self.subTest(labels=labels):
                self.marker().unlink(missing_ok=True)
                done = self.gate(*labels, "--", sys.executable, "-c", script, env={"AI_SETUP_LOCAL_GATE": None})
                self.assertEqual((done.returncode, done.stderr), (0, ""))
                self.assertEqual(self.marker().read_text(), "x")

    def test_no_installed_tool_and_not_enabled_is_silent(self):
        done = self.run_gate(None, tree=self.make_tree(self.tmp / "bare"))
        self.assertEqual((done.returncode, done.stderr), (0, ""))


class AutomaticReservationTests(Case):
    def setUp(self):
        super().setUp()
        self.stubbed = self.stub_tree()

    def automatic(self, *gate, env=None, tree=None):
        tree = tree or self.stubbed
        done = self.gate(*gate, tree=tree, env=dict({"STUB_SCHEDULES": "1"}, **(env or {})))
        return done, self.stub_calls()

    def flags(self, call):
        argv = call["argv"]
        return argv[argv.index("--phase") + 2 : argv.index("--")]

    def status_calls(self):
        path = pathlib.Path(str(self.stub_log) + ".status")
        return path.read_text().splitlines() if path.exists() else []

    def test_each_phase_gets_its_conservative_default_and_deploy_and_other_are_only_measured(self):
        expected = {"setup": 1, "lint": 1, "build": 2, "test": 2, "package": 2}
        tree = self.stubbed
        for phase, cpus in expected.items():
            self.stub_log.unlink(missing_ok=True)
            done, (call,) = self.automatic("demo", "unit", phase, "--", "true", tree=tree)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(self.flags(call), ["--cpus", str(cpus), "--max-wait", "1800"], phase)
        for phase in ("deploy", "other"):
            self.stub_log.unlink(missing_ok=True)
            done, (call,) = self.automatic("demo", "unit", phase, "--", "true", tree=tree)
            self.assertEqual(self.flags(call), [], phase)

    def test_the_default_never_exceeds_the_scheduler_budget(self):
        done, (call,) = self.automatic("demo", "unit", "test", "--", "true", env={"STUB_CPUS": "1"})
        self.assertEqual(self.flags(call), ["--cpus", "1", "--max-wait", "1800"])
        self.assertEqual(len(self.status_calls()), 1)

    def test_configuration_chooses_cpus_memory_and_wait_and_is_checked_against_the_budget(self):
        done, (call,) = self.automatic(
            "demo", "unit", "test", "--", "true",
            env={"AI_SETUP_LOCAL_GATE_RESERVE": "test=4,build=3", "AI_SETUP_LOCAL_GATE_MEMORY": "2G", "AI_SETUP_LOCAL_GATE_MAX_WAIT": "60"},
        )
        self.assertEqual(self.flags(call), ["--cpus", "4", "--memory", "2G", "--max-wait", "60"])
        self.stub_log.unlink(missing_ok=True)
        done, (call,) = self.automatic("demo", "unit", "lint", "--", "true", env={"AI_SETUP_LOCAL_GATE_CPUS": "6", "AI_SETUP_LOCAL_GATE_RESERVE": "lint=2"})
        self.assertEqual(self.flags(call), ["--cpus", "6", "--max-wait", "1800"])
        self.stub_log.unlink(missing_ok=True)
        done, (call,) = self.automatic("demo", "unit", "deploy", "--", "true", env={"AI_SETUP_LOCAL_GATE_RESERVE": "deploy=1"})
        self.assertEqual(self.flags(call), ["--cpus", "1", "--max-wait", "1800"])

    def test_a_configuration_that_cannot_be_used_is_named_not_echoed_and_the_command_still_runs_unreserved(self):
        secret = "hunter2-token"
        cases = (
            ({"AI_SETUP_LOCAL_GATE_CPUS": secret}, "AI_SETUP_LOCAL_GATE_CPUS"),
            ({"AI_SETUP_LOCAL_GATE_CPUS": "0"}, "AI_SETUP_LOCAL_GATE_CPUS"),
            ({"AI_SETUP_LOCAL_GATE_RESERVE": f"test={secret}"}, "AI_SETUP_LOCAL_GATE_RESERVE"),
            ({"AI_SETUP_LOCAL_GATE_RESERVE": "nope=2"}, "AI_SETUP_LOCAL_GATE_RESERVE"),
            ({"AI_SETUP_LOCAL_GATE_RESERVE": "test=2,test=3"}, "AI_SETUP_LOCAL_GATE_RESERVE"),
            ({"AI_SETUP_LOCAL_GATE_MEMORY": secret}, "AI_SETUP_LOCAL_GATE_MEMORY"),
            ({"AI_SETUP_LOCAL_GATE_MEMORY": "9" * 4301}, "AI_SETUP_LOCAL_GATE_MEMORY"),
            ({"AI_SETUP_LOCAL_GATE_MEMORY": "9" * 16 + "G"}, "AI_SETUP_LOCAL_GATE_MEMORY"),
            ({"AI_SETUP_LOCAL_GATE_MEMORY": "9" * 5000}, "AI_SETUP_LOCAL_GATE_MEMORY"),
            ({"AI_SETUP_LOCAL_GATE_MAX_WAIT": "0"}, "AI_SETUP_LOCAL_GATE_MAX_WAIT"),
            ({"AI_SETUP_LOCAL_GATE_MAX_WAIT": "99999999"}, "AI_SETUP_LOCAL_GATE_MAX_WAIT"),
        )
        for env, name in cases:
            self.stub_log.unlink(missing_ok=True)
            done, (call,) = self.automatic("demo", "unit", "test", "--", "true", env=env)
            self.assertEqual(done.returncode, 0, env)
            self.assertEqual(self.flags(call), [], env)
            self.assertIn(name, done.stderr)
            self.assertNotIn(secret, done.stderr)

    def test_a_configured_request_larger_than_the_budget_is_not_reduced_silently(self):
        for env in ({"AI_SETUP_LOCAL_GATE_CPUS": "917"}, {"AI_SETUP_LOCAL_GATE_MEMORY": "32G"}):
            self.stub_log.unlink(missing_ok=True)
            done, (call,) = self.automatic("demo", "unit", "test", "--", "true", env=env)
            self.assertEqual(done.returncode, 0)
            self.assertEqual(self.flags(call), [])
            self.assertIn("larger than this machine's scheduler budget", done.stderr)
            self.assertNotIn(next(iter(env.values())), done.stderr)

    def test_an_explicit_request_is_passed_unchanged_and_never_combined_with_a_default(self):
        done, (call,) = self.automatic("--cpus", "7", "demo", "unit", "test", "--", "true", env={"AI_SETUP_LOCAL_GATE_CPUS": "3"})
        self.assertEqual(self.flags(call), ["--cpus", "7"])
        self.assertEqual(self.status_calls(), [])

    def test_every_opt_out_and_nesting_run_without_a_reservation_or_a_budget_query(self):
        tree = self.stubbed
        for env in (
            {"AI_SETUP_LOCAL_GATE_SCHEDULE": "off"},
            {"AI_SETUP_LOCAL_GATE_SCHEDULE": "FALSE"},
            {"AI_SETUP_LOCAL_GATE": "off"},
            {"CI": ""},
            {"GITHUB_ACTIONS": "true"},
            {"AI_SETUP_CI_PARENT": RUN_A, "AI_SETUP_CI_JOB_RUN": RUN_B},
        ):
            self.stub_log.unlink(missing_ok=True)
            done = self.gate("demo", "unit", "test", "--", "true", tree=tree, env=dict({"STUB_SCHEDULES": "1"}, **env))
            self.assertEqual(done.returncode, 0, env)
            for call in self.stub_calls():
                self.assertEqual(self.flags(call), [], env)
        self.assertEqual(self.status_calls(), [])

    def test_a_helper_that_cannot_schedule_or_report_a_budget_still_runs_the_gate_with_metrics(self):
        for env in (
            {"STUB_SCHEDULES": "0"},
            {"STUB_SCHEDULES": "2"},
            {"STUB_SCHEDULES": "1", "STUB_STATUS": "bad"},
            {"STUB_SCHEDULES": "1", "STUB_STATUS": "failjson"},
            {"STUB_SCHEDULES": "1", "STUB_STATUS": "zero"},
            {"STUB_SCHEDULES": "1", "STUB_STATUS": "bool"},
        ):
            self.stub_log.unlink(missing_ok=True)
            done = self.gate("demo", "unit", "test", "--", "true", tree=self.stubbed, env=env)
            self.assertEqual(done.returncode, 0, env)
            self.assertIn("running without a reservation", done.stderr, env)
            (call,) = self.stub_calls()
            self.assertEqual(self.flags(call), [], env)

    def test_a_helper_that_does_not_advertise_memory_runs_unreserved_when_memory_is_configured(self):
        done = self.gate("demo", "unit", "test", "--", "true", tree=self.stubbed, env={"STUB_SCHEDULES": "nomemory", "AI_SETUP_LOCAL_GATE_MEMORY": "1G"})
        self.assertEqual(done.returncode, 0)
        (call,) = self.stub_calls()
        self.assertEqual(self.flags(call), [])

    def test_a_memory_only_request_reserves_on_a_phase_that_is_otherwise_only_measured(self):
        done, (call,) = self.automatic("demo", "unit", "deploy", "--", "true", env={"AI_SETUP_LOCAL_GATE_MEMORY": "1G"})
        self.assertEqual(done.returncode, 0)
        self.assertEqual(self.flags(call), ["--cpus", "1", "--memory", "1G", "--max-wait", "1800"])

    def test_a_busy_queue_during_the_budget_probe_ends_with_the_wait_limit_and_never_starts_the_command(self):
        done = self.gate("demo", "unit", "test", "--", "true", tree=self.stubbed, env={"STUB_SCHEDULES": "1", "STUB_STATUS": "slow", "AI_SETUP_LOCAL_GATE_MAX_WAIT": "1"})
        self.assertEqual(done.returncode, 75, done.stderr)
        self.assertIn("did not answer within 1 s", done.stderr)
        self.assertEqual(self.stub_calls(), [])

    def test_the_helper_exit_status_passes_through_with_no_second_start(self):
        for code in (2, 70, 75, 3):
            self.stub_log.unlink(missing_ok=True)
            done, calls = self.automatic("demo", "unit", "test", "--", "true", env={"STUB_EXIT": str(code)})
            self.assertEqual(done.returncode, code)
            self.assertEqual(len(calls), 1)

    def under(self, wrapper_name, tree, env):
        wrapper = self.tmp / "wrappers" / wrapper_name
        wrapper.parent.mkdir(exist_ok=True)
        wrapper.write_text('#!/usr/bin/env bash\nset -euo pipefail\nsetsid "$@" <&0 &\nwait $!\n')
        wrapper.chmod(0o755)
        return subprocess.run(
            [str(wrapper), *self.gate_argv(tree, "demo", "unit", "test", "--", "true")],
            env=dict(self.env, STUB_SCHEDULES="1", **env), capture_output=True, text=True, timeout=60,
        )

    def test_an_outer_heavy_gate_is_recognised_by_the_process_tree_and_the_variable_alone_does_not_matter(self):
        tree = self.stubbed
        self.assertEqual(self.under("heavy-gate.sh", tree, {}).returncode, 0)
        self.assertEqual([self.flags(call) for call in self.stub_calls()], [[]])
        self.stub_log.unlink(missing_ok=True)
        self.assertEqual(self.under("other-wrapper.sh", tree, {"HEAVY_GATE_KILL_GRACE_SECONDS": "35"}).returncode, 0)
        self.assertEqual([self.flags(call) for call in self.stub_calls()], [["--cpus", "2", "--max-wait", "1800"]])

    def test_the_heavy_gate_is_found_behind_shell_options_and_grandparents_and_not_in_data_arguments(self):
        tree = self.stubbed
        wrapper = self.tmp / "wrappers" / "heavy-gate.sh"
        wrapper.parent.mkdir(exist_ok=True)
        wrapper.write_text('#!/usr/bin/env bash\nset -euo pipefail\n"$@"\n')
        wrapper.chmod(0o755)
        outer = self.tmp / "wrappers" / "middle.sh"
        outer.write_text('#!/usr/bin/env bash\nset -euo pipefail\n"$@"\n')
        outer.chmod(0o755)
        env = dict(self.env, STUB_SCHEDULES="1")
        inner = self.gate_argv(tree, "demo", "unit", "test", "--", "true")
        for argv in (
            ["bash", "--noprofile", "--norc", str(wrapper), *inner],
            [str(wrapper), str(outer), *inner],
        ):
            self.stub_log.unlink(missing_ok=True)
            self.assertEqual(subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60).returncode, 0)
            self.assertEqual([self.flags(call) for call in self.stub_calls()], [[]], argv)
        self.stub_log.unlink(missing_ok=True)
        data = subprocess.run([sys.executable, "-c", "import subprocess,sys; sys.exit(subprocess.run(sys.argv[2:]).returncode)", "heavy-gate.sh", *inner], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(data.returncode, 0)
        self.assertEqual([self.flags(call) for call in self.stub_calls()], [["--cpus", "2", "--max-wait", "1800"]])

    def test_the_heavy_gate_is_found_behind_clustered_options_and_not_when_a_shell_reads_stdin_or_a_command(self):
        tree = self.stubbed
        wrapper = self.tmp / "wrappers" / "heavy-gate.sh"
        wrapper.parent.mkdir(exist_ok=True)
        wrapper.write_text('#!/usr/bin/env bash\nset -euo pipefail\n"$@"\n')
        wrapper.chmod(0o755)
        env = dict(self.env, STUB_SCHEDULES="1")
        inner = self.gate_argv(tree, "demo", "unit", "test", "--", "true")
        quoted = " ".join(shlex.quote(part) for part in inner)
        for argv, found in (
            (["bash", "-eo", "pipefail", str(wrapper), *inner], True),
            (["bash", "-e", "-o", "pipefail", str(wrapper), *inner], True),
            (["bash", "--norc", "--", str(wrapper), *inner], True),
            (["bash", "-s", "heavy-gate.sh", "--"], False),
            (["bash", "-c", quoted, "heavy-gate.sh"], False),
        ):
            self.stub_log.unlink(missing_ok=True)
            done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60, input=quoted if argv[1] == "-s" else None)
            self.assertEqual(done.returncode, 0, (argv, done.stderr))
            calls = [self.flags(call) for call in self.stub_calls()]
            self.assertEqual(calls, [[]] if found else [["--cpus", "2", "--max-wait", "1800"]], argv)

    def test_the_wait_is_spent_once_across_the_budget_probe_and_admission(self):
        done = self.gate("demo", "unit", "test", "--", "true", tree=self.stubbed, env={"STUB_SCHEDULES": "1", "STUB_STATUS": "delay2", "AI_SETUP_LOCAL_GATE_MAX_WAIT": "3"})
        self.assertEqual(done.returncode, 0, done.stderr)
        (call,) = self.stub_calls()
        self.assertEqual(self.flags(call), ["--cpus", "2", "--max-wait", "1"])

    def test_a_terminated_gate_does_not_leave_its_budget_probe_running(self):
        pidfile = self.tmp / "probe.pid"
        process = self.spawn("demo", "unit", "test", "--", "true", tree=self.stubbed, env={"STUB_SCHEDULES": "1", "STUB_STATUS": "slow", "STUB_PID": str(pidfile)})
        wait_for(pidfile.exists)
        probe = int(pidfile.read_text())
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=30), -signal.SIGTERM)
        wait_for(lambda: not pathlib.Path(f"/proc/{probe}").exists())

    def test_the_global_guidance_declares_native_gates_and_points_the_prefix_at_the_rest(self):
        text = (ROOT / "global" / "AGENTS.md").read_text()
        self.assertIn("## Native gates", text)
        self.assertIn("no prefix, flags or second slot", text)

    def test_a_real_gate_without_flags_holds_a_reservation_visible_in_status_and_leaves_no_secret_behind(self):
        queue = self.tmp / "queue"
        env = {"AI_SETUP_CI_QUEUE_DIR": str(queue), "AI_SETUP_CI_CPU_BUDGET": "2"}
        script = f"import os,time; open({str(self.marker('up'))!r}, 'w').close(); time.sleep(30)"
        running = self.spawn("alpha", "unit", "test", "--", sys.executable, "-c", script, env=env)
        self.addCleanup(lambda: (running.kill(), running.wait()))
        wait_for(self.marker("up").exists)
        status = json.loads(subprocess.run([sys.executable, "-IS", str(TOOL), "status", "--json"], env=dict(self.env, **env), capture_output=True, text=True, timeout=60).stdout)
        self.assertEqual([(job["project"], job["cpus"], job["state"]) for job in status["jobs"]], [("alpha", 2, "running")])
        self.assertNotIn(str(self.tmp), json.dumps(status))
        running.terminate()
        running.wait(timeout=60)

    @unittest.skipIf(len(os.sched_getaffinity(0)) < 2, "the scheduler rejects a budget above the CPUs this task may use")
    def test_six_sessions_from_two_projects_stay_within_the_budget_and_all_finish(self):
        queue = self.tmp / "queue"
        env = {"AI_SETUP_CI_QUEUE_DIR": str(queue), "AI_SETUP_CI_CPU_BUDGET": "2", "AI_SETUP_LOCAL_GATE_CPUS": "1"}
        script = (
            "import os,sys,time\n"
            f"d={str(self.out)!r}\n"
            "n=sys.argv[1]\n"
            "open(os.path.join(d,'on-'+n),'w').close()\n"
            "time.sleep(0.6)\n"
            "peak=len([f for f in os.listdir(d) if f.startswith('on-')])\n"
            "open(os.path.join(d,'peak-'+n),'w').write(str(peak))\n"
            "os.unlink(os.path.join(d,'on-'+n))\n"
        )
        processes = [
            self.spawn("alpha" if number % 2 else "beta", "unit", "test", "--", sys.executable, "-c", script, str(number), env=env)
            for number in range(6)
        ]
        for process in processes:
            self.assertEqual(process.wait(timeout=120), 0)
        peaks = [int((self.out / f"peak-{number}").read_text()) for number in range(6)]
        self.assertEqual(len(peaks), 6)
        self.assertLessEqual(max(peaks), 2)

    def test_a_waiting_gate_that_is_cancelled_or_times_out_never_starts_its_command(self):
        queue = self.tmp / "queue"
        env = {"AI_SETUP_CI_QUEUE_DIR": str(queue), "AI_SETUP_CI_CPU_BUDGET": "2"}
        holder = self.spawn("alpha", "unit", "test", "--", sys.executable, "-c", f"import time; open({str(self.marker('hold'))!r}, 'w').close(); time.sleep(60)", env=env)
        self.addCleanup(lambda: (holder.kill(), holder.wait()))
        wait_for(self.marker("hold").exists)
        timed = self.gate("beta", "unit", "test", "--", "touch", str(self.marker("timed")), env=dict(env, AI_SETUP_LOCAL_GATE_MAX_WAIT="1"))
        self.assertEqual(timed.returncode, 75, timed.stderr)
        self.assertFalse(self.marker("timed").exists())
        waiting = self.spawn("beta", "unit", "test", "--", "touch", str(self.marker("cancelled")), env=env, stderr=subprocess.DEVNULL)
        wait_for(lambda: any(job["state"] == "waiting" for job in json.loads(subprocess.run([sys.executable, "-IS", str(TOOL), "status", "--json"], env=dict(self.env, **env), capture_output=True, text=True, timeout=60).stdout)["jobs"]))
        waiting.send_signal(signal.SIGTERM)
        self.assertEqual(waiting.wait(timeout=60), -signal.SIGTERM)
        self.assertFalse(self.marker("cancelled").exists())
        holder.terminate()
        holder.wait(timeout=60)
        after = self.gate("beta", "unit", "test", "--", "touch", str(self.marker("after")), env=env)
        self.assertEqual(after.returncode, 0, after.stderr)
        self.assertTrue(self.marker("after").exists())


class CancellationTests(Case):
    def start(self, mode, extra_env=None):
        env = dict(extra_env or {})
        process = self.spawn(
            "demo", "unit", "test", "--", sys.executable, "-c", SPAWNER, str(self.out), mode,
            env=env, start_new_session=True, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(self.reap, process)
        wait_for(lambda: all((self.out / name).exists() and (self.out / name).read_text() for name in ("cmd", "child", "detached")))
        pids = {name: int((self.out / name).read_text()) for name in ("cmd", "child", "detached")}
        return process, pids

    def reap(self, process):
        for name in ("cmd", "child", "detached"):
            path = self.out / name
            if path.exists() and path.read_text():
                try:
                    os.kill(int(path.read_text()), signal.SIGKILL)
                except OSError:
                    pass
        try:
            process.kill()
        except OSError:
            pass
        process.wait()

    def test_sigterm_ends_the_whole_tree_and_the_status_is_the_signal(self):
        process, pids = self.start("plain")
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=30), -signal.SIGTERM)
        wait_for(lambda: not any(alive(pid) for pid in pids.values()))
        (record,) = self.records()
        self.assertEqual(record["outcome"], "cancelled")

    def test_a_group_interrupt_ends_the_whole_tree(self):
        process, pids = self.start("plain")
        os.killpg(process.pid, signal.SIGINT)
        process.wait(timeout=30)
        wait_for(lambda: not any(alive(pid) for pid in pids.values()))

    def test_a_command_that_ignores_sigterm_lives_through_the_grace_then_nothing_survives(self):
        process, pids = self.start("stubborn", {"AI_SETUP_CI_GRACE_SECONDS": "3"})
        process.send_signal(signal.SIGTERM)
        time.sleep(1.0)
        self.assertTrue(alive(pids["cmd"]))
        self.assertIsNone(process.poll())
        started = time.monotonic()
        process.wait(timeout=30)
        self.assertLess(time.monotonic() - started, 15)
        wait_for(lambda: not any(alive(pid) for pid in pids.values()))
        (record,) = self.records()
        self.assertEqual(record["outcome"], "cancelled")


class DocumentationTests(unittest.TestCase):
    def test_the_heavy_gate_composition_names_an_outer_grace_above_the_inner_one(self):
        for path in ("global/AGENTS.md", "skills/prove/SKILL.md"):
            self.assertIn("HEAVY_GATE_KILL_GRACE_SECONDS=35", (ROOT / path).read_text(), path)

    def test_the_gate_is_executable_in_git(self):
        self.assertTrue(os.access(GATE, os.X_OK))
        mode = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "-s", "skills/prove/scripts/local-gate"],
            capture_output=True, text=True,
        ).stdout.split()
        if mode:
            self.assertEqual(mode[0], "100755")

    def test_agents_are_told_the_explicit_prefix(self):
        prefix = "~/.agents/skills/prove/scripts/local-gate"
        for path in ("global/AGENTS.md", "skills/prove/SKILL.md"):
            self.assertIn(prefix, (ROOT / path).read_text(), path)


if __name__ == "__main__":
    unittest.main()
