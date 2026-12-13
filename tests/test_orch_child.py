import fcntl
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent / "plugin"
MARKER = "[ai-setup:orch-child v1]"
SECRET = "ghp_a3secretvalue"


def registered(event, tool, script):
    groups = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"][event]
    for group in groups:
        matcher = group.get("matcher")
        if matcher and not re.fullmatch(matcher, tool or ""):
            continue
        for hook in group["hooks"]:
            if script in hook["command"]:
                return hook
    raise AssertionError(f"{script} is not registered for {event} {tool}")


class OrchChildHooks(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "home").mkdir()
        self.runtime = self.root / "runtime"
        self.runtime.mkdir()
        self.environment = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(self.root / "home"),
            "XDG_RUNTIME_DIR": str(self.runtime),
            "OTEL_EXPORTER_OTLP_ENDPOINT": "",
            "CLAUDE_PLUGIN_ROOT": str(PLUGIN),
        }
        self.session = "child-session"
        self.state_directory = self.runtime / f"ai-setup-orch-child-{os.getuid()}"

    def tearDown(self):
        self.temporary.cleanup()

    def hook(self, event, script, payload, tool=None, environment=None):
        registration = registered(event, tool, script)
        self.assertNotIn("async", registration)
        body = payload if isinstance(payload, (str, bytes)) else json.dumps({**({"session_id": None} if "session_id" in payload else {}), "hook_event_name": event, **payload})
        ours, theirs = socket.socketpair()
        with ours, theirs:
            process = subprocess.Popen(
                ["bash", "--norc", "-c", registration["command"]], stdin=theirs,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment or self.environment,
            )
            theirs.close()
            data = body if isinstance(body, bytes) else body.encode()
            writer = threading.Thread(target=lambda: (ours.sendall(data), ours.shutdown(socket.SHUT_WR)))
            writer.start()
            stdout, stderr = process.communicate(timeout=20)
            writer.join()
        self.assertEqual(process.returncode, 0, stderr)
        self.assertEqual(stderr, "")
        return json.loads(stdout) if stdout.strip() else None

    def prompt(self, text, session=None):
        return self.hook("UserPromptSubmit", "orch-child.sh", {"session_id": session or self.session, "prompt": text})

    def fail(self, command, error, session=None, interrupt=False, **extra):
        return self.hook("PostToolUseFailure", "record-tool-failure.py", {
            "session_id": session or self.session, "tool_name": "Bash", "tool_use_id": "t",
            "tool_input": {"command": command}, "error": error, "is_interrupt": interrupt, **extra,
        }, tool="Bash")

    def tool(self, tool_name, tool_input, response, session=None):
        return self.hook("PostToolUse", "orch-child.sh", {
            "session_id": session or self.session, "tool_name": tool_name, "tool_use_id": "t",
            "tool_input": tool_input, "tool_response": response,
        }, tool=tool_name)

    def tool_in(self, cwd, command):
        return self.hook("PostToolUse", "orch-child.sh", {
            "session_id": self.session, "cwd": cwd, "tool_name": "Bash", "tool_use_id": "t",
            "tool_input": {"command": command}, "tool_response": {"stdout": "ok", "stderr": ""},
        }, tool="Bash")

    def succeed(self, command, stdout="ok", session=None):
        return self.tool("Bash", {"command": command}, {"stdout": stdout, "stderr": ""}, session=session)

    def stop(self, message, session=None, **extra):
        return self.hook("Stop", "orch-child.sh", {
            "session_id": session or self.session, "last_assistant_message": message,
            "stop_hook_active": False, "background_tasks": [], **extra,
        })

    def state_files(self):
        return list(self.runtime.rglob("*.json"))

    def state(self, session=None):
        return json.loads((self.state_directory / f"{session or self.session}.json").read_text())

    def enlist(self, prefix="", session=None):
        self.prompt(f"{prefix}{MARKER}\nYou are a child session led by the thread that started you.", session=session)

    def note(self, output, event="PostToolUseFailure"):
        if not output:
            return None
        self.assertEqual(output["hookSpecificOutput"]["hookEventName"], event)
        return output["hookSpecificOutput"]["additionalContext"]


class OptIn(OrchChildHooks):
    def test_marker_as_first_line_enlists(self):
        self.enlist()
        self.assertEqual(len(self.state_files()), 1)

    def test_marker_after_t3_attribution_enlists(self):
        self.enlist('[T3 Code: the agent in T3 thread "abc" sent this message, not the user.]\n\n')
        self.assertEqual(len(self.state_files()), 1)

    def test_marker_after_t3_attribution_and_role_enlists(self):
        self.enlist('[T3 Code: the agent in T3 thread "abc" sent this message, not the user.]\n\nAct as the implementation sub-agent for this task.\n\n')
        self.assertEqual(len(self.state_files()), 1)

    def test_marker_after_a_lookalike_role_line_is_ignored(self):
        self.prompt("Act as the implementation sub-agent for this task and more.\n" + MARKER)
        self.prompt("Act as the test sub-agent for this task.\nAct as the test sub-agent for this task.\n" + MARKER)
        self.assertEqual(self.state_files(), [])

    def test_marker_anywhere_else_is_ignored(self):
        self.prompt(f"Please review this brief:\n{MARKER}\nYou are a child session")
        self.prompt(f"> {MARKER}")
        self.prompt(f"{MARKER} and more on the same line")
        self.prompt(f" {MARKER}")
        self.prompt("You are a child session led by the thread that started you.")
        self.prompt("[T3 Code: one]\n[T3 Code: two]\n" + MARKER)
        self.assertEqual(self.state_files(), [])

    def test_marker_past_the_head_is_ignored(self):
        self.prompt("\n" * 1100 + MARKER)
        self.assertEqual(self.state_files(), [])

    def test_marker_line_cut_by_the_head_limit_is_ignored(self):
        self.prompt("\n" * (1024 - len(MARKER)) + MARKER + " and more on the same line")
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
        note = self.note(self.fail("git  push origin a3", "remote: Permission to x denied\nfatal: Authentication failed"))
        self.assertIn("auth failure from git, again", note)
        self.assertIn("Escalate to your lead now with AskUserQuestion", note)
        self.assertIsNone(self.fail("git push origin a3", "fatal: Authentication failed"))

    def test_different_targets_of_one_tool_stay_apart(self):
        self.assertIsNone(self.fail("git fetch origin", "fatal: Authentication failed"))
        self.assertIsNone(self.fail("git push staging HEAD", "fatal: Authentication failed"))

    def test_quota_and_network_blockers_count(self):
        self.fail("gh api x", "HTTP 429: API rate limit exceeded")
        self.assertIn("quota", self.note(self.fail("gh api x", "HTTP 429: API rate limit exceeded")))
        self.fail("curl https://x.invalid", "curl: (6) Could not resolve host: x.invalid")
        self.assertIn("network", self.note(self.fail("curl https://x.invalid", "curl: (6) Could not resolve host")))

    def test_status_codes_and_capitalised_messages_count(self):
        self.fail("curl --fail https://api.invalid", "Exit code 22\ncurl: (22) The requested URL returned error: 429")
        self.assertIn("quota", self.note(self.fail("curl --fail https://api.invalid", "Exit code 22\ncurl: (22) The requested URL returned error: 429")))
        self.fail("psql -h localhost", "Exit code 2\nFailed to connect to localhost port 5432")
        self.assertIn("network", self.note(self.fail("psql -h localhost", "Exit code 2\nFailed to connect to localhost port 5432")))

    def test_non_bash_tool_failures_count_and_recover(self):
        failure = {"session_id": self.session, "tool_name": "WebFetch", "tool_input": {"url": "https://x.invalid"}, "error": "403 Forbidden"}
        self.assertIsNone(self.hook("PostToolUseFailure", "record-tool-failure.py", failure, tool="WebFetch"))
        self.assertIn("from WebFetch", self.note(self.hook("PostToolUseFailure", "record-tool-failure.py", failure, tool="WebFetch")))
        self.tool("WebFetch", {"url": "https://x.invalid"}, "page")
        self.assertEqual(self.state()["blockers"], {})

    def test_untracked_tools_and_subagents_never_count(self):
        edit = {"session_id": self.session, "tool_name": "Write", "tool_input": {"file_path": "/x"}, "error": "EACCES: permission denied"}
        for _ in range(3):
            self.assertIsNone(self.hook("PostToolUseFailure", "record-tool-failure.py", edit, tool="Write"))
            self.assertIsNone(self.fail("git push", "fatal: Authentication failed", agent_id="sub-1"))
        self.assertEqual(self.state()["blockers"], {})

    def test_different_sources_or_categories_stay_quiet(self):
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
        self.assertIsNone(self.fail("curl https://x", "HTTP/1.1 403 Forbidden"))
        self.assertIsNone(self.fail("git fetch", "fatal: unable to access: Could not resolve host: github.com"))

    def test_red_tests_and_expected_nonzero_results_stay_quiet(self):
        red = "FAILED tests/test_db.py::test_reconnect - AssertionError: connection refused not raised\n1 failed, 3 passed"
        go_red = "--- FAIL: TestAuth (0.00s)\n    auth_test.go:12: want unauthorized, got ok\nFAIL"
        tap_red = "not ok 3 - rejects unauthorized requests\n# fail 1"
        long_red = "FAILED tests/test_io.py::test_write\n" + "x\n" * 10000 + "PermissionError: permission denied"
        changed = "--- a\n+++ b\n@@ -1 +1 @@\n-Permission denied for quota\n+fine"
        compiler = "src/sandbox.ts(12,5): error TS2322: Type 'Forbidden' is not assignable\npkg/auth/sandbox.go:3:2: undefined: unauthorized"
        for _ in range(3):
            self.assertIsNone(self.fail("pytest tests/test_db.py", "Exit code 1\n" + red))
            self.assertIsNone(self.fail("go test ./auth", "Exit code 1\n" + go_red))
            self.assertIsNone(self.fail("node --test", "Exit code 1\n" + tap_red))
            self.assertIsNone(self.fail("pytest tests/test_io.py", "Exit code 1\n" + long_red))
            self.assertIsNone(self.fail("grep -r needle .", "Exit code 1"))
            self.assertIsNone(self.fail("diff a b", "Exit code 1\n1c1\n< quota exceeded\n---\n> permission denied"))
            self.assertIsNone(self.fail("diff -q 'rate limit.txt' b", "Exit code 1\nFiles rate limit.txt and b differ"))
            self.assertIsNone(self.fail("git diff --no-index a b", "Exit code 1\n" + changed))
            self.assertIsNone(self.fail("npx tsc --noEmit", "Exit code 2\n" + compiler))
        self.assertEqual(self.state()["blockers"], {})

    def test_user_interruptions_never_count(self):
        before = self.state()
        for _ in range(3):
            self.assertIsNone(self.fail("git push", "fatal: Authentication failed", interrupt=True))
        self.assertEqual(self.state(), before)

    def test_recovery_clears_and_rearms(self):
        self.fail("npm publish", "npm ERR! code E401 Unauthorized")
        self.assertIsNotNone(self.fail("npm publish", "npm ERR! code E401 Unauthorized"))
        self.assertIsNone(self.succeed("npm  publish"))
        self.assertIsNone(self.fail("npm publish", "npm ERR! code E401 Unauthorized"))
        self.assertIsNotNone(self.fail("npm publish", "npm ERR! code E401 Unauthorized"))

    def test_unrelated_success_does_not_clear(self):
        self.fail("git push", "fatal: Authentication failed")
        self.succeed("git status")
        self.assertIsNotNone(self.fail("git push", "fatal: Authentication failed"))

    def test_soft_http_failures_count_as_blockers(self):
        command = "curl -sS -o /dev/null -w '%{http_code}' https://api.invalid/x"
        self.assertIsNone(self.succeed(command, stdout="429"))
        note = self.note(self.succeed(command, stdout="429"), event="PostToolUse")
        self.assertIn("quota failure from curl", note)
        self.assertIsNone(self.succeed(command, stdout="200"))
        self.assertEqual(self.state()["blockers"], {})

    def test_successful_responses_that_mention_errors_stay_quiet(self):
        command = "curl -sS https://status.invalid/incidents/42"
        body = '{"resolved": true, "previous_error": "Connection refused"}'
        self.assertIsNone(self.succeed(command, stdout=body))
        self.assertIsNone(self.succeed(command, stdout=body))
        self.assertEqual(self.state()["blockers"], {})

    def test_lead_messages_keep_the_warning_until_recovery(self):
        self.fail("git push", "fatal: Authentication failed")
        self.assertIsNotNone(self.fail("git push", "fatal: Authentication failed"))
        self.prompt("Lead: acknowledged, keep going on independent work.")
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
        self.succeed("git push")
        self.fail("git push", "fatal: Authentication failed")
        self.assertIsNotNone(self.fail("git push", "fatal: Authentication failed"))
        self.assertEqual(len(self.state_files()), 1)

    def test_a_new_brief_starts_clean(self):
        self.fail("git push", "fatal: Authentication failed")
        self.enlist()
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))

    def test_same_command_in_different_directories_stays_apart(self):
        alpha = {"cwd": "/work/alpha"}
        beta = {"cwd": "/work/beta"}
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed", **alpha))
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed", **beta))
        self.tool_in("/work/alpha", "git push")
        self.assertIsNotNone(self.fail("git push", "fatal: Authentication failed", **beta))

    def test_same_failure_on_different_hosts_stays_apart(self):
        for host in ("alpha", "beta"):
            self.assertIsNone(self.fail(f"git push https://{host}.invalid/repo HEAD", f"fatal: Authentication failed for 'https://{host}.invalid/repo'"))
        self.succeed("git push https://alpha.invalid/repo HEAD")
        self.assertIsNotNone(self.fail("git push https://beta.invalid/repo HEAD", "fatal: Authentication failed"))

    def test_decisive_lines_deep_inside_large_output_are_read(self):
        red = "x\n" * 60000 + "FAILED tests/test_io.py::test_write\n" + "y\n" * 60000 + "PermissionError: permission denied"
        for _ in range(2):
            self.assertIsNone(self.fail("pytest tests/test_io.py", "Exit code 1\n" + red))

    def test_large_whitespace_responses_classify_quickly(self):
        started = time.monotonic()
        for _ in range(2):
            self.assertIsNone(self.succeed("curl -sS https://api.invalid/x", stdout="\n" * 120000))
        self.assertLess(time.monotonic() - started, 4)

    def test_concurrent_failures_are_all_counted(self):
        commands = [f"tool{index} run" for index in range(12)]
        workers = [threading.Thread(target=self.fail, args=(command, "fatal: Authentication failed")) for command in commands]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        self.assertEqual(len(self.state()["blockers"]), 12)

    def test_state_holds_no_raw_commands_or_errors(self):
        command = f"curl -H 'Authorization: Bearer {SECRET}' https://api.invalid/private-path"
        self.fail(command, f"curl: (7) Failed to connect to api.invalid: Connection refused {SECRET}")
        self.fail(command, f"curl: (7) Failed to connect to api.invalid: Connection refused {SECRET}")
        stored = self.state_files()[0].read_text()
        for leaked in (SECRET, "private-path", "api.invalid", "Connection refused", "curl", "network"):
            self.assertNotIn(leaked, stored)

    def test_wrappers_options_and_setup_resolve_the_executable(self):
        for command, program in (
            ("FOO=1 timeout -s KILL 30 env gh pr create", "gh"),
            ("sudo -n gh pr create --fill", "gh"),
            ("env -u GH_TOKEN -u GITHUB_TOKEN npm whoami", "npm"),
            ("cd web && nice -n 5 npm whoami", "npm"),
        ):
            self.fail(command, "Exit code 1\nnpm error 401 Unauthorized")
            self.assertIn(f"from {program}", self.note(self.fail(command, "Exit code 1\nnpm error 401 Unauthorized")))

    def test_exit_one_after_a_search_in_a_chain_still_counts(self):
        command = "rg -q registry package.json && npm whoami"
        self.assertIsNone(self.fail(command, "Exit code 1\nnpm error 401 Unauthorized"))
        self.assertIn("auth failure from npm", self.note(self.fail(command, "Exit code 1\nnpm error 401 Unauthorized")))

    def test_distinct_blockers_are_capped(self):
        for index in range(40):
            self.fail(f"tool{index} run", "fatal: Authentication failed")
        self.assertEqual(len(self.state()["blockers"]), 32)


class SilentEnd(OrchChildHooks):
    def test_child_turn_without_status_is_sent_back_once(self):
        self.enlist()
        output = self.stop("I looked around and will continue later.")
        self.assertEqual(output["decision"], "block")
        self.assertIn("PLAN, DONE or BLOCKED", output["reason"])
        self.assertIsNone(self.stop("Still nothing.", stop_hook_active=True))

    def test_reports_pass(self):
        self.enlist()
        for message in ("PLAN\n1. read", "**DONE**; changed x", "BLOCKED a3; auth", "notes\n\n## DONE\nproof", "- BLOCKED: quota", "DONE."):
            self.assertIsNone(self.stop(message), message)

    def test_status_anywhere_in_a_long_report_is_found(self):
        self.enlist()
        self.assertIsNone(self.stop("x\n" * 5000 + "DONE; proof ok"))
        self.assertIsNone(self.stop("x\n" * 5000 + "DONE\n" + "y\n" * 5000))
        self.assertIsNone(self.stop("x" * 110000 + "\nDONE\n" + "y" * 110000))

    def test_ambiguous_ends_are_left_alone(self):
        self.enlist()
        self.assertIsNone(self.stop(""))
        self.assertIsNone(self.stop("waiting on build", background_tasks=[{"id": "b1"}]))
        self.assertIsNone(self.stop("   \n"))

    def test_words_that_only_look_like_a_status_are_not_one(self):
        self.enlist()
        self.assertEqual(self.stop("done for now, blocked maybe")["decision"], "block")
        self.assertEqual(self.stop("PLAN.md contains my notes")["decision"], "block")
        self.assertEqual(self.stop("DONEX shipped")["decision"], "block")

    def test_turn_waiting_on_its_own_delegates_is_left_alone_until_woken(self):
        self.enlist()
        started = [{"type": "text", "text": json.dumps({"status": "starting", "workState": "working"})}]
        self.assertIsNone(self.tool("mcp__t3-code__delegate_task", {"mode": "async"}, started))
        self.assertIsNone(self.stop("Reviews running; T3 wakes me."))
        self.prompt("Delegated task completed: APPROVE")
        self.assertEqual(self.stop("Reviews running; T3 wakes me.")["decision"], "block")

    def test_nested_session_ids_do_not_steer_the_gate(self):
        self.enlist()
        started = {"tool_response": {"session_id": "other", "workState": "working"},
                   "session_id": self.session, "tool_name": "mcp__t3-code__delegate_task", "tool_input": {"mode": "async"}}
        self.hook("PostToolUse", "orch-child.sh", json.dumps(started), tool="mcp__t3-code__delegate_task")
        self.assertIsNone(self.stop("Reviews running; T3 wakes me."))

    def test_finished_delegates_and_cleared_waits_do_not_excuse_a_silent_end(self):
        self.enlist()
        finished = [{"type": "text", "text": json.dumps({"status": "completed", "workState": "result_available"})}]
        self.tool("mcp__t3-code__delegate_task", {"mode": "wait"}, finished)
        self.tool("mcp__t3-code__t3_background_wait", {"taskIds": ["x"], "waiting": False}, "{}")
        self.assertEqual(self.stop("Merged the review notes.")["decision"], "block")
        self.tool("mcp__t3-code__t3_background_wait", {"taskIds": ["x"]}, "{}")
        self.tool("mcp__t3-code__t3_background_wait", {"taskIds": ["x"], "waiting": False}, "{}")
        self.assertEqual(self.stop("Build finished.")["decision"], "block")
        self.tool("mcp__t3-code__t3_background_wait", {"taskIds": ["x"]}, "{}")
        self.assertIsNone(self.stop("Tests running; I am woken when they end."))


class NonChildSessions(OrchChildHooks):
    def test_failures_and_stops_never_touch_ordinary_sessions(self):
        for _ in range(3):
            self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
        self.assertIsNone(self.succeed("git push"))
        self.assertIsNone(self.stop("no status here"))
        self.assertIsNone(self.prompt("hello"))
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_ordinary_prompts_stops_and_tools_never_start_python(self):
        sentinel = self.root / "python-started"
        fake = self.root / "fake-python"
        fake.mkdir()
        for program in ("bash", "cat"):
            (fake / program).symlink_to(shutil.which(program))
        (fake / "python3").write_text(f"#!{shutil.which('bash')}\n: > {sentinel}\n")
        (fake / "python3").chmod(0o755)
        environment = {**self.environment, "PATH": str(fake)}
        payloads = (
            ("UserPromptSubmit", None, {"session_id": self.session, "prompt": "hello"}),
            ("Stop", None, {"session_id": self.session, "last_assistant_message": "no status"}),
            ("PostToolUse", "Bash", {"session_id": self.session, "tool_name": "Bash", "tool_input": {"command": "ls"}}),
            ("PostToolUse", "mcp__x__y", {"session_id": self.session, "tool_name": "mcp__x__y", "tool_input": {}}),
        )
        for event, tool, payload in payloads:
            self.assertIsNone(self.hook(event, "orch-child.sh", payload, tool=tool, environment=environment))
        self.assertFalse(sentinel.exists())
        self.hook("UserPromptSubmit", "orch-child.sh", {"session_id": self.session, "prompt": MARKER}, environment=environment)
        self.assertTrue(sentinel.exists())

    def test_sessions_are_isolated(self):
        self.enlist()
        self.fail("git push", "fatal: Authentication failed", session="other")
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed", session="other"))
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))

    def test_garbage_input_exits_quietly(self):
        for event in ("UserPromptSubmit", "Stop"):
            for body in ("not json", "[1, 2]", '{"session_id": 5}'):
                self.assertIsNone(self.hook(event, "orch-child.sh", body))
        for body in ("not json", "[1, 2]", json.dumps({"session_id": self.session, "tool_name": "Bash", "tool_input": "ls", "error": "x"})):
            self.assertIsNone(self.hook("PostToolUseFailure", "record-tool-failure.py", body, tool="Bash"))
        self.assertIsNone(self.hook("PostToolUse", "orch-child.sh", "[1, 2]", tool="Bash"))

    def test_undecodable_or_null_input_exits_quietly(self):
        self.enlist()
        stop = json.dumps({"session_id": self.session, "last_assistant_message": "no status"})
        self.assertIsNone(self.hook("Stop", "orch-child.sh", stop.encode().replace(b"no status", b"no \xff status")))
        self.assertIsNone(self.hook("Stop", "orch-child.sh", stop.encode().replace(b"no status", b"DONE\x00")))

    def test_marked_prompt_without_python_exits_quietly(self):
        no_python = self.root / "no-python"
        no_python.mkdir()
        for program in ("bash", "cat"):
            (no_python / program).symlink_to(shutil.which(program))
        environment = {**self.environment, "PATH": str(no_python)}
        self.assertIsNone(self.hook("UserPromptSubmit", "orch-child.sh", {"session_id": self.session, "prompt": MARKER}, environment=environment))

    def test_special_files_at_state_paths_never_hang(self):
        self.enlist()
        for suffix in (".json", ".tmp", ".lock"):
            path = self.state_directory / f"{self.session}{suffix}"
            if path.exists():
                path.unlink()
            os.mkfifo(path)
            started = time.monotonic()
            self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
            self.assertIsNone(self.stop("DONE"))
            self.assertLess(time.monotonic() - started, 4)
            path.unlink(missing_ok=True)
            self.enlist()

    def test_state_directory_that_is_not_ours_is_refused(self):
        self.state_directory.write_text("")
        self.assertIsNone(self.prompt(MARKER))
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
        self.assertEqual(self.state_files(), [])
        self.state_directory.unlink()
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir(mode=0o700)
        self.state_directory.symlink_to(elsewhere)
        self.prompt(MARKER)
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.state_directory.unlink()
        self.state_directory.mkdir(mode=0o755)
        self.state_directory.chmod(0o755)
        self.prompt(MARKER)
        self.assertEqual(list(self.state_directory.iterdir()), [])

    def test_symlinked_state_file_is_refused(self):
        self.enlist()
        target = self.root / "target.json"
        target.write_text("{}")
        path = self.state_directory / f"{self.session}.json"
        path.unlink()
        path.symlink_to(target)
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
        self.assertEqual(target.read_text(), "{}")

    def test_corrupt_or_wrongly_shaped_state_is_reset(self):
        self.enlist()
        for broken in ("{broken", "[]", '{"blockers": []}', '{"blockers": {"k": {"count": "x"}}}'):
            self.state_files()[0].write_text(broken)
            self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
            self.assertIsNotNone(self.fail("git push", "fatal: Authentication failed"))

    def test_held_lock_gives_up_within_the_hook_timeout(self):
        self.enlist()
        with open(self.state_directory / f"{self.session}.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            started = time.monotonic()
            self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
            self.assertLess(time.monotonic() - started, 4)
        self.assertIsNone(self.fail("git push", "fatal: Authentication failed"))
        self.assertIsNotNone(self.fail("git push", "fatal: Authentication failed"))

    def test_writes_replace_the_state_whole(self):
        self.enlist()
        self.fail("git push", "fatal: Authentication failed")
        (self.state_directory / f"{self.session}.tmp").write_text('{"partial')
        self.assertIsNotNone(self.fail("git push", "fatal: Authentication failed"))
        self.assertFalse((self.state_directory / f"{self.session}.tmp").exists())

    def test_stale_state_is_pruned_when_a_child_enlists(self):
        self.enlist()
        self.enlist(session="active")
        stale = time.time() - 8 * 24 * 3600
        for suffix in (".json", ".lock"):
            os.utime(self.state_directory / f"{self.session}{suffix}", (stale, stale))
        self.enlist(session="fresh")
        self.assertEqual(sorted(path.name for path in self.state_directory.iterdir()), ["active.json", "active.lock", "fresh.json", "fresh.lock"])

    def test_stale_state_in_use_is_kept(self):
        self.enlist()
        stale = time.time() - 8 * 24 * 3600
        os.utime(self.state_directory / f"{self.session}.json", (stale, stale))
        with open(self.state_directory / f"{self.session}.lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.enlist(session="fresh")
        self.assertIn(f"{self.session}.json", [path.name for path in self.state_directory.iterdir()])


if __name__ == "__main__":
    unittest.main()
