import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / "plugin" / "hooks"
MARKER = "[ai-setup:orch-child v1]"
SECRET = "ghp_a3secretvalue"


class OrchChildHooks(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        (root / "home").mkdir()
        self.runtime = root / "runtime"
        self.runtime.mkdir()
        self.environment = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(root / "home"),
            "XDG_RUNTIME_DIR": str(self.runtime),
            "OTEL_EXPORTER_OTLP_ENDPOINT": "",
        }
        self.session = "child-session"

    def tearDown(self):
        self.temporary.cleanup()

    def hook(self, script, payload, *arguments):
        body = payload if isinstance(payload, str) else json.dumps(payload)
        result = subprocess.run(
            ["python3", str(HOOKS / script), *arguments],
            input=body, capture_output=True, text=True, env=self.environment, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout) if result.stdout.strip() else None

    def prompt(self, text, session=None):
        return self.hook("orch_child.py", {"session_id": session or self.session, "prompt": text}, "prompt")

    def fail(self, command, error, session=None, interrupt=False):
        return self.hook("record-tool-failure.py", {
            "session_id": session or self.session, "tool_name": "Bash", "tool_use_id": "t",
            "tool_input": {"command": command}, "error": error, "is_interrupt": interrupt,
        })

    def succeed(self, command, session=None):
        return self.hook("record-soft-failure.py", {
            "session_id": session or self.session, "tool_name": "Bash", "tool_use_id": "t",
            "tool_input": {"command": command}, "tool_response": {"stdout": "ok", "stderr": ""},
        })

    def stop(self, message, session=None, **extra):
        return self.hook("orch_child.py", {
            "session_id": session or self.session, "last_assistant_message": message,
            "stop_hook_active": False, "background_tasks": [], **extra,
        }, "stop")

    def state_files(self):
        return list(self.runtime.rglob("*.json"))

    def enlist(self, prefix=""):
        self.prompt(f"{prefix}{MARKER}\nYou are a child session led by the thread that started you.")

    def note(self, output):
        return output["hookSpecificOutput"]["additionalContext"] if output else None


class OptIn(OrchChildHooks):
    def test_marker_as_first_line_enlists(self):
        self.enlist()
        self.assertEqual(len(self.state_files()), 1)

    def test_marker_after_t3_attribution_enlists(self):
        self.enlist('[T3 Code: the agent in T3 thread "abc" sent this message, not the user.]\n\n')
        self.assertEqual(len(self.state_files()), 1)

    def test_marker_anywhere_else_is_ignored(self):
        self.prompt(f"Please review this brief:\n{MARKER}\nYou are a child session")
        self.prompt(f"> {MARKER}")
        self.prompt(f"{MARKER} and more on the same line")
        self.prompt("You are a child session led by the thread that started you.")
        self.prompt("[T3 Code: one]\n[T3 Code: two]\n" + MARKER)
        self.assertEqual(self.state_files(), [])

    def test_marker_past_the_head_is_ignored(self):
        self.prompt("\n" * 1100 + MARKER)
        self.assertEqual(self.state_files(), [])

    def test_state_directory_is_private(self):
        self.enlist()
        self.assertEqual(self.state_files()[0].parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.state_files()[0].stat().st_mode & 0o777, 0o600)


class RepeatedFailure(OrchChildHooks):
    def setUp(self):
        super().setUp()
        self.enlist()

    def test_second_identical_blocker_prompts_escalation_once(self):
        self.assertIsNone(self.fail("git push origin a3", "fatal: Authentication failed for 'https://example.invalid/'"))
        note = self.note(self.fail("git push -f origin a3", "remote: Permission to x denied\nfatal: Authentication failed"))
        self.assertIn("repeated auth failure from git", note)
        self.assertIn("AskUserQuestion", note)
        self.assertIsNone(self.fail("git push origin a3", "fatal: Authentication failed"))

    def test_quota_and_network_blockers_count(self):
        self.fail("gh api x", "HTTP 429: API rate limit exceeded")
        self.assertIn("quota", self.note(self.fail("gh api x", "HTTP 429: API rate limit exceeded")))
        self.fail("curl https://x.invalid", "curl: (6) Could not resolve host: x.invalid")
        self.assertIn("network", self.note(self.fail("curl https://x.invalid", "curl: (6) Could not resolve host")))

    def test_non_bash_tool_failures_count(self):
        payload = {"session_id": self.session, "tool_name": "WebFetch", "tool_input": {"url": "https://x.invalid"}, "error": "403 Forbidden"}
        self.assertIsNone(self.hook("record-tool-failure.py", payload))
        self.assertIn("from WebFetch", self.note(self.hook("record-tool-failure.py", payload)))

    def test_different_sources_or_categories_stay_quiet(self):
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
        self.assertIsNone(self.fail("curl https://x", "HTTP/1.1 403 Forbidden"))
        self.assertIsNone(self.fail("git fetch", "fatal: unable to access: Could not resolve host: github.com"))

    def test_red_tests_and_expected_nonzero_results_stay_quiet(self):
        red = "FAILED tests/test_db.py::test_reconnect - AssertionError: connection refused not raised\n1 failed, 3 passed"
        go_red = "--- FAIL: TestAuth (0.00s)\n    auth_test.go:12: want unauthorized, got ok\nFAIL"
        for _ in range(3):
            self.assertIsNone(self.fail("pytest tests/test_db.py", "Exit code 1\n" + red))
            self.assertIsNone(self.fail("go test ./auth", "Exit code 1\n" + go_red))
            self.assertIsNone(self.fail("grep -r needle .", "Exit code 1"))
            self.assertIsNone(self.fail("diff a b", "Exit code 1\n1c1\n< a\n---\n> b"))

    def test_user_interruptions_never_count(self):
        for _ in range(3):
            self.assertIsNone(self.fail("git push", "fatal: Authentication failed", interrupt=True))
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))

    def test_recovery_clears_and_rearms(self):
        self.fail("npm publish", "npm ERR! code E401 Unauthorized")
        self.assertIsNotNone(self.fail("npm publish", "npm ERR! code E401 Unauthorized"))
        self.succeed("npm  publish")
        self.assertIsNone(self.fail("npm publish", "npm ERR! code E401 Unauthorized"))
        self.assertIsNotNone(self.fail("npm publish", "npm ERR! code E401 Unauthorized"))

    def test_unrelated_success_does_not_clear(self):
        self.fail("git push", "fatal: Authentication failed")
        self.succeed("git status")
        self.assertIsNotNone(self.fail("git push", "fatal: Authentication failed"))

    def test_new_lead_message_resets_counts(self):
        self.fail("git push", "fatal: Authentication failed")
        self.prompt("Lead: token fixed, retry the push.")
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
        self.assertEqual(len(self.state_files()), 1)

    def test_state_holds_no_raw_commands_or_errors(self):
        command = f"curl -H 'Authorization: Bearer {SECRET}' https://api.invalid/private-path"
        self.fail(command, f"curl: (7) Failed to connect to api.invalid: Connection refused {SECRET}")
        self.fail(command, f"curl: (7) Failed to connect to api.invalid: Connection refused {SECRET}")
        stored = self.state_files()[0].read_text()
        for leaked in (SECRET, "private-path", "api.invalid", "Connection refused", "curl", "network"):
            self.assertNotIn(leaked, stored)

    def test_wrappers_and_assignments_resolve_the_executable(self):
        self.fail("FOO=1 timeout 30 env gh pr create", "gh: Bad credentials (HTTP 401)")
        self.assertIn("from gh", self.note(self.fail("sudo gh pr create --fill", "gh: Bad credentials (HTTP 401)")))


class SilentEnd(OrchChildHooks):
    def test_child_turn_without_status_is_sent_back_once(self):
        self.enlist()
        output = self.stop("I looked around and will continue later.")
        self.assertEqual(output["decision"], "block")
        self.assertIn("PLAN, DONE or BLOCKED", output["reason"])
        self.assertIsNone(self.stop("Still nothing.", stop_hook_active=True))

    def test_reports_pass(self):
        self.enlist()
        for message in ("PLAN\n1. read", "**DONE**; changed x", "BLOCKED a3; auth", "notes\n\n## DONE\nproof", "- BLOCKED: quota"):
            self.assertIsNone(self.stop(message), message)

    def test_status_deep_in_a_long_report_body_is_found_at_the_end(self):
        self.enlist()
        self.assertIsNone(self.stop("x\n" * 5000 + "DONE; proof ok"))

    def test_ambiguous_ends_are_left_alone(self):
        self.enlist()
        self.assertIsNone(self.stop(""))
        self.assertIsNone(self.stop("waiting on build", background_tasks=[{"id": "b1"}]))
        self.assertIsNone(self.stop("   \n"))

    def test_lowercase_words_are_not_a_status(self):
        self.enlist()
        self.assertEqual(self.stop("done for now, blocked maybe")["decision"], "block")


class NonChildSessions(OrchChildHooks):
    def test_failures_and_stops_never_touch_ordinary_sessions(self):
        for _ in range(3):
            self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
        self.assertIsNone(self.succeed("git push"))
        self.assertIsNone(self.stop("no status here"))
        self.assertIsNone(self.prompt("hello"))
        self.assertEqual(self.state_files(), [])

    def test_sessions_are_isolated(self):
        self.enlist()
        self.fail("git push", "fatal: Authentication failed", session="other")
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed", session="other"))
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))

    def test_garbage_input_exits_quietly(self):
        for script, arguments in (("orch_child.py", ("prompt",)), ("orch_child.py", ("stop",)), ("orch_child.py", ()), ("record-soft-failure.py", ())):
            self.assertIsNone(self.hook(script, "not json", *arguments))
            self.assertIsNone(self.hook(script, "[1, 2]", *arguments))
        self.assertIsNone(self.hook("record-tool-failure.py", "not json"))

    def test_unwritable_state_exits_quietly(self):
        self.runtime.chmod(0o500)
        try:
            self.assertIsNone(self.prompt(MARKER))
            self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
        finally:
            self.runtime.chmod(0o700)

    def test_corrupt_state_is_reset(self):
        self.enlist()
        self.state_files()[0].write_text("{broken")
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
        self.assertIsNotNone(self.fail("git push", "fatal: Authentication failed"))

    def test_stale_state_is_pruned_when_a_child_enlists(self):
        self.enlist()
        old = self.state_files()[0]
        stale = time.time() - 8 * 24 * 3600
        os.utime(old, (stale, stale))
        self.prompt(MARKER, session="fresh")
        self.assertFalse(old.exists())
        self.assertEqual(len(self.state_files()), 1)


if __name__ == "__main__":
    unittest.main()
