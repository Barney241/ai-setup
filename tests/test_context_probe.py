import contextlib
import copy
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "bin" / "context-probe.py"
FAKE_CLAUDE = REPO / "tests" / "context-probe" / "fake-claude"
COMMITTED_BASELINE = REPO / "tests" / "context-probe" / "baseline.json"
HOOKS = {"hooks": {"SessionStart": [{"hooks": [
    {"type": "command", "command": 'bash "${CLAUDE_PLUGIN_ROOT}/hooks/direnv.sh"'},
    {"type": "command", "command": 'bash "${CLAUDE_PLUGIN_ROOT}/hooks/context.sh"'},
]}]}}
ISOLATED_GIT = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
sys.dont_write_bytecode = True


def load_probe():
    spec = importlib.util.spec_from_file_location(f"context_probe_{uuid.uuid4().hex}", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


probe = load_probe()


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, env={**os.environ, **ISOLATED_GIT})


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
    write(root / "plugin" / ".claude-plugin" / "plugin.json", json.dumps({"name": "ai-setup"}))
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
            **ISOLATED_GIT,
        }

    def live(self, extra=(), scenario=None):
        environment = dict(self.environment)
        if scenario is not None:
            plan = self.scratch / f"scenario-{uuid.uuid4().hex}.json"
            plan.write_text(json.dumps(scenario))
            environment["FAKE_CLAUDE_SCENARIO"] = str(plan)
        with mock.patch.dict(os.environ, environment, clear=True):
            record, error = probe.live(self.root, 3, "opus", list(extra))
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
        self.assertEqual(record["context"]["builtin_skills"], ["simplify"])
        self.assertEqual(record["expected"]["session_start_hooks"], ["context.sh", "direnv.sh"])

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

    def test_clean_checkout_or_non_harness_edit_has_no_dirty_digest(self):
        self.assertIsNone(probe.candidate_identity(self.root)["dirty_digest"])
        write(self.root / "docs" / "untracked.md", "")
        self.assertIsNone(probe.candidate_identity(self.root)["dirty_digest"])
        write(self.root / "skills" / "gamma" / "SKILL.md", "---\nname: gamma\n---\n")
        self.assertIsNotNone(probe.candidate_identity(self.root)["dirty_digest"])
        shutil.rmtree(self.root / "skills" / "gamma")
        write(self.root / "skills" / "alpha" / "SKILL.md", "---\nname: alpha\ndescription: one\n---\n")
        first = probe.candidate_identity(self.root)["dirty_digest"]
        write(self.root / "skills" / "alpha" / "SKILL.md", "---\nname: alpha\ndescription: two\n---\n")
        second = probe.candidate_identity(self.root)["dirty_digest"]
        self.assertIsNotNone(first)
        self.assertNotEqual(first, second)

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
            self.assertEqual(probe.write_overlay(self.root, config), [])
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

    def test_auth_comes_wholly_from_one_source(self):
        installed = Path(self.environment["CLAUDE_CONFIG_DIR"])
        write(installed / "settings.json", json.dumps({"env": {"ANTHROPIC_BASE_URL": "https://proxy.invalid",
                                                                "ANTHROPIC_AUTH_TOKEN": "installed-token"}}))
        environment = {**self.environment, "ANTHROPIC_API_KEY": "direct-key"}
        del environment["ANTHROPIC_AUTH_TOKEN"]
        with mock.patch.dict(os.environ, environment, clear=True):
            mixed = probe.probe_environment(self.scratch / "x")
        self.assertEqual(mixed["ANTHROPIC_API_KEY"], "direct-key")
        self.assertNotIn("ANTHROPIC_BASE_URL", mixed)
        self.assertNotIn("ANTHROPIC_AUTH_TOKEN", mixed)
        del environment["ANTHROPIC_API_KEY"]
        environment["ANTHROPIC_BASE_URL"] = "https://stale.invalid"
        with mock.patch.dict(os.environ, environment, clear=True):
            fallback = probe.probe_environment(self.scratch / "x")
        self.assertEqual((fallback["ANTHROPIC_BASE_URL"], fallback["ANTHROPIC_AUTH_TOKEN"]),
                         ("https://proxy.invalid", "installed-token"))

    def test_overlay_excludes_the_installed_home_rules(self):
        with mock.patch.dict(os.environ, self.environment, clear=True):
            probe.write_overlay(self.root, self.scratch / "overlay")
        settings = json.loads((self.scratch / "overlay" / "settings.json").read_text())
        self.assertIn(str(self.scratch / ".claude" / "CLAUDE.md"), settings["claudeMdExcludes"])

    def test_missing_auth_or_cli_is_reported_unavailable(self):
        environment = dict(self.environment)
        del environment["ANTHROPIC_AUTH_TOKEN"]
        with mock.patch.dict(os.environ, environment, clear=True):
            record, error = probe.live(self.root, 3, "opus", [])
        self.assertIsNone(record)
        self.assertIn("no token or API key", error)
        with mock.patch.dict(os.environ, {**self.environment, "PATH": str(self.without_claude)}, clear=True):
            record, error = probe.live(self.root, 3, "opus", [])
        self.assertEqual(error, "claude CLI not found")

    def test_deleted_hooks_fail_against_the_baseline(self):
        baseline = self.baseline_from(self.live())
        write(self.root / "plugin" / "hooks" / "hooks.json", json.dumps({"hooks": {}}))
        result = self.status(self.live(), baseline)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["fail"],
                         ["SessionStart hooks in the baseline but not configured: context.sh, direnv.sh; rebaseline if intended"])

    def test_hook_replaced_with_a_no_op_fails(self):
        baseline = self.baseline_from(self.live())
        hooks = copy.deepcopy(HOOKS)
        hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"] = "true"
        write(self.root / "plugin" / "hooks" / "hooks.json", json.dumps(hooks))
        result = self.status(self.live(), baseline)
        self.assertEqual(result["fail"],
                         ["SessionStart hooks in the baseline but not configured: direnv.sh; rebaseline if intended"])

    def test_built_in_skill_turned_off_fails(self):
        baseline = self.baseline_from(self.live())
        result = self.status(self.live(scenario={"no_builtin": True}), baseline)
        self.assertEqual(result["fail"], ["built-in skills in the baseline but not loaded: simplify; rebaseline if intended"])

    def test_a_later_run_losing_a_capability_is_caught(self):
        baseline = self.baseline_from(self.live())
        lost_tool = self.status(self.live(scenario={"runs": {"3": {"drop_tool": "Bash"}}}), baseline)
        self.assertEqual((lost_tool["status"], lost_tool["fail"]), ("FAIL", ["tools missing: Bash"]))
        lost_plugin = self.status(self.live(scenario={"runs": {"3": {"skip_plugin": True}}}), baseline)
        self.assertEqual((lost_plugin["status"], lost_plugin["unverified"]),
                         ("UNVERIFIED", ["ai-setup plugin did not load from the candidate checkout"]))
        lost_hook = self.status(self.live(scenario={"runs": {"3": {"hooks_seen": 1}}}), baseline)
        self.assertEqual((lost_hook["status"], lost_hook["fail"]), ("FAIL", ["SessionStart hooks ran 1 of 2"]))

    def test_median_is_taken_across_unequal_runs(self):
        plain = self.live()["input_total_median"]
        runs = {"1": {"extra_tokens": 0}, "2": {"extra_tokens": 5000}, "3": {"extra_tokens": 100}}
        self.assertEqual(self.live(scenario={"runs": runs})["input_total_median"], plain + 100)

    def test_error_result_or_missing_identity_is_insufficient(self):
        baseline = self.baseline_from(self.live())
        errored = self.status(self.live(scenario={"runs": {"2": {"is_error": True}}}), baseline)
        self.assertEqual(errored["status"], "INSUFFICIENT_DATA")
        self.assertIn("run 2: reply was not OK", errored["insufficient"])
        anonymous = {"runs": {str(n): {"model": None, "version": None} for n in (1, 2, 3)}}
        record = self.live(scenario=anonymous)
        self.assertEqual(self.status(record, baseline)["status"], "INSUFFICIENT_DATA")
        self.assertIn("run 1: init event lacks model or CLI version", self.status(record, baseline)["insufficient"])
        self.assertEqual(probe.verdict(record, None, 3, compare=False)["status"], "INSUFFICIENT_DATA")

    def test_timeouts_are_reported_unavailable(self):
        with mock.patch.object(probe, "RUN_TIMEOUT", 1):
            record = self.live(scenario={"context_sleep": 3, "runs": {"1": {"sleep": 3}}})
        self.assertIn("/context timed out", record["unavailable"])
        self.assertIn("run 1: claude timed out", record["unavailable"])

    def test_candidate_auth_settings_never_reach_the_overlay(self):
        baseline = self.baseline_from(self.live())
        write(self.root / "global" / "claude-settings.json",
              json.dumps({"env": {"ANTHROPIC_AUTH_TOKEN": "candidate-secret", "KEEP": "1"}}))
        self.assertEqual(self.status(self.live(), baseline)["status"], "PASS")
        with mock.patch.dict(os.environ, self.environment, clear=True):
            probe.write_overlay(self.root, self.scratch / "overlay")
        self.assertEqual(json.loads((self.scratch / "overlay" / "settings.json").read_text())["env"], {"KEEP": "1"})

    def test_credentials_in_stderr_never_reach_the_record(self):
        line = "401 Authorization: Bearer fixture-token rejected; key fixture-token, sk-ant-abc123 revoked"
        record = self.live(scenario={"runs": {"1": {"exit": 1, "stderr": line}}})
        published = json.dumps(record)
        for secret in ("fixture-token", "sk-ant-abc123"):
            self.assertNotIn(secret, published)

    def test_renamed_candidate_plugin_is_unverified(self):
        baseline = self.baseline_from(self.live())
        write(self.root / "plugin" / ".claude-plugin" / "plugin.json", json.dumps({"name": "renamed"}))
        result = self.status(self.live(), baseline)
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertIn("ai-setup plugin did not load from the candidate checkout", result["unverified"])

    def test_every_run_is_checked_not_only_the_first(self):
        baseline = self.baseline_from(self.live())
        failed_hook = self.status(self.live(scenario={"runs": {"2": {"hook_outcome": "error"}}}), baseline)
        self.assertIn("2 SessionStart hooks failed", failed_hook["fail"])
        other_model = self.status(self.live(scenario={"runs": {"3": {"model": "claude-other"}}}), baseline)
        self.assertEqual(other_model["status"], "INSUFFICIENT_DATA")
        self.assertIn("runs disagree on model or CLI version", other_model["insufficient"])

    def test_nonzero_exit_or_stream_stderr_rejection_is_not_a_pass(self):
        baseline = self.baseline_from(self.live())
        exited = self.status(self.live(scenario={"runs": {"2": {"exit": 7}}}), baseline)
        self.assertEqual(exited["status"], "INSUFFICIENT_DATA")
        self.assertIn("run 2: claude exited 7", exited["insufficient"])
        context_failed = self.status(self.live(scenario={"context_exit": 2}), baseline)
        self.assertIn("/context exited 2", context_failed["insufficient"])
        rejected = self.status(self.live(scenario={"runs": {"1": {"stderr": "These settings did not load"}}}), baseline)
        self.assertIn("candidate settings rejected by the CLI", rejected["fail"])

    def test_unreadable_token_counts_are_insufficient_not_zero(self):
        baseline = self.baseline_from(self.live())
        result = self.status(self.live(scenario={"context_unreadable": True}), baseline)
        self.assertEqual(result["status"], "INSUFFICIENT_DATA")
        self.assertIn("/context token counts unreadable: System tools", result["insufficient"])

    def test_extra_plugin_or_project_skill_is_unverified(self):
        baseline = self.baseline_from(self.live())
        plugin_record = self.live(scenario={"extra_plugin": True})
        self.assertEqual(self.status(plugin_record, baseline)["unverified"], ["1 plugins came from outside the candidate"])
        project_record = self.live(scenario={"project_skill": True})
        self.assertEqual(self.status(project_record, baseline)["unverified"],
                         ["1 skills came from outside the candidate (Project 1)"])
        published = json.dumps([plugin_record, project_record])
        for private in ("/opt/elsewhere", "elsewhere", "repo-only", str(self.root)):
            self.assertNotIn(private, published)

    def test_failed_run_shows_its_stderr_and_is_not_called_drift(self):
        baseline = self.baseline_from(self.live())
        scenario = {"runs": {str(n): {"exit": 1, "stderr": "API Error: 401 token expired"} for n in (1, 2, 3)}}
        record = self.live(scenario=scenario)
        result = self.status(record, baseline)
        self.assertIn("run 1: claude exited 1: API Error: 401 token expired", result["insufficient"])
        record["cli_version"] = record["model"] = None
        self.assertFalse(any("different" in line for line in self.status(record, baseline)["insufficient"]))

    def test_failed_run_stderr_is_redacted(self):
        baseline = self.baseline_from(self.live())
        line = "connect https://box.tail0000.ts.net:8317/v1 from 100.64.0.9:22 via /home/someone/.claude/x on box.tail0000.ts.net"
        record = self.live(scenario={"runs": {"1": {"exit": 1, "stderr": line}}})
        self.assertIn("run 1: claude exited 1: connect <url> from <ip> via <path> on <host>",
                      self.status(record, baseline)["insufficient"])
        for private in ("tail0000", "100.64", "someone"):
            self.assertNotIn(private, json.dumps(record))

    def test_null_stream_event_is_ignored(self):
        baseline = self.baseline_from(self.live())
        self.assertEqual(self.status(self.live(scenario={"null_event": True}), baseline)["status"], "PASS")

    def test_candidate_enabled_plugins_are_unverified(self):
        baseline = self.baseline_from(self.live())
        write(self.root / "global" / "claude-settings.json",
              json.dumps({"enabledPlugins": {"github@claude-plugins-official": True, "caveman@caveman": False}}))
        result = self.status(self.live(), baseline)
        self.assertEqual(result["unverified"],
                         ["candidate enables plugins the overlay does not install: github@claude-plugins-official"])

    def test_account_is_recorded_without_secrets_and_drift_is_insufficient(self):
        record = self.live()
        self.assertEqual(record["account"], {"auth": "auth-token", "endpoint": "default"})
        self.assertNotIn("fixture-token", json.dumps(record))
        changed = copy.deepcopy(record)
        changed["account"] = {"auth": "api-key", "endpoint": "default"}
        self.assertIn("baseline taken with a different account; rebaseline on the base revision",
                      self.status(changed, self.baseline_from(record))["insufficient"])


class VerdictTest(ProbeCase):
    def setUp(self):
        super().setUp()
        self.record = self.live()
        self.baseline = self.baseline_from(self.record)

    def mutated(self):
        return copy.deepcopy(self.record)

    def test_missing_skill_or_agent_fails_once(self):
        record = self.mutated()
        record["context"]["user_skills"].remove("beta")
        record["context"]["user_agents"] = []
        result = self.status(record, self.baseline)
        self.assertEqual(result["fail"], ["skills not loaded: beta", "agents not loaded: helper"])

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

    def test_percentage_tolerance_applies_above_the_floor(self):
        tolerance = {"ratio": 0.02, "min_tokens": 500}
        self.assertTrue(probe.within(102_000, 100_000, tolerance))
        self.assertFalse(probe.within(102_001, 100_000, tolerance))

    def test_model_drift_is_insufficient(self):
        record = self.mutated()
        record["model"] = "claude-other"
        record["input_total_median"] *= 2
        result = self.status(record, self.baseline)
        self.assertEqual(result["status"], "INSUFFICIENT_DATA")
        self.assertIn("baseline taken with a different model; rebaseline on the base revision", result["insufficient"])

    def test_fail_outranks_unverified_outranks_insufficient(self):
        record = self.mutated()
        record["context"]["foreign_memory"] = 1
        record["runs"][0]["ok"] = False
        self.assertEqual(self.status(record, self.baseline)["status"], "UNVERIFIED")
        record["context"]["user_skills"].remove("beta")
        self.assertEqual(self.status(record, self.baseline)["status"], "FAIL")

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
        run = probe.parse_stream(self.stream({"input_tokens": 5, "cache_creation_input_tokens": 9}))
        self.assertIsNone(run["input_total"])
        self.assertFalse(run["ok"])

    def test_cache_inclusive_input_sums_all_three(self):
        usage = {"input_tokens": 1, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 3}
        self.assertEqual(probe.parse_stream(self.stream(usage))["input_total"], 6)

    def test_reply_other_than_ok_or_malformed_stream_is_not_ok(self):
        usage = {"input_tokens": 1, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 3}
        self.assertIn("reply was not OK", probe.parse_stream(self.stream(usage, "Sure!"))["problems"])
        self.assertFalse(probe.parse_stream("not json\n{\nnull\n[]")["ok"])

    def test_unknown_context_format_is_unrecognised(self):
        self.assertIsNone(probe.parse_context("Context: lots", Path("/r"), Path("/k")))

    def test_token_cells(self):
        cells = ("1.6k", "~40", "< 20", "36", "1m", "21,500", "1,234,567", "3.2k tokens (1.6%)")
        self.assertEqual([probe.parse_tokens(t) for t in cells], [1600, 40, 20, 36, 1_000_000, 21500, 1234567, 3200])
        self.assertEqual([probe.parse_tokens(t) for t in ("21 500", "n/a", "12k+", "")], [None, None, None, None])


class ChangedTest(ProbeCase):
    def run_main(self, *args):
        output = io.StringIO()
        with mock.patch.dict(os.environ, self.environment, clear=True), contextlib.redirect_stdout(output), \
                mock.patch.object(probe, "BASELINE", self.scratch / "default-baseline.json"):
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

    def test_gitlink_harness_roots_count_as_harness_changes(self):
        self.assertTrue(probe.is_harness_path("plugin"))
        self.assertTrue(probe.is_harness_path("agents"))
        self.assertFalse(probe.is_harness_path("plugins-old"))
        self.assertFalse(probe.is_harness_path("skills/alpha/notes.md"))

    def test_marketplace_change_is_unverified(self):
        write(self.root / ".claude-plugin" / "marketplace.json", "{}\n")
        baseline = self.scratch / "baseline.json"
        self.assertEqual(self.run_main("--baseline", str(baseline), "rebaseline")[0], 0)
        code, output = self.run_main("--baseline", str(baseline), "run", "--base", "main")
        self.assertEqual(code, 3)
        self.assertIn("unverified: marketplace manifest changed; the overlay loads plugin/ directly", output)

    def test_malformed_candidate_hooks_or_settings_fail_cleanly(self):
        write(self.root / "plugin" / "hooks" / "hooks.json", "{not json")
        code, output = self.run_main("--json", "run")
        self.assertEqual(code, 1)
        self.assertIn("plugin/hooks/hooks.json unreadable", json.loads(output)["verdict"]["reason"])
        write(self.root / "plugin" / "hooks" / "hooks.json", json.dumps(HOOKS))
        write(self.root / "global" / "claude-settings.json", "[1, 2")
        code, output = self.run_main("run")
        self.assertEqual(code, 1)
        self.assertIn("FAIL · candidate settings did not merge", output)

    def test_invalid_hook_shapes_or_plugin_settings_fail_cleanly(self):
        for document in ([], {"hooks": {"SessionStart": None}}, {"hooks": {"SessionStart": [{"hooks": [{}]}]}}):
            write(self.root / "plugin" / "hooks" / "hooks.json", json.dumps(document))
            code, output = self.run_main("--json", "run")
            self.assertEqual((code, json.loads(output)["verdict"]["status"]), (1, "FAIL"), document)
        write(self.root / "plugin" / "hooks" / "hooks.json", json.dumps(HOOKS))
        write(self.root / "global" / "claude-settings.json", json.dumps({"enabledPlugins": ["example"]}))
        code, output = self.run_main("--json", "run")
        self.assertEqual((code, json.loads(output)["verdict"]["status"]), (1, "FAIL"))

    def test_installed_settings_with_null_env_mean_no_auth(self):
        write(Path(self.environment["CLAUDE_CONFIG_DIR"]) / "settings.json", json.dumps({"env": None}))
        del self.environment["ANTHROPIC_AUTH_TOKEN"]
        code, output = self.run_main("--json", "run")
        self.assertEqual(code, 3)
        self.assertIn("no token or API key", json.loads(output)["verdict"]["reason"])

    def test_incomplete_baselines_are_refused_not_crashed_on(self):
        baseline = self.scratch / "baseline.json"
        baseline.write_text('{"profiles": {}}')
        code, output = self.run_main("--baseline", str(baseline), "--json", "rebaseline")
        self.assertEqual((code, baseline.read_text()), (1, '{"profiles": {}}'))
        baseline.write_text(json.dumps({"tolerance": {"ratio": 0.02, "min_tokens": 500}, "profiles": {"cli/empty-dir": {}}}))
        code, output = self.run_main("--baseline", str(baseline), "--json", "run")
        self.assertEqual(code, 3)
        self.assertIn("baseline for profile cli/empty-dir is incomplete; rebaseline",
                      json.loads(output)["verdict"]["insufficient"])

    def test_malformed_saved_record_is_insufficient(self):
        saved = self.scratch / "record.json"
        saved.write_text(json.dumps({"record": {"profile": 1}}))
        code, output = self.run_main("--json", "check", str(saved))
        self.assertEqual((code, json.loads(output)["verdict"]["status"]), (3, "INSUFFICIENT_DATA"))

    def test_linked_skill_and_marketplace_root_count(self):
        (self.root / "skills" / "gamma").symlink_to("../docs")
        self.assertIn("skills/gamma", probe.harness_changes(self.root, "main"))
        self.assertIsNotNone(probe.candidate_identity(self.root)["dirty_digest"])
        self.environment["PATH"] = str(self.without_claude)
        with mock.patch.object(probe, "harness_changes", return_value=[".claude-plugin"]), \
                mock.patch.object(probe, "probe_or_finish", return_value=(None, 3)) as probed:
            self.run_main("run", "--base", "main")
        self.assertEqual(probed.call_args.args[1], ["marketplace manifest changed; the overlay loads plugin/ directly"])

    def test_changed_with_unresolvable_base_is_an_error(self):
        code, output = self.run_main("changed", "--base", "no-such-ref")
        self.assertEqual(code, 1)
        self.assertIn("treat every path as changed", output)

    def test_shared_options_work_after_the_subcommand(self):
        args = probe.parse_args(["run", "--json", "--root", str(self.root), "--base", "main"])
        self.assertEqual((args.json, args.root, args.runs), (True, self.root.resolve(), 3))
        self.assertEqual(probe.parse_args(["--json", "check", "r.json"]).json, True)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            probe.parse_args(["rebaseline", "--claude-arg", "--disallowedTools"])

    def test_rebaseline_refuses_to_replace_an_unreadable_baseline(self):
        baseline = self.scratch / "baseline.json"
        baseline.write_text("{broken")
        code, output = self.run_main("--baseline", str(baseline), "rebaseline")
        self.assertEqual(code, 1)
        self.assertIn("existing baseline baseline.json is unreadable", output)
        self.assertEqual(baseline.read_text(), "{broken")

    def test_fewer_than_three_runs_is_rejected(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            probe.parse_args(["--runs", "2", "run"])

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
        before = baseline.read_bytes()
        (self.root / "global" / "AGENTS.md").unlink()
        code, output = self.run_main("--baseline", str(baseline), "--json", "rebaseline")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output)["outcome"], "baseline not written; fix the problems above first")
        self.assertEqual(baseline.read_bytes(), before)


class CommittedBaselineTest(unittest.TestCase):
    def test_baseline_is_sanitized_and_requires_core_tools(self):
        text = COMMITTED_BASELINE.read_text()
        self.assertNotIn("/home/", text)
        self.assertNotIn("/tmp/", text)
        profile = json.loads(text)["profiles"]["cli/empty-dir"]
        self.assertTrue({"Bash", "Read", "Edit", "Write", "Skill"} <= set(profile["tools"]))
        self.assertGreater(profile["input_total_median"], profile["loaded_estimate"] // 2)
        self.assertLessEqual(set(probe.PROFILE_KEYS), set(profile))

    def test_baseline_identities_still_exist_in_this_checkout(self):
        profile = json.loads(COMMITTED_BASELINE.read_text())["profiles"]["cli/empty-dir"]
        expected = probe.expected_identities(REPO)
        self.assertLessEqual(set(profile["skills"]), set(expected["skills"]))
        self.assertLessEqual(set(profile["agents"]), set(expected["agents"]))
        self.assertIn("ai-setup:global/AGENTS.md", profile["memory"])
        self.assertEqual(profile["session_start_hooks"], expected["session_start_hooks"])


if __name__ == "__main__":
    unittest.main()
