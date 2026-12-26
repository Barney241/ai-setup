import importlib.util
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / "plugin" / "hooks"
sys.path.insert(0, str(HOOKS))


def load(filename):
    spec = importlib.util.spec_from_file_location(filename.replace("-", "_").removesuffix(".py"), HOOKS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_guard(tool_input, tool_name="Bash"):
    payload = {"tool_name": tool_name, "tool_input": tool_input, "session_id": "test", "cwd": "/"}
    return subprocess.run(
        [sys.executable, str(HOOKS / "pre-tool-guards.py")], input=json.dumps(payload), capture_output=True, text=True,
        env={"PATH": os.environ["PATH"], "HOME": "/nonexistent"},
    )


class ForegroundWaitTest(unittest.TestCase):
    def setUp(self):
        self.guard = load("block-sleep-poll.py")

    def assertBlocked(self, command, **extra):
        self.assertIsNotNone(self.guard.find_foreground_wait({"command": command, **extra}), command)

    def assertAllowed(self, command, **extra):
        self.assertIsNone(self.guard.find_foreground_wait({"command": command, **extra}), command)

    def test_polling_loops_are_blocked(self):
        for command in (
            "until [ -f x.done ]; do sleep 5; done",
            "while ! curl -sf localhost:8080; do sleep 10; done; echo up",
            "for i in $(seq 60); do test -f x && break; sleep 10; done",
            "for i in {1..60}\ndo\n  test -f x && break\n  sleep 10\ndone",
            "until grep -q done log || sleep 20; do :; done",
            "until test -f x; do sleep $DELAY; done",
            "until test -f x; do sleep 1m; done",
            "cd /tmp && until [ \"$(cat state)\" = done ]; do sleep 15; done",
            "echo start; if true; then while :; do sleep 30; done; fi",
        ):
            self.assertBlocked(command)

    def test_polling_loops_run_by_another_shell_are_blocked(self):
        for command in (
            "timeout 540 bash -c 'until [ -f x ]; do sleep 5; done'",
            "ssh box \"while pgrep job; do sleep 10; done\"",
            "bash <<'EOF'\nuntil [ -f x ]; do sleep 5; done\nEOF",
            "cat <<'EOF' | bash\nuntil [ -f x ]; do sleep 5; done\nEOF",
            "cat > w.sh <<'EOF'\nuntil [ -f x ]; do sleep 5; done\nEOF\nbash w.sh",
            "cat > /tmp/w.sh <<'EOF'\nuntil [ -f x ]; do sleep 5; done\nEOF\nchmod +x /tmp/w.sh && /tmp/w.sh",
            "out=\"$(until [ -f x ]; do sleep 5; done; cat x)\"",
        ):
            self.assertBlocked(command)

    def test_long_single_sleeps_are_blocked(self):
        for command in ("sleep 60; cat log", "sleep 240 && ./status", "make; sleep 2m; ls"):
            self.assertBlocked(command)

    def test_text_that_mentions_a_loop_is_allowed(self):
        for command in (
            "cat > notes.md <<'EOF'\nWait for the job:\nuntil [ -f x ]; do sleep 30; done\nEOF",
            "cat > w.sh <<'EOF'\nuntil [ -f x ]; do sleep 30; done\nEOF\nchmod +x w.sh; bash -n w.sh",
            "python3 - <<'EOF'\nfor x in range(3):\n    print('sleep 45')\nEOF",
            "git commit -m \"$(cat <<'EOF'\nDon't say \"until x; do sleep 30; done\"\nuntil x; do sleep 30; done\nEOF\n)\"",
            "echo 'until x; do sleep 30; done' >> notes.md",
            "rg 'while true; do sleep 60' docs",
            "ls # until x; do sleep 30; done",
        ):
            self.assertAllowed(command)

    def test_short_pause_next_to_an_unrelated_loop_is_allowed(self):
        for command in (
            "for f in a b c; do echo $f; done; sleep 12; cat log",
            "./start; sleep 8 && for n in a b; do ./ask $n; done",
            "sleep 20; python3 -c '[x for x in y]'",
            "until curl -sf localhost; do sleep 1; done; sleep 10",
            "(sleep 90; touch late) & ./run",
        ):
            self.assertAllowed(command)

    def test_waits_that_do_not_hold_the_turn_are_allowed(self):
        loop = "until [ -f x ]; do sleep 5; done"
        self.assertAllowed(loop, run_in_background=True)
        self.assertAllowed(loop, timeout_ms=60000, description="wait")
        self.assertAllowed(f"systemd-run --user bash -c '{loop}'")

    def test_dispatcher_blocks_and_explains(self):
        result = run_guard({"command": "until [ -f x ]; do sleep 5; done"})
        self.assertEqual(result.returncode, 2)
        self.assertIn("BLOCKED: a foreground polling loop", result.stderr)
        self.assertIn("run_in_background: true", result.stderr)


class TailCountTest(unittest.TestCase):
    def setUp(self):
        self.fix = load("fix-tail-count.py").fix_tail_count

    def test_several_files_get_the_long_form(self):
        for command, expected in (
            ("tail -5 a.log b.log", "tail -n 5 a.log b.log"),
            ("cd x; tail -3 logs/nix-*.log | cut -c1-80", "cd x; tail -n 3 logs/nix-*.log | cut -c1-80"),
            ("tail -2 $D/{a,b}.log", "tail -n 2 $D/{a,b}.log"),
            ("cat > n <<'E'\ndon't\nE\ntail -4 a b", "cat > n <<'E'\ndon't\nE\ntail -n 4 a b"),
        ):
            self.assertEqual(self.fix(command), expected)

    def test_working_forms_and_text_stay_untouched(self):
        for command in (
            "tail -5 a.log", "make 2>&1 | tail -5", "tail -n 5 a b", "tail -f a b", "tail -5 a; ls b",
            "echo 'tail -5 a b'", "cat > n <<'E'\ntail -5 a b\nE", "ls # tail -5 a b", "head -5 a b",
        ):
            self.assertEqual(self.fix(command), command)

    def test_dispatcher_rewrites_without_approving(self):
        tool_input = {"command": "tail -5 a b", "description": "peek"}
        result = run_guard(tool_input)
        self.assertEqual(result.returncode, 0)
        output = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(output["updatedInput"], {"command": "tail -n 5 a b", "description": "peek"})
        self.assertNotIn("permissionDecision", output)

    def test_dispatcher_stays_silent_otherwise(self):
        result = run_guard({"command": "ls"})
        self.assertEqual((result.returncode, result.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
