import contextlib
import fcntl
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
VERIFY = ROOT / "verify"
DISPATCHER = ROOT / "bin" / "ai-setup"


def load_verify():
    loader = importlib.machinery.SourceFileLoader("verify_under_test", str(VERIFY))
    spec = importlib.util.spec_from_loader("verify_under_test", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def python_check(check_id, code, **extra):
    return {"id": check_id, "command": f"python {check_id}", "argv": [sys.executable, "-c", code], "tools": [], **extra}


TOY_RULES = [
    (("docs/",), ()),
    (("a/",), ("alpha",)),
    (("b/",), ("beta",)),
]


def toy_checks():
    return [python_check("alpha", "print('alpha')"), python_check("beta", "print('beta')")]


class VerifyCase(unittest.TestCase):
    def setUp(self):
        self.verify = load_verify()
        self.work = Path(tempfile.mkdtemp(prefix="verify-test-"))
        self.addCleanup(shutil.rmtree, self.work, True)
        self.evidence_home = self.work / "tmp"
        self.evidence_home.mkdir()
        patcher = mock.patch.dict(os.environ, {"TMPDIR": str(self.evidence_home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.repo = self.work / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        for name in ("a/x.txt", "b/x.txt", "docs/d.md", "keep.txt"):
            self.write(name, "one\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        self.git("checkout", "-q", "-b", "work")

    def git(self, *args):
        command = ["git", "-c", "user.email=t@example.test", "-c", "user.name=t", "-c", "commit.gpgsign=false", "-C", str(self.repo), *args]
        return subprocess.run(command, check=True, capture_output=True, text=True).stdout

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def call(self, *argv, checks=None, rules=None, cwd=None):
        out, err = io.StringIO(), io.StringIO()
        saved = signal.getsignal(signal.SIGTERM)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = self.verify.main(list(argv), checks=toy_checks() if checks is None else checks, rules=TOY_RULES if rules is None else rules, directory=cwd or self.repo)
        finally:
            signal.signal(signal.SIGTERM, saved)
        return code, out.getvalue(), err.getvalue()

    def explain(self, *argv, **kwargs):
        code, out, _ = self.call("explain", *argv, "--json", **kwargs)
        self.assertEqual(code, 0)
        return json.loads(out)

    def run_json(self, *argv, **kwargs):
        code, out, _ = self.call(*argv, "--json", **kwargs)
        return code, json.loads(out)

    def selected_ids(self, *argv):
        return [item["id"] for item in self.explain(*argv)["selected"]]


class SelectionTests(VerifyCase):
    def test_committed_staged_unstaged_and_untracked_changes_are_selected(self):
        self.write("a/x.txt", "committed\n")
        self.git("commit", "-q", "-am", "a")
        self.assertEqual(self.selected_ids("fast"), ["alpha"])
        self.write("b/x.txt", "unstaged\n")
        self.assertEqual(self.selected_ids("fast"), ["alpha", "beta"])

    def test_staged_only_untracked_only_and_deleted_paths_are_selected(self):
        self.write("b/x.txt", "staged\n")
        self.git("add", "b/x.txt")
        self.assertEqual(self.selected_ids("fast"), ["beta"])
        self.git("reset", "-q", "--hard")
        self.write("a/new.txt", "new\n")
        self.assertEqual(self.selected_ids("fast"), ["alpha"])
        (self.repo / "a" / "new.txt").unlink()
        (self.repo / "b" / "x.txt").unlink()
        self.assertEqual(self.selected_ids("fast"), ["beta"])

    def test_both_sides_of_a_rename_are_selected(self):
        self.git("mv", "a/x.txt", "b/moved.txt")
        self.assertEqual(self.selected_ids("fast"), ["alpha", "beta"])

    def test_unknown_path_widens_to_every_check(self):
        self.write("zzz/new.txt", "x\n")
        document = self.explain("fast")
        self.assertEqual([item["id"] for item in document["selected"]], ["alpha", "beta"])
        self.assertIn("unmapped path zzz/new.txt", document["selected"][0]["reason"])

    def test_docs_only_change_is_an_intentional_noop(self):
        self.write("docs/d.md", "edited\n")
        document = self.explain("fast")
        self.assertEqual(document["selected"], [])
        self.assertEqual(document["scope"], "none")
        code, evidence = self.run_json("fast")
        self.assertEqual((code, evidence["verdict"], evidence["checks"]), (0, "NOOP", []))

    def test_explain_full_lists_every_check_even_with_no_diff(self):
        self.assertEqual(self.selected_ids("full"), ["alpha", "beta"])
        self.assertEqual(self.selected_ids("fast"), [])

    def test_missing_base_widens_fast_and_still_runs_full(self):
        self.git("branch", "-m", "main", "trunk")
        document = self.explain("fast")
        self.assertEqual(document["base"]["status"], "unavailable")
        self.assertEqual([item["id"] for item in document["selected"]], ["alpha", "beta"])
        code, evidence = self.run_json("full")
        self.assertEqual((code, evidence["verdict"], evidence["base"]["status"]), (0, "PASS", "unavailable"))
        self.assertEqual(len(evidence["checks"]), 2)

    def test_explicit_unknown_base_does_not_fall_back_to_main(self):
        document = self.explain("fast", "--base", "no-such-ref")
        self.assertEqual(document["base"]["status"], "unavailable")
        self.assertEqual(len(document["selected"]), 2)


class VerdictTests(VerifyCase):
    def test_full_with_no_diff_runs_everything_and_passes(self):
        code, evidence = self.run_json("full")
        self.assertEqual((code, evidence["verdict"], evidence["scope"]), (0, "PASS", "full"))
        self.assertEqual([check["status"] for check in evidence["checks"]], ["pass", "pass"])

    def test_fast_never_reports_a_full_pass(self):
        self.write("a/x.txt", "changed\n")
        code, evidence = self.run_json("fast")
        self.assertEqual((code, evidence["verdict"], evidence["scope"]), (0, "PARTIAL", "selected"))
        self.assertEqual([check["id"] for check in evidence["checks"]], ["alpha"])

    def test_failing_check_is_fail_with_exit_one(self):
        checks = [python_check("alpha", "print('ok')"), python_check("beta", "import sys; print('boom'); sys.exit(1)")]
        code, evidence = self.run_json("full", checks=checks)
        self.assertEqual((code, evidence["verdict"]), (1, "FAIL"))
        self.assertEqual([check["status"] for check in evidence["checks"]], ["pass", "fail"])

    def test_missing_tool_is_insufficient_data(self):
        checks = [python_check("alpha", "print('ok')", tools=["definitely-not-installed-tool"])]
        code, evidence = self.run_json("full", checks=checks)
        self.assertEqual((code, evidence["verdict"]), (3, "INSUFFICIENT_DATA"))
        self.assertIn("missing tool", evidence["checks"][0]["notes"][0])

    def test_infrastructure_outage_is_insufficient_not_fail(self):
        checks = [python_check("alpha", "import sys; print('error: unable to download x'); sys.exit(1)", infra_markers=("unable to download",))]
        code, evidence = self.run_json("full", checks=checks)
        self.assertEqual((code, evidence["verdict"]), (3, "INSUFFICIENT_DATA"))

    def test_inputs_changed_during_the_run_is_insufficient(self):
        checks = [python_check("alpha", "open('keep.txt', 'w').write('mutated\\n')")]
        code, evidence = self.run_json("full", checks=checks)
        self.assertEqual((code, evidence["verdict"]), (3, "INSUFFICIENT_DATA"))
        self.assertNotEqual(evidence["inputs"]["before"], evidence["inputs"]["after"])

    def test_failure_beats_insufficient(self):
        checks = [python_check("alpha", "import sys; sys.exit(2)"), python_check("beta", "print(1)", tools=["definitely-not-installed-tool"])]
        code, evidence = self.run_json("full", checks=checks)
        self.assertEqual((code, evidence["verdict"]), (1, "FAIL"))


class UnittestJudgeTests(VerifyCase):
    def run_suite(self, body):
        suite = self.work / "suite"
        (suite / "tests").mkdir(parents=True)
        (suite / "tests" / "test_sample.py").write_text(textwrap.dedent(body))
        subprocess.run(["git", "init", "-q", str(suite)], check=True)
        check = {
            "id": "unittest",
            "command": "unittest",
            "argv": [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
            "tools": [],
            "judge": self.verify.judge_unittest,
        }
        return self.call("full", "--json", checks=[check], cwd=suite)

    def test_zero_tests_is_insufficient(self):
        code, out, _ = self.run_suite("x = 1\n")
        self.assertEqual((code, json.loads(out)["verdict"]), (3, "INSUFFICIENT_DATA"))

    def test_named_skip_is_allowed_and_recorded(self):
        body = """
        import unittest
        class Case(unittest.TestCase):
            def test_a(self):
                pass
            @unittest.skip("needs the thing")
            def test_b(self):
                pass
        """
        with mock.patch.dict(self.verify.ALLOWED_SKIPS, {"needs the thing": "fixture is optional"}):
            code, out, _ = self.run_suite(body)
        evidence = json.loads(out)
        self.assertEqual((code, evidence["verdict"]), (0, "PASS"))
        self.assertEqual(evidence["checks"][0]["tests"], {"run": 2, "skipped": 1})
        self.assertEqual(evidence["checks"][0]["skips"], [{"reason": "needs the thing", "count": 1, "allowed": True}])

    def test_unlisted_skip_is_insufficient(self):
        body = """
        import unittest
        class Case(unittest.TestCase):
            def test_a(self):
                pass
            @unittest.skip("flaky today")
            def test_b(self):
                pass
        """
        code, out, _ = self.run_suite(body)
        evidence = json.loads(out)
        self.assertEqual((code, evidence["verdict"]), (3, "INSUFFICIENT_DATA"))
        self.assertTrue(any(note.startswith("unexpected skip") for note in evidence["checks"][0]["notes"]))
        self.assertNotIn("flaky today", out)

    def test_only_allowed_skips_means_no_test_executed(self):
        body = """
        import unittest
        class Case(unittest.TestCase):
            @unittest.skip("needs the thing")
            def test_b(self):
                pass
        """
        with mock.patch.dict(self.verify.ALLOWED_SKIPS, {"needs the thing": "fixture is optional"}):
            code, out, _ = self.run_suite(body)
        evidence = json.loads(out)
        self.assertEqual((code, evidence["verdict"]), (3, "INSUFFICIENT_DATA"))
        self.assertIn("zero tests executed", evidence["checks"][0]["notes"])

    def test_failing_test_is_fail(self):
        code, out, _ = self.run_suite("import unittest\nclass C(unittest.TestCase):\n    def test_a(self):\n        self.fail('no')\n")
        self.assertEqual((code, json.loads(out)["verdict"]), (1, "FAIL"))

    def test_every_allowed_skip_names_its_reason(self):
        for reason, why in self.verify.ALLOWED_SKIPS.items():
            self.assertTrue(reason and why)


class InputDigestTests(VerifyCase):
    def digest(self):
        return self.explain("fast")["inputs"]["digest"]

    def test_content_mode_deletion_and_symlink_changes_move_the_digest(self):
        seen = {self.digest()}
        self.write("keep.txt", "two\n")
        seen.add(self.digest())
        os.chmod(self.repo / "keep.txt", 0o755)
        seen.add(self.digest())
        (self.repo / "keep.txt").unlink()
        seen.add(self.digest())
        os.symlink("one", self.repo / "link")
        seen.add(self.digest())
        (self.repo / "link").unlink()
        os.symlink("two", self.repo / "link")
        seen.add(self.digest())
        self.assertEqual(len(seen), 6)

    def test_staged_versus_unstaged_state_moves_the_digest(self):
        self.write("keep.txt", "two\n")
        unstaged = self.digest()
        self.git("add", "keep.txt")
        self.assertNotEqual(self.digest(), unstaged)

    def test_symlinks_are_not_followed(self):
        outside = self.work / "outside.txt"
        outside.write_text("v1\n")
        os.symlink(outside, self.repo / "link")
        before = self.digest()
        outside.write_text("v2\n")
        self.assertEqual(self.digest(), before)

    def test_a_directory_replaced_by_a_symlink_is_not_followed(self):
        outside = self.work / "outside"
        outside.mkdir()
        (outside / "x.txt").write_text("v1\n")
        shutil.rmtree(self.repo / "a")
        os.symlink(outside, self.repo / "a")
        before = self.digest()
        (outside / "x.txt").write_text("v2\n")
        self.assertEqual(self.digest(), before)

    def test_evidence_directory_inside_the_checkout_stays_out_of_the_digest(self):
        target = self.repo / "ev"
        before = self.explain("full", "--evidence", str(target))["inputs"]["digest"]
        code, evidence = self.run_json("full", "--evidence", str(target))
        self.assertEqual(code, 0)
        self.assertEqual(evidence["inputs"]["after"], before)
        self.assertEqual(self.explain("full", "--evidence", str(target))["inputs"]["digest"], before)

    def test_clean_filters_from_repo_config_are_not_run(self):
        marker = self.work / "filter-ran"
        self.write(".gitattributes", "keep.txt filter=evil\n")
        self.git("add", ".gitattributes")
        self.git("commit", "-q", "-m", "attrs")
        self.git("config", "filter.evil.clean", f"touch {marker}; cat")
        self.write("keep.txt", "two\n")
        self.explain("full")
        self.explain("fast")
        self.assertFalse(marker.exists())

    def test_dirty_head_and_clean_head_differ_and_revert_restores(self):
        clean = self.digest()
        self.write("keep.txt", "two\n")
        self.assertNotEqual(self.digest(), clean)
        self.write("keep.txt", "one\n")
        self.assertEqual(self.digest(), clean)


class BaseTests(VerifyCase):
    def test_origin_head_pointing_nowhere_widens_instead_of_falling_back_to_local_main(self):
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        document = self.explain("fast")
        self.assertEqual(document["base"]["status"], "unavailable")
        self.assertEqual(len(document["selected"]), 2)


class ExplainTests(VerifyCase):
    def test_explain_writes_nothing_and_probes_no_tools(self):
        self.write("a/x.txt", "changed\n")
        index = (self.repo / ".git" / "index").read_bytes()
        with mock.patch.object(self.verify, "tool_version", side_effect=AssertionError("probe")), mock.patch.object(self.verify.shutil, "which", side_effect=AssertionError("probe")):
            self.explain("fast")
            self.explain("full")
        self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
        self.assertEqual(list(self.evidence_home.iterdir()), [])

    def test_repo_config_is_not_executed_during_discovery(self):
        marker = self.work / "pwned"
        self.git("config", "core.fsmonitor", f"touch {marker}")
        self.write(".agents/ai-setup.md", f"## Checks\n\ntouch {marker}\n")
        self.explain("fast")
        self.explain("full")
        self.assertFalse(marker.exists())


class EvidenceTests(VerifyCase):
    def test_evidence_is_private_and_contains_no_local_paths(self):
        code, out, err = self.call("full", "--json")
        text = out
        self.assertNotIn(str(self.repo), text)
        self.assertNotIn(str(self.work), text)
        self.assertNotIn(os.path.expanduser("~"), text)
        directory = Path(err.split("evidence: ")[1].strip())
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((directory / "verify.json").stat().st_mode), 0o600)
        self.assertEqual(json.loads((directory / "verify.json").read_text()), json.loads(out))

    def test_every_run_gets_its_own_directory(self):
        first = self.call("full")[2].split("evidence: ")[1].strip()
        second = self.call("full")[2].split("evidence: ")[1].strip()
        self.assertNotEqual(first, second)

    def test_evidence_schema_carries_the_contract_fields(self):
        _, evidence = self.run_json("full")
        for key in ("schema", "repo", "command", "mode", "scope", "verdict", "reasons", "base", "head", "inputs", "toolchain", "checks", "timing"):
            self.assertIn(key, evidence)
        for key in ("id", "required", "reason", "status", "exit", "duration_ms", "tests", "skips", "log"):
            self.assertIn(key, evidence["checks"][0])
        self.assertEqual(set(evidence["timing"]), {"discovery_ms", "total_ms"})

    def test_reused_evidence_directory_never_keeps_a_stale_pass(self):
        target = self.work / "ev"
        self.assertEqual(self.call("full", "--evidence", str(target))[0], 0)
        failing = [python_check("alpha", "import sys; sys.exit(1)")]
        self.assertEqual(self.call("full", "--evidence", str(target), checks=failing)[0], 1)
        self.assertEqual(json.loads((target / "verify.json").read_text())["verdict"], "FAIL")

    def test_interrupt_during_discovery_leaves_no_old_pass(self):
        target = self.work / "ev"
        self.assertEqual(self.call("full", "--evidence", str(target))[0], 0)
        with mock.patch.object(self.verify, "build_plan", side_effect=KeyboardInterrupt):
            self.assertEqual(self.call("full", "--evidence", str(target))[0], 130)
        self.assertFalse((target / "verify.json").exists())

    def test_loose_evidence_directory_is_refused(self):
        target = self.work / "loose"
        target.mkdir(mode=0o755)
        os.chmod(target, 0o755)
        code, _, err = self.call("full", "--evidence", str(target))
        self.assertEqual(code, 3)
        self.assertIn("private directory", err)

    def interrupt_run(self, shell_script):
        target = self.work / "ev"
        script = textwrap.dedent(
            f"""
            import importlib.machinery, importlib.util, sys
            loader = importlib.machinery.SourceFileLoader("v", {str(VERIFY)!r})
            spec = importlib.util.spec_from_loader("v", loader)
            module = importlib.util.module_from_spec(spec)
            loader.exec_module(module)
            check = {{"id": "slow", "command": "slow", "tools": [], "argv": ["sh", "-c", {shell_script!r}]}}
            sys.exit(module.main(["full", "--evidence", {str(target)!r}], checks=[check], rules=[], directory={str(self.repo)!r}))
            """
        )
        process = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        pid_file = self.work / "child.pid"
        deadline = time.time() + 20
        while not pid_file.exists() and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(pid_file.exists())
        time.sleep(0.2)
        process.send_signal(signal.SIGINT)
        process.communicate(timeout=30)
        self.assertEqual(process.returncode, 130)
        return int(pid_file.read_text()), target

    def test_interrupt_kills_the_check_and_leaves_no_success(self):
        child, target = self.interrupt_run(f"echo $$ > {self.work / 'child.pid'}; exec sleep 60")
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):
            os.kill(child, 0)
        document = json.loads((target / "verify.json").read_text())
        self.assertEqual(document["verdict"], "INSUFFICIENT_DATA")
        self.assertEqual(document["checks"][0]["status"], "not_run")

    def test_interrupt_also_kills_a_grandchild_that_ignores_sigterm(self):
        child, _ = self.interrupt_run(f"(trap '' TERM; sleep 60) & echo $! > {self.work / 'child.pid'}; wait")
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):
            os.kill(child, 0)

    def test_evidence_directory_with_foreign_files_is_refused_and_untouched(self):
        target = self.work / "ev"
        (target / "logs-of-someone-else").mkdir(parents=True, mode=0o700)
        os.chmod(target, 0o700)
        code, _, err = self.call("full", "--evidence", str(target))
        self.assertEqual(code, 3)
        self.assertIn("not verify evidence", err)
        self.assertTrue((target / "logs-of-someone-else").is_dir())

    def test_second_run_on_a_locked_evidence_directory_is_refused(self):
        target = self.work / "ev"
        self.assertEqual(self.call("full", "--evidence", str(target))[0], 0)
        holder = open(target / ".verify.lock", "a")
        self.addCleanup(holder.close)
        fcntl.flock(holder, fcntl.LOCK_EX)
        code, _, err = self.call("full", "--evidence", str(target))
        self.assertEqual(code, 3)
        self.assertIn("another verify run", err)

    def test_unresolvable_base_is_not_echoed_into_evidence(self):
        _, evidence = self.run_json("fast", "--base", "/home/someone/private-ref")
        self.assertIsNone(evidence["base"]["ref"])
        self.assertNotIn("private-ref", json.dumps(evidence))

    def test_failure_text_that_looks_like_an_outage_stays_a_fail(self):
        checks = [python_check("alpha", "import sys; print('cannot connect to cached graph'); sys.exit(1)")]
        code, evidence = self.run_json("full", checks=checks)
        self.assertEqual((code, evidence["verdict"]), (1, "FAIL"))


class RealGateTests(VerifyCase):
    def test_skill_name_check_matches_the_old_grep_on_crlf_files(self):
        skill = self.repo / "skills" / "demo"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_bytes(b"---\r\nname: demo\r\ndescription: Use when x\r\n---\r\n")
        self.assertEqual(self.verify.check_skills(self.repo, io.StringIO()), 1)

    def test_manifest_gate_is_jq_empty(self):
        gate = next(check for check in self.verify.CHECKS if check["id"] == "plugin-manifests")
        self.assertEqual(gate["argv"][:2], ["jq", "empty"])
        self.assertEqual(len(gate["argv"]), 6)


class RealTableTests(VerifyCase):
    def test_rules_only_name_real_checks_and_cover_every_gate(self):
        ids = {check["id"] for check in self.verify.CHECKS}
        self.assertEqual(ids, {"skills", "plugin-manifests", "unittest", "nix-flake"})
        for _, targets in self.verify.RULES:
            self.assertLessEqual(set(targets), ids)

    def test_real_selection_for_known_and_unknown_paths(self):
        select = self.verify.select_checks
        self.assertEqual(list(select({"docs/x.md", "README.md"}, self.verify.CHECKS, self.verify.RULES)), [])
        self.assertEqual(list(select({"skills/prove/SKILL.md"}, self.verify.CHECKS, self.verify.RULES)), ["skills"])
        self.assertEqual(list(select({"bin/ai-setup"}, self.verify.CHECKS, self.verify.RULES)), ["unittest", "nix-flake"])
        self.assertEqual(len(select({".github/workflows/validate.yml"}, self.verify.CHECKS, self.verify.RULES)), 4)

    def test_ci_runs_the_runner_in_full_mode(self):
        workflow = (ROOT / ".github" / "workflows" / "validate.yml").read_text()
        self.assertIn("./verify full", workflow)


class DispatcherTests(VerifyCase):
    def dispatcher_env(self):
        return {**os.environ, "AI_SETUP_DIR": str(ROOT), "HOME": str(self.work / "home")}

    def test_missing_runner_exits_three(self):
        (self.work / "home").mkdir()
        done = subprocess.run([str(DISPATCHER), "verify", "explain"], cwd=self.repo, env=self.dispatcher_env(), capture_output=True, text=True)
        self.assertEqual(done.returncode, 3)
        self.assertIn("no executable ./verify", done.stderr)

    def test_dispatcher_and_standalone_agree_from_a_nested_directory(self):
        (self.work / "home").mkdir()
        shutil.copy(VERIFY, self.repo / "verify")
        os.chmod(self.repo / "verify", 0o755)
        nested = self.repo / "a" / "deep"
        nested.mkdir(parents=True)
        standalone = subprocess.run([str(self.repo / "verify"), "explain", "full", "--json"], cwd=nested, capture_output=True, text=True)
        forwarded = subprocess.run([str(DISPATCHER), "verify", "explain", "full", "--json"], cwd=nested, env=self.dispatcher_env(), capture_output=True, text=True)
        self.assertEqual(standalone.returncode, 0, standalone.stderr)
        self.assertEqual(forwarded.returncode, 0, forwarded.stderr)
        self.assertEqual(json.loads(standalone.stdout), json.loads(forwarded.stdout))

    def test_relative_evidence_path_means_the_same_through_the_dispatcher(self):
        (self.work / "home").mkdir()
        shutil.copy(VERIFY, self.repo / "verify")
        os.chmod(self.repo / "verify", 0o755)
        self.write("docs/d.md", "edited\n")
        self.git("add", "verify")
        self.git("commit", "-q", "-m", "runner")
        self.write("docs/d.md", "edited again\n")
        nested = self.repo / "a"
        done = subprocess.run([str(DISPATCHER), "verify", "fast", "--base", "HEAD", "--evidence", "ev"], cwd=nested, env=self.dispatcher_env(), capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((nested / "ev" / "verify.json").exists())
        self.assertEqual(json.loads((nested / "ev" / "verify.json").read_text())["verdict"], "NOOP")

    def test_exit_codes_pass_through_the_dispatcher(self):
        (self.work / "home").mkdir()
        shutil.copy(VERIFY, self.repo / "verify")
        os.chmod(self.repo / "verify", 0o755)
        done = subprocess.run([str(DISPATCHER), "verify", "bogus-mode"], cwd=self.repo, env=self.dispatcher_env(), capture_output=True, text=True)
        self.assertEqual(done.returncode, 2)


if __name__ == "__main__":
    unittest.main()
