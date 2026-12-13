import contextlib
import copy
import importlib.util
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "bin" / "context-probe.py"
FAKE_CLAUDE = REPO / "tests" / "context-probe" / "fake-claude"
COMMITTED_BASELINE = REPO / "tests" / "context-probe" / "baseline.json"
HOOKS = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "true"},
                                                {"type": "command", "command": "true"}]}]}}


def load_probe():
    spec = importlib.util.spec_from_file_location(f"context_probe_{uuid.uuid4().hex}", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


probe = load_probe()


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def make_candidate(root):
    write(root / "global" / "AGENTS.md", "# fleet rules\n" + "Keep it lean.\n" * 40)
    write(root / "global" / "claude-settings.json", json.dumps({"model": "sonnet", "advisorModel": None}))
    shutil.copy(REPO / "global" / "merge-settings.jq", root / "global" / "merge-settings.jq")
    for name in ("alpha", "beta"):
        write(root / "skills" / name / "SKILL.md", f"---\nname: {name}\ndescription: Use when {name}.\n---\n")
    write(root / "agents" / "helper.md", "---\nname: helper\ndescription: helps\n---\n")
    write(root / "plugin" / "hooks" / "hooks.json", json.dumps(HOOKS))
    write(root / "docs" / "notes.md", "notes\n")
    git(root, "init", "-q", "-b", "main")
    git(root, "-c", "user.email=t@example.com", "-c", "user.name=t", "add", ".")
    git(root, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "base")


class ProbeCase(unittest.TestCase):
    def setUp(self):
        self.scratch = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.scratch, ignore_errors=True)
        self.root = self.scratch / "candidate"
        self.root.mkdir()
        make_candidate(self.root)
        fake_bin = self.scratch / "bin"
        fake_bin.mkdir()
        (fake_bin / "claude").symlink_to(FAKE_CLAUDE)
        self.without_claude = self.scratch / "tools"
        self.without_claude.mkdir()
        for tool in ("git", "jq"):
            (self.without_claude / tool).symlink_to(shutil.which(tool))
        installed = self.scratch / "installed"
        installed.mkdir()
        self.environment = {
            "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(self.scratch),
            "CLAUDE_CONFIG_DIR": str(installed),
            "ANTHROPIC_AUTH_TOKEN": "fixture-token",
            "T3CODE_THREAD_ID": "thread",
            "CLAUDE_CODE_ENTRYPOINT": "t3-code",
        }

    def live(self, cwd=None, extra=()):
        with mock.patch.dict(os.environ, self.environment, clear=True):
            record, error = probe.live(self.root, cwd, 3, "opus", list(extra))
        self.assertIsNone(error)
        return record

    def baseline_from(self, record):
        return {"schema": 1, "tolerance": {"ratio": 0.02, "min_tokens": 500},
                "profiles": {record["profile"]: probe.baseline_entry(record)}}

    def status(self, record, baseline):
        return probe.verdict(record, baseline, 3)


class OverlayTest(ProbeCase):
    def test_candidate_harness_loads_and_passes_its_own_baseline(self):
        record = self.live()
        result = self.status(record, self.baseline_from(record))
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(record["context"]["memory"], ["ai-setup:global/AGENTS.md", "user:CLAUDE.md"])
        self.assertEqual(record["context"]["user_skills"], ["alpha", "beta"])
        self.assertTrue(record["candidate_plugin_loaded"])
        self.assertEqual(record["session_start_hooks"], {"seen": 2, "failed": 0})

    def test_benign_candidate_skill_is_seen_and_stays_within_tolerance(self):
        baseline = self.baseline_from(self.live())
        write(self.root / "skills" / "gamma" / "SKILL.md", "---\nname: gamma\ndescription: Use when gamma.\n---\n")
        record = self.live()
        self.assertIn("gamma", record["context"]["user_skills"])
        self.assertIsNotNone(record["source"]["dirty_digest"])
        self.assertEqual(self.status(record, baseline)["status"], "PASS")

    def test_removed_candidate_skill_does_not_come_back_and_fails_until_rebaselined(self):
        baseline = self.baseline_from(self.live())
        shutil.rmtree(self.root / "skills" / "beta")
        (self.root / "agents" / "helper.md").unlink()
        record = self.live()
        self.assertEqual(record["context"]["user_skills"], ["alpha"])
        result = self.status(record, baseline)
        self.assertIn("skills in the baseline but not loaded: beta; rebaseline if intended", result["fail"])
        self.assertIn("agents in the baseline but not loaded: helper; rebaseline if intended", result["fail"])
        self.assertEqual(self.status(record, self.baseline_from(record))["status"], "PASS")

    def test_missing_global_rules_fail_even_though_tokens_drop(self):
        baseline = self.baseline_from(self.live())
        (self.root / "global" / "AGENTS.md").unlink()
        record = self.live()
        self.assertLess(record["input_total_median"], baseline["profiles"][record["profile"]]["input_total_median"])
        result = self.status(record, baseline)
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("instructions not loaded: ai-setup:global/AGENTS.md", result["fail"])

    def test_clean_checkout_has_no_dirty_digest(self):
        self.assertIsNone(probe.candidate_identity(self.root)["dirty_digest"])
        write(self.root / "docs" / "untracked.md", "")
        self.assertIsNotNone(probe.candidate_identity(self.root)["dirty_digest"])

    def test_removed_tool_fails(self):
        baseline = self.baseline_from(self.live())
        result = self.status(self.live(extra=["--disallowedTools", "Bash"]), baseline)
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("tools missing: Bash", result["fail"])

    def test_settings_the_cli_rejects_fail(self):
        write(self.root / "global" / "claude-settings.json", json.dumps({"rejectedByFakeClaude": True}))
        result = self.status(self.live(), None)
        self.assertIn("candidate settings rejected by the CLI", result["fail"])

    def test_overlay_drops_null_settings_and_never_writes_tokens(self):
        with mock.patch.dict(os.environ, self.environment, clear=True):
            config = self.scratch / "overlay"
            probe.write_overlay(self.root, config)
            environment = probe.probe_environment(config)
        settings = json.loads((config / "settings.json").read_text())
        self.assertNotIn("advisorModel", settings)
        self.assertEqual(settings["enabledPlugins"], {})
        self.assertNotIn("fixture-token", (config / "settings.json").read_text())
        self.assertEqual((config / "CLAUDE.md").read_text(), f"@{self.root / 'global' / 'AGENTS.md'}\n")
        self.assertFalse(any(key.startswith(("T3CODE_", "CLAUDE_CODE_")) for key in environment))
        self.assertEqual(environment["CLAUDE_CONFIG_DIR"], str(config))

    def test_auth_comes_from_installed_settings_in_memory_only(self):
        installed = Path(self.environment["CLAUDE_CONFIG_DIR"])
        write(installed / "settings.json", json.dumps({"env": {"ANTHROPIC_AUTH_TOKEN": "installed-token"}}))
        environment = dict(self.environment)
        del environment["ANTHROPIC_AUTH_TOKEN"]
        with mock.patch.dict(os.environ, environment, clear=True):
            self.assertEqual(probe.probe_environment(self.scratch / "x")["ANTHROPIC_AUTH_TOKEN"], "installed-token")

    def test_missing_auth_or_cli_is_reported_unavailable(self):
        environment = dict(self.environment)
        del environment["ANTHROPIC_AUTH_TOKEN"]
        with mock.patch.dict(os.environ, environment, clear=True):
            record, error = probe.live(self.root, None, 3, "opus", [])
        self.assertIsNone(record)
        self.assertIn("no token or API key", error)
        with mock.patch.dict(os.environ, {**self.environment, "PATH": str(self.without_claude)}, clear=True):
            record, error = probe.live(self.root, None, 3, "opus", [])
        self.assertEqual(error, "claude CLI not found")

    def test_repo_instructions_are_required_when_present(self):
        repo = self.scratch / "repo"
        write(repo / "AGENTS.md", "repo rules\n")
        record = self.live(cwd=repo)
        self.assertIn("repo:AGENTS.md", record["context"]["memory"])
        result = self.status(record, None)
        self.assertEqual(result["status"], "INSUFFICIENT_DATA")
        record["context"]["memory"].remove("repo:AGENTS.md")
        self.assertIn("instructions not loaded: repo:AGENTS.md", self.status(record, None)["fail"])


class VerdictTest(ProbeCase):
    def setUp(self):
        super().setUp()
        self.record = self.live()
        self.baseline = self.baseline_from(self.record)

    def mutated(self):
        return copy.deepcopy(self.record)

    def test_missing_skill_or_agent_fails(self):
        record = self.mutated()
        record["context"]["user_skills"].remove("beta")
        record["context"]["user_agents"] = []
        result = self.status(record, self.baseline)
        self.assertIn("skills not loaded: beta", result["fail"])
        self.assertIn("agents not loaded: helper", result["fail"])

    def test_deferred_schemas_moving_into_loaded_context_fail(self):
        record = self.mutated()
        record["context"]["loaded_estimate"] += record["context"]["deferred_estimate"]
        record["context"]["deferred_estimate"] = 0
        self.assertEqual(self.status(record, self.baseline)["status"], "FAIL")

    def test_input_median_over_tolerance_fails_and_within_passes(self):
        record = self.mutated()
        record["input_total_median"] += 499
        self.assertEqual(self.status(record, self.baseline)["status"], "PASS")
        record["input_total_median"] += 2
        self.assertEqual(self.status(record, self.baseline)["status"], "FAIL")

    def test_cli_drift_is_insufficient_but_identity_loss_still_fails(self):
        record = self.mutated()
        record["cli_version"] = "10.0.0"
        record["input_total_median"] *= 2
        self.assertEqual(self.status(record, self.baseline)["status"], "INSUFFICIENT_DATA")
        record["context"]["memory"] = []
        self.assertEqual(self.status(record, self.baseline)["status"], "FAIL")

    def test_host_harness_leaking_into_the_probe_is_unverified(self):
        for leak in ("skill", "memory", "plugin"):
            record = self.mutated()
            if leak == "skill":
                record["context"]["user_skills"].append("installed-only")
            elif leak == "memory":
                record["context"]["foreign_memory"] = 1
            else:
                record["candidate_plugin_loaded"] = False
            self.assertEqual(self.status(record, self.baseline)["status"], "UNVERIFIED", leak)

    def test_failed_or_missing_hooks_fail(self):
        record = self.mutated()
        record["session_start_hooks"] = {"seen": 2, "failed": 1}
        self.assertIn("1 SessionStart hooks failed", self.status(record, self.baseline)["fail"])
        record["session_start_hooks"] = {"seen": 1, "failed": 0}
        self.assertIn("SessionStart hooks ran 1 of 2", self.status(record, self.baseline)["fail"])

    def test_too_few_good_runs_or_no_baseline_are_insufficient(self):
        record = self.mutated()
        record["runs"][0]["ok"] = False
        self.assertEqual(self.status(record, self.baseline)["status"], "INSUFFICIENT_DATA")
        self.assertIn("no baseline for profile cli/empty-dir", self.status(self.record, None)["insufficient"])


class ParseTest(unittest.TestCase):
    INIT = {"type": "system", "subtype": "init", "tools": ["Bash"], "plugins": []}

    def stream(self, usage, reply="OK"):
        events = [self.INIT, {"type": "result", "result": reply, "is_error": False, "usage": usage}]
        return "\n".join(json.dumps(event) for event in events)

    def test_missing_cache_fields_are_unavailable_not_zero(self):
        _, _, run = probe.parse_stream(self.stream({"input_tokens": 5, "cache_creation_input_tokens": 9}))
        self.assertIsNone(run["input_total"])
        self.assertFalse(run["ok"])

    def test_cache_inclusive_input_sums_all_three(self):
        usage = {"input_tokens": 1, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 3}
        self.assertEqual(probe.parse_stream(self.stream(usage))[2]["input_total"], 6)

    def test_reply_other_than_ok_or_malformed_stream_is_not_ok(self):
        usage = {"input_tokens": 1, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 3}
        self.assertIn("reply was not OK", probe.parse_stream(self.stream(usage, "Sure!"))[2]["problems"])
        self.assertFalse(probe.parse_stream("not json\n{")[2]["ok"])

    def test_unknown_context_format_is_unrecognised(self):
        self.assertIsNone(probe.parse_context("Context: lots", Path("/r"), Path("/c"), Path("/k")))

    def test_token_cells(self):
        self.assertEqual([probe.parse_tokens(t) for t in ("1.6k", "~40", "< 20", "36", "1m")],
                         [1600, 40, 20, 36, 1_000_000])


class ChangedTest(ProbeCase):
    def run_main(self, *args):
        output = io.StringIO()
        with mock.patch.dict(os.environ, self.environment, clear=True), contextlib.redirect_stdout(output):
            code = probe.main(["--root", str(self.root), *args])
        return code, output.getvalue()

    def test_docs_only_change_skips_without_calling_claude(self):
        write(self.root / "docs" / "notes.md", "more\n")
        write(self.root / "docs" / "new.md", "new\n")
        self.assertEqual(probe.harness_changes(self.root, "main"), [])
        self.environment["PATH"] = str(self.without_claude)
        code, output = self.run_main("run", "--base", "main")
        self.assertEqual(code, 0)
        self.assertIn("SKIPPED", output)

    def test_staged_unstaged_renamed_deleted_and_untracked_harness_paths(self):
        write(self.root / "skills" / "alpha" / "SKILL.md", "---\nname: alpha\ndescription: changed\n---\n")
        git(self.root, "add", "skills/alpha/SKILL.md")
        write(self.root / "global" / "AGENTS.md", "changed\n")
        git(self.root, "mv", "agents/helper.md", "agents/assistant.md")
        (self.root / "plugin" / "hooks" / "hooks.json").unlink()
        write(self.root / "plugin" / "hooks" / "new.py", "")
        write(self.root / "skills" / "alpha" / "notes.md", "body only\n")
        write(self.root / "global" / "with space.md", "spaced\n")
        self.assertEqual(probe.harness_changes(self.root, "main"), [
            "agents/assistant.md", "agents/helper.md", "global/AGENTS.md", "global/with space.md",
            "plugin/hooks/hooks.json", "plugin/hooks/new.py", "skills/alpha/SKILL.md",
        ])

    def test_harness_change_drives_the_live_probe(self):
        write(self.root / "skills" / "alpha" / "SKILL.md", "---\nname: alpha\ndescription: Use when alpha now.\n---\n")
        code, output = self.run_main("--baseline", str(self.scratch / "none.json"), "run", "--base", "main")
        self.assertEqual(code, 3)
        self.assertIn("no baseline for profile cli/empty-dir", output)
        self.environment["PATH"] = str(self.without_claude)
        code, output = self.run_main("run", "--base", "main")
        self.assertEqual((code, "claude CLI not found" in output), (3, True))

    def test_unresolvable_base_widens_to_a_live_run(self):
        self.assertIsNone(probe.harness_changes(self.root, "no-such-ref"))
        self.environment["PATH"] = str(self.without_claude)
        code, output = self.run_main("run", "--base", "no-such-ref")
        self.assertEqual(code, 3)
        self.assertNotIn("SKIPPED", output)

    def test_rebaseline_then_check_round_trip(self):
        baseline = self.scratch / "baseline.json"
        self.assertEqual(self.run_main("--baseline", str(baseline), "rebaseline")[0], 0)
        code, output = self.run_main("--baseline", str(baseline), "--json", "run")
        self.assertEqual(code, 0)
        saved = self.scratch / "record.json"
        saved.write_text(output)
        self.assertEqual(self.run_main("--baseline", str(baseline), "check", str(saved))[0], 0)
        (self.root / "global" / "AGENTS.md").unlink()
        code, _ = self.run_main("--baseline", str(baseline), "rebaseline")
        self.assertEqual(code, 1)
        self.assertIn("cli/empty-dir", json.loads(baseline.read_text())["profiles"])


class CommittedBaselineTest(unittest.TestCase):
    def test_baseline_is_sanitized_and_requires_core_tools(self):
        text = COMMITTED_BASELINE.read_text()
        self.assertNotIn("/home/", text)
        self.assertNotIn("/tmp/", text)
        profile = json.loads(text)["profiles"]["cli/empty-dir"]
        self.assertTrue({"Bash", "Read", "Edit", "Write", "Skill"} <= set(profile["tools"]))
        self.assertGreater(profile["input_total_median"], profile["loaded_estimate"] // 2)

    def test_baseline_identities_still_exist_in_this_checkout(self):
        profile = json.loads(COMMITTED_BASELINE.read_text())["profiles"]["cli/empty-dir"]
        expected = probe.expected_identities(REPO, REPO / "no-such-dir")
        self.assertLessEqual(set(profile["skills"]), set(expected["skills"]))
        self.assertLessEqual(set(profile["agents"]), set(expected["agents"]))
        self.assertIn("ai-setup:global/AGENTS.md", profile["memory"])


if __name__ == "__main__":
    unittest.main()
